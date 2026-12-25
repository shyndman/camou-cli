"""Browser runtime: launches and owns a single Camoufox Browser process and context."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from typing import NamedTuple, Protocol

from camoucore.camoucat.async_api import AsyncCamoucat
from camoucore.camouwolf.async_api import AsyncCamouwolf
from playwright.async_api import Browser, BrowserContext, Page

from ._identity import (
    DEFAULT_IDENTITY_PROVIDER,
    IdentityProvider,
    load_or_create,
    to_launch_kwargs,
)
from ._launch_config import (
    DEFAULT_ENGINE,
    BrowserLaunchConfig,
    Engine,
    LaunchConfigConflictError,
    parse_locale_kwarg,
)
from ._proxy import parse_proxy_settings

logger = logging.getLogger(__name__)

# Profile-in-use lock markers for Firefox (`lock`, `.parentlock`) and Chromium
# (`SingletonLock`, `SingletonCookie`, `SingletonSocket`). They are meaningless
# outside the process that wrote them — a clone must start unlocked.
PROFILE_LOCK_FILES: frozenset[str] = frozenset(
    {"lock", ".parentlock", "SingletonLock", "SingletonCookie", "SingletonSocket"}
)
CLONE_DIR_PREFIX: str = "camou-cli-clone-"


def _ensure_browser_installed(engine: Engine = DEFAULT_ENGINE) -> None:
    """Check that the requested Engine browser binary is installed, raise if not."""
    try:
        if engine is Engine.CAMOUWOLF:
            from camoucore.camouwolf.pkgman import camouwolf_path

            _ = camouwolf_path(download_if_missing=False)
        else:
            from camoucore.camoucat.pkgman import camoucat_path

            _ = camoucat_path(download_if_missing=False)
    except Exception:
        hint = (
            "camou install --engine camouwolf"
            if engine is Engine.CAMOUWOLF
            else "camou install"
        )
        raise RuntimeError(
            f"Browser not found for engine '{engine}'. Run `{hint}` to download it."
        ) from None


def _clone_profile_dir(source_dir: str, target_dir: str) -> None:
    """Copy a persistent profile directory without Firefox lock files."""
    # symlinks=True copies links as links instead of resolving them: an unclean
    # shutdown leaves a dangling `lock` symlink, and following it raises
    # shutil.Error during copytree.
    _ = shutil.copytree(
        source_dir,
        target_dir,
        symlinks=True,
        ignore=shutil.ignore_patterns(*PROFILE_LOCK_FILES),
        dirs_exist_ok=True,
    )


class _InitialPage(NamedTuple):
    context: BrowserContext
    page: Page


@dataclass(frozen=True)
class BrowserLaunchRequest:
    """Resolved launch parameters passed to a ``BrowserLauncher`` adapter."""

    browser_id: str
    shared: bool
    config: BrowserLaunchConfig
    launch_kwargs: dict[str, object]


class LaunchedBrowser(Protocol):
    """Handle to a running Browser owned by ``BrowserRuntime``."""

    @property
    def context(self) -> BrowserContext: ...

    async def close(self) -> None: ...


class BrowserLaunchResult(NamedTuple):
    """Result returned by ``BrowserLauncher.launch``."""

    browser: LaunchedBrowser
    initial_page: Page


class BrowserLauncher(Protocol):
    """Injectable seam for launching a Browser and obtaining its initial Tab."""

    async def launch(self, request: BrowserLaunchRequest) -> BrowserLaunchResult: ...


class _CamoufoxLaunchedBrowser:
    """Production ``LaunchedBrowser`` owning an entered ``AsyncExitStack``."""

    def __init__(
        self,
        exit_stack: contextlib.AsyncExitStack,
        context: BrowserContext,
    ) -> None:
        self._exit_stack: contextlib.AsyncExitStack = exit_stack
        self._context: BrowserContext = context

    @property
    def context(self) -> BrowserContext:
        return self._context

    async def close(self) -> None:
        await self._exit_stack.aclose()


class CamoufoxLauncher:
    """Production ``BrowserLauncher`` checking the binary and starting the Engine."""

    async def launch(self, request: BrowserLaunchRequest) -> BrowserLaunchResult:
        engine = request.config.engine
        _ensure_browser_installed(engine)

        # AsyncCamoucat/AsyncCamouwolf only expose an async context manager, but
        # the Browser must stay open past launch() until close(). AsyncExitStack
        # holds the entered context so close() (or rollback on error) can tear
        # it down cleanly.
        launcher_cls = AsyncCamouwolf if engine is Engine.CAMOUWOLF else AsyncCamoucat
        stack = contextlib.AsyncExitStack()
        try:
            result = await stack.enter_async_context(
                launcher_cls(**request.launch_kwargs)
            )
            initial = await _resolve_initial_context_page(result)
        except BaseException:
            await stack.aclose()
            raise

        return BrowserLaunchResult(
            browser=_CamoufoxLaunchedBrowser(stack, initial.context),
            initial_page=initial.page,
        )


DEFAULT_BROWSER_LAUNCHER: BrowserLauncher = CamoufoxLauncher()


async def _resolve_initial_context_page(
    result: Browser | BrowserContext,
) -> _InitialPage:
    if isinstance(result, BrowserContext):
        pages = result.pages
        page = pages[0] if pages else await result.new_page()
        return _InitialPage(context=result, page=page)

    # Create one explicit BrowserContext in non-persistent mode so multiple Tabs
    # share cookies/storage and closing the initial Tab does not close the context.
    context = await result.new_context()
    page = await context.new_page()
    return _InitialPage(context=context, page=page)


class BrowserRuntime:
    """Manages the process, BrowserContext, and profile lifecycle of one Browser."""

    def __init__(
        self,
        *,
        browser_id: str,
        shared: bool = False,
        browser_launcher: BrowserLauncher = DEFAULT_BROWSER_LAUNCHER,
        identity_provider: IdentityProvider = DEFAULT_IDENTITY_PROVIDER,
    ) -> None:
        self.browser_id: str = browser_id
        self.shared: bool = shared
        self._launcher: BrowserLauncher = browser_launcher
        self._identity_provider: IdentityProvider = identity_provider
        self._launched: LaunchedBrowser | None = None
        self._launch_config: BrowserLaunchConfig | None = None
        self._ephemeral_dir: str | None = None
        self._launch_lock: asyncio.Lock = asyncio.Lock()

    def check_launch_config(
        self,
        config: BrowserLaunchConfig,
        *,
        session_name: str | None = None,
    ) -> None:
        """Fail loudly if explicit fields in ``config`` conflict with active Browser."""
        active = self._launch_config
        if active is None:
            return

        conflicts = config.conflicts_with(active)
        target_session = session_name or self.browser_id

        if conflicts:
            logger.warning(
                "Rejected conflicting launch flags (%s) "
                + "for session=%s browser=%s shared=%s",
                ", ".join(conflicts),
                target_session,
                self.browser_id,
                self.shared,
            )
            raise LaunchConfigConflictError(
                browser_id=self.browser_id,
                shared=self.shared,
                conflicts=tuple(conflicts),
            )

        if config.has_explicit_values:
            logger.debug(
                "Validated matching launch flags for session=%s browser=%s shared=%s",
                target_session,
                self.browser_id,
                self.shared,
            )

    async def open_initial_or_new_tab(
        self,
        config: BrowserLaunchConfig | None = None,
        *,
        session_name: str | None = None,
    ) -> Page:
        """Launch the Browser if stopped and return the initial Tab, else open a Tab."""
        async with self._launch_lock:
            if self._launched is None:
                effective = config if config is not None else BrowserLaunchConfig()
                return await self._launch_unlocked(effective)

            if config is not None:
                self.check_launch_config(config, session_name=session_name)

            page = await self.get_context().new_page()
            logger.info(
                "Opened new Tab in Browser browser=%s shared=%s",
                self.browser_id,
                self.shared,
            )
            return page

    async def _launch_unlocked(self, config: BrowserLaunchConfig) -> Page:
        launched: LaunchedBrowser | None = None
        try:
            profile_dir = (
                await self._prepare_clone_dir(config.clone_from)
                if config.clone_from is not None
                else config.persistent
            )
            kwargs = await self._build_launch_kwargs(config, profile_dir=profile_dir)
            request = BrowserLaunchRequest(
                browser_id=self.browser_id,
                shared=self.shared,
                config=config,
                launch_kwargs=kwargs,
            )

            logger.info(
                "Launching Browser browser=%s shared=%s "
                + "(headless=%s, persistent=%s, cloned=%s)",
                self.browser_id,
                self.shared,
                config.headless,
                bool(config.persistent),
                config.clone_from is not None,
            )
            launch_result = await self._launcher.launch(request)
            launched = launch_result.browser

            self._launched = launched
            self._launch_config = config
            logger.info(
                "Browser launched browser=%s shared=%s (headless=%s, persistent=%s, "
                + "proxy=%s, geoip=%s, locale=%s, cloned=%s)",
                self.browser_id,
                self.shared,
                config.headless,
                bool(profile_dir),
                bool(config.proxy),
                config.geoip,
                config.locale,
                config.clone_from is not None,
            )
            return launch_result.initial_page
        except Exception:
            logger.warning(
                "Browser launch failed for browser=%s shared=%s; "
                + "rolling back partial state",
                self.browser_id,
                self.shared,
                exc_info=True,
            )
            await self._teardown_browser(launched, teardown_reason="launch rollback")
            raise

    async def _prepare_clone_dir(self, clone_from: str) -> str:
        ephemeral_dir = tempfile.mkdtemp(prefix=CLONE_DIR_PREFIX)
        self._ephemeral_dir = ephemeral_dir

        logger.info(
            "Cloning profile %s -> %s for browser=%s shared=%s",
            clone_from,
            ephemeral_dir,
            self.browser_id,
            self.shared,
        )
        await asyncio.to_thread(_clone_profile_dir, clone_from, ephemeral_dir)
        logger.info(
            "Cloned profile to %s for browser=%s shared=%s",
            ephemeral_dir,
            self.browser_id,
            self.shared,
        )
        return ephemeral_dir

    async def _build_launch_kwargs(
        self, config: BrowserLaunchConfig, *, profile_dir: str | None
    ) -> dict[str, object]:
        kwargs: dict[str, object] = {"headless": config.headless}
        if config.proxy:
            kwargs["proxy"] = parse_proxy_settings(config.proxy)
            if config.geoip:
                kwargs["geoip"] = True

        if profile_dir:
            # Persistent identity: freeze fingerprint/OS on first launch; reload
            # it on subsequent launches. CLI-passed locale / proxy-derived geo
            # overwrite the stored values so the file tracks current intent.
            os.makedirs(profile_dir, exist_ok=True)
            identity = await asyncio.to_thread(
                load_or_create,
                profile_dir,
                config.locale,
                config.proxy,
                config.geoip,
                engine=config.engine,
                provider=self._identity_provider,
            )
            kwargs.update(to_launch_kwargs(identity))
            kwargs["persistent_context"] = True
            kwargs["user_data_dir"] = profile_dir
        else:
            parsed_locale = parse_locale_kwarg(config.locale)
            if parsed_locale is not None:
                kwargs["locale"] = parsed_locale

        return kwargs

    async def _teardown_browser(
        self,
        launched: LaunchedBrowser | None,
        *,
        teardown_reason: str,
    ) -> None:
        if launched is not None:
            try:
                await launched.close()
            except Exception:
                logger.warning(
                    "Error closing Browser during %s (browser=%s shared=%s)",
                    teardown_reason,
                    self.browser_id,
                    self.shared,
                    exc_info=True,
                )

        self._launched = None
        self._launch_config = None
        if self._ephemeral_dir is not None:
            path = self._ephemeral_dir
            shutil.rmtree(path, ignore_errors=True)
            self._ephemeral_dir = None
            logger.info(
                "Removed ephemeral clone dir %s for browser=%s shared=%s",
                path,
                self.browser_id,
                self.shared,
            )

    def get_context(self) -> BrowserContext:
        """Return the BrowserContext, or raise if the Browser has not launched."""
        if self._launched is None:
            raise RuntimeError("Browser not launched. Send 'open' command first.")
        return self._launched.context

    async def close(self) -> None:
        """Close the Browser, delete any ephemeral clone dir, and clear state."""
        async with self._launch_lock:
            was_running = self._launched is not None
            await self._teardown_browser(
                self._launched,
                teardown_reason="close",
            )
            if was_running:
                logger.info(
                    "Browser closed browser=%s shared=%s",
                    self.browser_id,
                    self.shared,
                )

    @property
    def is_running(self) -> bool:
        return self._launched is not None

    @property
    def launch_config(self) -> BrowserLaunchConfig | None:
        return self._launch_config
