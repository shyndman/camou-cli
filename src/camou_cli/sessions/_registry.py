"""Daemon Session and Shared Browser registry, lifecycle, and idle reaping.

Owns a single authoritative table of active Browsers (both exclusive Browsers
for Standalone Sessions and Shared Browsers hosting peer Tenant Sessions) and
routes every teardown path through one detach-and-close-when-empty flow.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from enum import Enum
from typing import NamedTuple

from ..browser import (
    DEFAULT_BROWSER_LAUNCHER,
    DEFAULT_ENGINE,
    BrowserLauncher,
    BrowserRuntime,
    Engine,
)
from ..observation import DEFAULT_SETTLE_CONFIG, SettleConfig
from ..protocol import (
    CloseCommand,
    Command,
    ErrorResponse,
    OpenCommand,
    Response,
    ResponseData,
    SessionActionCommand,
    SessionCommandBase,
    SessionInfo,
    SessionsCommand,
    error_response,
    ok_response,
)
from ._actions import execute_action
from ._session import Session

logger = logging.getLogger(__name__)


class DaemonPhase(Enum):
    """Explicit lifecycle phase governing when the daemon drains and exits."""

    AWAITING_FIRST_BROWSER = "awaiting_first_browser"
    ACTIVE = "active"
    DRAINED = "drained"


class IdleTimer:
    """One-shot ``loop.call_later`` timer with generation-token cancellation.

    Using a monotonically increasing generation counter prevents a race where
    an already-scheduled callback reaches the event loop just as a new command
    acquires ``command_lock`` and calls ``cancel()``: the stale callback sees
    a generation mismatch and becomes a no-op.
    """

    def __init__(self, timeout_s: float, on_expire: Callable[[int], None]) -> None:
        self.timeout_s: float = timeout_s
        self._on_expire: Callable[[int], None] = on_expire
        self._handle: asyncio.TimerHandle | None = None
        self._generation: int = 0

    @property
    def generation(self) -> int:
        """Current timer generation token."""
        return self._generation

    def arm(self) -> int:
        """Schedule expiration ``timeout_s`` seconds from now, cancelling any prior."""
        self.cancel()
        self._generation += 1
        gen = self._generation
        loop = asyncio.get_running_loop()
        self._handle = loop.call_later(self.timeout_s, self._fire, gen)
        return gen

    def cancel(self) -> None:
        """Invalidate any scheduled expiration and cancel its timer handle."""
        self._generation += 1
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None

    def _fire(self, expected_gen: int) -> None:
        self._handle = None
        if expected_gen == self._generation:
            self._on_expire(expected_gen)


class _BrowserKey(NamedTuple):
    """Registry key: Standalone ``(None, session)``; Shared ``(engine, share)``."""

    engine: Engine | None
    name: str


@dataclass
class _SessionEntry:
    """Per-Session registration inside a managed Browser."""

    session: Session
    browser_key: _BrowserKey
    timeout_s: float
    on_idle: Callable[[_SessionEntry, int], None]
    command_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    idle_timer: IdleTimer = field(init=False)

    def __post_init__(self) -> None:
        self.idle_timer = IdleTimer(
            self.timeout_s, lambda expected_gen: self.on_idle(self, expected_gen)
        )


@dataclass
class _ManagedBrowser:
    """One active or launching Browser (exclusive or Shared) and its Sessions."""

    browser: BrowserRuntime
    sessions: dict[str, _SessionEntry] = field(default_factory=dict)


class _SessionMatch(NamedTuple):
    """Located registered Session and its owning Browser table entry."""

    browser: _ManagedBrowser
    entry: _SessionEntry


class SessionRegistry:
    """Registry managing Sessions, Shared Browsers, namespaces, and idle reaping."""

    def __init__(
        self,
        *,
        default_timeout_s: float,
        on_shutdown: Callable[[str], None],
        browser_launcher: BrowserLauncher = DEFAULT_BROWSER_LAUNCHER,
        settle_config: SettleConfig = DEFAULT_SETTLE_CONFIG,
    ) -> None:
        self.default_timeout_s: float = default_timeout_s
        self._on_shutdown: Callable[[str], None] = on_shutdown
        self._browser_launcher: BrowserLauncher = browser_launcher
        self._settle_config: SettleConfig = settle_config
        self._browsers: dict[_BrowserKey, _ManagedBrowser] = {}
        self._phase: DaemonPhase = DaemonPhase.AWAITING_FIRST_BROWSER
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._startup_timer: IdleTimer = IdleTimer(
            default_timeout_s, self._on_startup_idle_expired
        )
        self._started: bool = False

    @property
    def has_browsers(self) -> bool:
        """Whether any Browser (Standalone or Shared) is currently tracked."""
        return bool(self._browsers)

    def start(self) -> None:
        """Arm the initial startup-idle timer once the socket begins serving."""
        self._started = True
        self._phase = DaemonPhase.AWAITING_FIRST_BROWSER
        _ = self._startup_timer.arm()

    def note_activity(self) -> None:
        """Reset startup idle countdown while waiting for the first Browser."""
        if (
            self._started
            and self._phase is DaemonPhase.AWAITING_FIRST_BROWSER
            and not self._browsers
        ):
            _ = self._startup_timer.arm()

    async def dispatch(self, cmd: Command) -> Response:
        """Route a validated protocol command to the appropriate lifecycle handler."""
        logger.info(
            "Handling command %s (%s) session=%s share=%s",
            cmd.action,
            cmd.id,
            cmd.session if isinstance(cmd, SessionCommandBase) else "-",
            cmd.share if isinstance(cmd, SessionCommandBase) else None,
        )

        if isinstance(cmd, SessionsCommand):
            return ok_response(cmd.id, ResponseData(sessions=self.active_sessions()))
        if isinstance(cmd, OpenCommand):
            return await self._handle_open(cmd)
        if isinstance(cmd, CloseCommand):
            return await self._handle_close(cmd)
        return await self._handle_session_command(cmd)

    def active_sessions(self) -> list[SessionInfo]:
        """Return sorted metadata for all Sessions with a running Browser/Tab."""
        running = [
            SessionInfo(
                name=entry.session.name,
                browser=managed.browser.browser_id,
                shared=managed.browser.shared,
            )
            for managed in self._browsers.values()
            for entry in managed.sessions.values()
            if entry.session.is_running
        ]
        return sorted(running, key=lambda info: info.name)

    async def shutdown_all(self) -> None:
        """Cancel idle timers/reap tasks and close all remaining Browsers."""
        self._started = False
        self._startup_timer.cancel()

        tasks = list(self._background_tasks)
        for task in tasks:
            _ = task.cancel()
        if tasks:
            _ = await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()

        for managed in list(self._browsers.values()):
            for entry in list(managed.sessions.values()):
                entry.idle_timer.cancel()
                logger.info(
                    "Closing session=%s browser=%s shared=%s during daemon shutdown",
                    entry.session.name,
                    managed.browser.browser_id,
                    managed.browser.shared,
                )
                entry.session.clear_local_state()
            await managed.browser.close()

        self._browsers.clear()

    def _find_session(self, name: str) -> _SessionMatch | None:
        """Locate ``name`` across all tracked Browsers."""
        for managed in self._browsers.values():
            entry = managed.sessions.get(name)
            if entry is not None:
                return _SessionMatch(browser=managed, entry=entry)

        return None

    def _is_registered(self, entry: _SessionEntry) -> bool:
        managed = self._browsers.get(entry.browser_key)
        return managed is not None and managed.sessions.get(entry.session.name) is entry

    def _validate_namespace(self, cmd: SessionCommandBase) -> str | None:
        """Enforce the flat Session / Shared Browser namespace and share bindings."""
        if cmd.share is not None and cmd.share == cmd.session:
            return (
                f"Session and Shared Browser cannot use the same name '{cmd.session}'."
            )

        if any(
            m.browser.shared and m.browser.browser_id == cmd.session
            for m in self._browsers.values()
        ):
            return (
                f"'{cmd.session}' is an active Shared Browser and cannot be "
                + "used as a Session name."
            )

        if cmd.share is not None:
            standalone_key = _BrowserKey(engine=None, name=cmd.share)
            if standalone_key in self._browsers:
                return (
                    f"'{cmd.share}' is an active Standalone Session and cannot "
                    + "be shared."
                )
            if self._find_session(cmd.share) is not None:
                return (
                    f"'{cmd.share}' is an active Tenant Session and cannot be used "
                    + "as a Shared Browser name."
                )

        existing = self._find_session(cmd.session)
        if existing is not None and cmd.share is not None:
            if not existing.browser.browser.shared:
                return (
                    f"Session '{cmd.session}' is an active Standalone Session "
                    + f"and cannot attach to Shared Browser '{cmd.share}'."
                )
            if existing.browser.browser.browser_id != cmd.share:
                return (
                    f"Session '{cmd.session}' is already attached to Shared "
                    + f"Browser '{existing.browser.browser.browser_id}', "
                    + f"not '{cmd.share}'."
                )

        return None

    def _get_or_create_session(self, cmd: OpenCommand) -> _SessionEntry:
        """Return an existing Session or register a new one on its Browser."""
        existing = self._find_session(cmd.session)
        if existing is not None:
            return existing.entry

        shared = cmd.share is not None
        browser_id = cmd.share if cmd.share is not None else cmd.session
        engine = cmd.params.engine if cmd.params.engine is not None else DEFAULT_ENGINE
        key = _BrowserKey(engine=engine if shared else None, name=browser_id)
        managed = self._browsers.get(key)
        if managed is None:
            browser = BrowserRuntime(
                browser_id=browser_id,
                shared=shared,
                browser_launcher=self._browser_launcher,
            )
            managed = _ManagedBrowser(browser=browser)
            self._browsers[key] = managed
            if shared:
                logger.info(
                    "Created Shared Browser entry browser=%s engine=%s",
                    browser_id,
                    engine,
                )

        session = Session(
            name=cmd.session,
            browser=managed.browser,
            share=cmd.share,
            settle_config=self._settle_config,
            on_last_tab_closed=self._on_session_last_tab_closed,
        )
        entry = _SessionEntry(
            session=session,
            browser_key=key,
            timeout_s=cmd.params.timeout,
            on_idle=self._schedule_reap,
        )
        managed.sessions[cmd.session] = entry

        logger.info(
            "Created Session state session=%s browser=%s shared=%s (timeout_s=%ss)",
            session.name,
            managed.browser.browser_id,
            managed.browser.shared,
            entry.timeout_s,
        )
        return entry

    async def _handle_open(self, cmd: OpenCommand) -> Response:
        """Acquire or attach a Tab/Browser for ``cmd.session`` under lock."""
        while True:
            ns_error = self._validate_namespace(cmd)
            if ns_error is not None:
                return error_response(cmd.id, ns_error)

            entry = self._get_or_create_session(cmd)
            async with entry.command_lock:
                # Another coroutine may have torn down or replaced this entry
                # while we awaited command_lock; loop to re-register cleanly.
                if not self._is_registered(entry):
                    continue

                return await self._execute_locked_open(entry, cmd)

    async def _execute_locked_open(
        self, entry: _SessionEntry, cmd: OpenCommand
    ) -> Response:
        """Run ``open`` under ``entry.command_lock`` and manage activation/rollback."""
        entry.idle_timer.cancel()
        try:
            response = await execute_action(entry.session, cmd)
            if entry.session.is_running:
                self._mark_browser_active()
                return response

            await self._teardown_session(
                entry, reason="failed open", tabs_already_closed=True
            )
            self._maybe_drain("last Browser closed")
            return response
        finally:
            if self._is_registered(entry):
                _ = entry.idle_timer.arm()

    async def _handle_close(self, cmd: CloseCommand) -> Response:
        """Close ``cmd.session`` (and its Browser if Standalone or last Tenant)."""
        ns_error = self._validate_namespace(cmd)
        if ns_error is not None:
            return error_response(cmd.id, ns_error)

        found = self._find_session(cmd.session)
        if found is None:
            logger.info("Close requested for inactive session=%s", cmd.session)
            return ok_response(cmd.id, ResponseData(closed=True))

        async with found.entry.command_lock:
            if not self._is_registered(found.entry):
                return ok_response(cmd.id, ResponseData(closed=True))

            await self._teardown_session(found.entry, reason="close")

        self._maybe_drain("last Browser closed")
        return ok_response(cmd.id, ResponseData(closed=True))

    async def _handle_session_command(self, cmd: SessionActionCommand) -> Response:
        """Execute an action on an active Session under its per-Session lock."""
        ns_error = self._validate_namespace(cmd)
        if ns_error is not None:
            return error_response(cmd.id, ns_error)

        found = self._find_session(cmd.session)
        if found is None:
            return _not_launched_error(cmd)

        entry = found.entry
        async with entry.command_lock:
            if not self._is_registered(entry) or not entry.session.has_tabs:
                return _not_launched_error(cmd)

            entry.idle_timer.cancel()
            try:
                response = await execute_action(entry.session, cmd)
                if not entry.session.has_tabs:
                    await self._teardown_session(
                        entry, reason="last tab closed", tabs_already_closed=True
                    )
                    self._maybe_drain("last Browser closed")
                return response
            finally:
                if self._is_registered(entry):
                    _ = entry.idle_timer.arm()

    async def _teardown_session(
        self,
        entry: _SessionEntry,
        *,
        reason: str,
        tabs_already_closed: bool = False,
    ) -> None:
        """Detach ``entry`` from its Browser and close the Browser when empty.

        Ordering invariant: the Browser entry stays reserved in ``_browsers``
        across ``await managed.browser.close()`` so a concurrent ``open`` for
        the same Browser awaits ``BrowserRuntime._launch_lock`` instead of
        spawning a duplicate Browser process.
        """
        entry.idle_timer.cancel()
        session = entry.session
        managed = self._browsers.get(entry.browser_key)
        if managed is None:
            session.clear_local_state()
            return

        has_peers = any(k != session.name for k in managed.sessions)
        if has_peers and not tabs_already_closed:
            await session.close_tabs()
        else:
            session.clear_local_state()

        if managed.sessions.get(session.name) is entry:
            _ = managed.sessions.pop(session.name, None)

        browser_id = managed.browser.browser_id
        if not managed.sessions:
            await managed.browser.close()
            if (
                not managed.sessions
                and self._browsers.get(entry.browser_key) is managed
            ):
                _ = self._browsers.pop(entry.browser_key, None)

        remaining_browser = self._browsers.get(entry.browser_key)
        remaining_sessions = sum(len(b.sessions) for b in self._browsers.values())
        logger.info(
            "Closed session=%s browser=%s shared=%s reason=%s "
            + "(remaining_on_browser=%d, remaining_sessions=%d)",
            session.name,
            browser_id,
            managed.browser.shared,
            reason,
            len(remaining_browser.sessions) if remaining_browser is not None else 0,
            remaining_sessions,
        )

    def _spawn_background_task(self, coro: Coroutine[object, object, None]) -> None:
        """Track an async lifecycle task so daemon shutdown cancels it cleanly."""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    def _on_session_last_tab_closed(self, session: Session) -> None:
        """Schedule teardown when a Session's last Tab closes externally."""
        found = self._find_session(session.name)
        if found is None or found.entry.session is not session:
            return

        self._spawn_background_task(self._teardown_after_external_close(found.entry))

    async def _teardown_after_external_close(self, entry: _SessionEntry) -> None:
        """Unregister a Session whose last Tab closed externally and drain if empty."""
        async with entry.command_lock:
            if not self._is_registered(entry) or entry.session.has_tabs:
                return

            logger.info(
                "Unregistering session=%s browser=%s shared=%s "
                + "after last Tab closed externally",
                entry.session.name,
                entry.session.browser_id,
                entry.session.is_shared,
            )
            await self._teardown_session(
                entry,
                reason="last tab closed externally",
                tabs_already_closed=True,
            )

        self._maybe_drain("last Browser closed after external Tab close")

    def _schedule_reap(self, entry: _SessionEntry, expected_gen: int) -> None:
        """Spawn the async idle-reap task from a synchronous ``IdleTimer`` callback."""
        self._spawn_background_task(self._reap_idle_session(entry, expected_gen))

    async def _reap_idle_session(self, entry: _SessionEntry, expected_gen: int) -> None:
        """Close an idle Session if its generation token still matches under lock."""
        async with entry.command_lock:
            if (
                not self._is_registered(entry)
                or entry.idle_timer.generation != expected_gen
            ):
                return

            logger.info(
                "Session idle timeout reached (%ss); "
                + "closing session=%s browser=%s shared=%s",
                entry.timeout_s,
                entry.session.name,
                entry.session.browser_id,
                entry.session.is_shared,
            )
            await self._teardown_session(entry, reason="idle timeout")

        self._maybe_drain("last Browser closed after idle timeout")

    def _mark_browser_active(self) -> None:
        """Transition daemon phase to ``ACTIVE`` once the first Browser runs."""
        if self._phase is DaemonPhase.AWAITING_FIRST_BROWSER:
            self._phase = DaemonPhase.ACTIVE
            self._startup_timer.cancel()

    def _on_startup_idle_expired(self, expected_gen: int) -> None:
        """Shut down if startup idle elapsed before any Browser ever launched."""
        del expected_gen
        if self._phase is DaemonPhase.AWAITING_FIRST_BROWSER and not self._browsers:
            self._phase = DaemonPhase.DRAINED
            self._on_shutdown(
                f"idle timeout ({self.default_timeout_s}s) with no Browser launched"
            )

    def _maybe_drain(self, reason: str) -> None:
        """Trigger daemon shutdown once the last Browser closes in ``ACTIVE`` phase."""
        if self._browsers:
            return

        if self._phase is DaemonPhase.ACTIVE:
            self._phase = DaemonPhase.DRAINED
            self._on_shutdown(reason)
        elif self._phase is DaemonPhase.AWAITING_FIRST_BROWSER and self._started:
            _ = self._startup_timer.arm()


def _not_launched_error(cmd: SessionActionCommand) -> ErrorResponse:
    """Build the error returned when a Session command arrives before ``open``."""
    return error_response(
        cmd.id,
        f"Session '{cmd.session}' has no open Tab (not launched). "
        + "Send 'open' command first.",
    )
