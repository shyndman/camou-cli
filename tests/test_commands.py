"""Tests for command dispatch and execution logic."""

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import cast

import pytest
from playwright.async_api import BrowserContext, Page

from camou_cli.browser import (
    FLAG_HEADED,
    FLAG_LOCALE,
    BrowserLaunchConfig,
    BrowserLaunchRequest,
    BrowserLaunchResult,
    BrowserRuntime,
)
from camou_cli.observation import SettleConfig
from camou_cli.protocol import (
    ErrorResponse,
    OkResponse,
    QuitCommand,
    Response,
    SessionsCommand,
    decode_command_line,
)
from camou_cli.sessions import SessionRegistry
from camou_cli.sessions._actions import execute_action
from camou_cli.sessions._session import Session

from .fake_browser import FAST_SETTLE_CONFIG, FakeBrowserLauncher, FakeIdentityProvider

FIXTURE_URL = "file://" + os.path.join(os.path.dirname(__file__), "fixture.html")


async def execute(
    target: Session | SessionRegistry, raw: dict[str, object]
) -> Response:
    """Decode a wire-shaped command dict and run it through Session or Registry."""
    parsed = decode_command_line(json.dumps(raw))
    if isinstance(parsed, ErrorResponse):
        return parsed
    if isinstance(target, SessionRegistry):
        return await target.dispatch(parsed)
    assert not isinstance(parsed, (SessionsCommand, QuitCommand))
    return await execute_action(target, parsed)


def _find_ref(snapshot: str, role: str, *, name: str | None = None) -> str:
    """Extract the first ``@eN`` ref matching ``role`` (and optional ``name``)."""
    name_part = (
        rf'\s+"{re.escape(name)}"' if name is not None else r'(?:\s+"(?:[^"\\]|\\.)*")?'
    )
    pattern = re.compile(
        rf"^\s*-\s+{re.escape(role)}{name_part}(?:\s+\[[^\]]+\])*?\s+\[ref=(e\d+)\]"
    )
    for line in snapshot.splitlines():
        match = pattern.match(line)
        if match:
            return f"@{match.group(1)}"
    raise AssertionError(
        f"No ref found for role={role!r} name={name!r} in snapshot:\n{snapshot}"
    )


class TestBrowserNotLaunched:
    """Test commands that require an open Tab when Session is pageless."""

    manager: Session = Session()

    def setup_method(self):
        self.manager = Session()

    async def test_snapshot_fails(self):
        resp = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert resp.success is False
        assert "no open tab" in resp.error.lower()

    async def test_url_fails(self):
        resp = await execute(self.manager, {"id": "r1", "action": "url", "params": {}})
        assert resp.success is False
        assert self.manager.has_tabs is False

    async def test_title_fails(self):
        resp = await execute(
            self.manager, {"id": "r1", "action": "title", "params": {}}
        )
        assert resp.success is False

    async def test_tabs_fails(self):
        resp = await execute(self.manager, {"id": "r1", "action": "tabs", "params": {}})
        assert resp.success is False

    async def test_cookies_fails_when_pageless(self):
        resp = await execute(
            self.manager, {"id": "r1", "action": "cookies", "params": {"op": "list"}}
        )
        assert resp.success is False
        assert "no open tab" in resp.error.lower()
        assert self.manager.has_tabs is False

    async def test_scroll_fails(self):
        resp = await execute(
            self.manager,
            {"id": "r1", "action": "scroll", "params": {"direction": "down"}},
        )
        assert resp.success is False

    async def test_quit_succeeds_via_registry(self) -> None:
        """Quit on an inactive Session succeeds cleanly through SessionRegistry."""
        registry = SessionRegistry(
            default_timeout_s=60.0,
            on_shutdown=lambda _reason: None,
            browser_launcher=FakeBrowserLauncher(),
            settle_config=FAST_SETTLE_CONFIG,
        )
        resp = await execute(registry, {"id": "r1", "action": "quit", "params": {}})
        assert resp.success is True


class TestOpenFailure:
    async def test_open_fails_loudly_when_browser_or_tab_has_been_closed(self) -> None:
        launcher = FakeBrowserLauncher()
        runtime = BrowserRuntime(browser_id="solo", browser_launcher=launcher)
        session = Session(
            name="solo", browser=runtime, settle_config=FAST_SETTLE_CONFIG
        )
        first = await execute(
            session,
            {"id": "r0", "action": "open", "params": {"url": "https://initial.test"}},
        )
        assert isinstance(first, OkResponse)
        tab = launcher.last_browser("solo").tabs[0]
        # Simulate a dead Tab without triggering close-listener teardown.
        tab.closed = True

        resp = await execute(
            session,
            {"id": "r1", "action": "open", "params": {"url": "https://example.com"}},
        )
        assert isinstance(resp, ErrorResponse)
        assert "has been closed" in resp.error
        assert len(launcher.launches) == 1
        await runtime.close()

    @pytest.mark.parametrize(
        ("extra_params", "expected_config"),
        [
            (
                {
                    "headless": False,
                    "timeout": 42,
                    "proxy": "http://127.0.0.1:8888",
                    "geoip": False,
                    "locale": "fr-FR",
                },
                BrowserLaunchConfig(
                    headless=False,
                    proxy="http://127.0.0.1:8888",
                    geoip=False,
                    locale="fr-FR",
                ),
            ),
            ({}, BrowserLaunchConfig()),
        ],
    )
    async def test_open_passes_launch_config_to_browser_runtime(
        self,
        tmp_path: Path,
        extra_params: dict[str, object],
        expected_config: BrowserLaunchConfig,
    ) -> None:
        launcher = FakeBrowserLauncher()
        params = dict(extra_params)
        if params:
            prof = str(tmp_path / "prof")
            params["persistent"] = prof
            expected_config = expected_config.model_copy(update={"persistent": prof})

        runtime = BrowserRuntime(
            browser_id="cfg",
            browser_launcher=launcher,
            identity_provider=FakeIdentityProvider(),
        )
        session = Session(name="cfg", browser=runtime, settle_config=FAST_SETTLE_CONFIG)

        resp = await execute(
            session,
            {
                "id": "r1",
                "action": "open",
                "session": "cfg",
                "params": {"url": "https://example.com", **params},
            },
        )
        assert isinstance(resp, OkResponse)
        assert len(launcher.launches) == 1
        assert launcher.launches[0].config == expected_config
        await runtime.close()

    async def test_open_rejects_conflicting_flags_on_active_session_without_navigating(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        launcher = FakeBrowserLauncher()
        runtime = BrowserRuntime(browser_id="solo", browser_launcher=launcher)
        session = Session(
            name="solo", browser=runtime, settle_config=FAST_SETTLE_CONFIG
        )

        first = await execute(
            session,
            {
                "id": "r1",
                "action": "open",
                "session": "solo",
                "params": {"url": "https://initial.test", "locale": "en-US"},
            },
        )
        assert isinstance(first, OkResponse)
        tab = launcher.last_browser("solo").tabs[0]
        assert tab.goto_urls == ["https://initial.test"]

        with caplog.at_level(logging.WARNING, logger="camou_cli.browser"):
            resp = await execute(
                session,
                {
                    "id": "r2",
                    "action": "open",
                    "session": "solo",
                    "params": {
                        "url": "https://next.test",
                        "headless": False,
                        "locale": "fr-FR",
                    },
                },
            )

        assert isinstance(resp, ErrorResponse)
        assert FLAG_HEADED in resp.error
        assert FLAG_LOCALE in resp.error
        assert tab.goto_urls == ["https://initial.test"]
        assert tab.url == "https://initial.test"
        assert "Rejected conflicting launch flags" in caplog.text
        assert "session=solo browser=solo shared=False" in caplog.text
        await runtime.close()

    async def test_close_on_last_tab_returns_closed_true(self) -> None:
        launcher = FakeBrowserLauncher()
        runtime = BrowserRuntime(
            browser_id="pool", shared=True, browser_launcher=launcher
        )
        session = Session(
            name="w1",
            browser=runtime,
            share="pool",
            settle_config=FAST_SETTLE_CONFIG,
        )
        _ = await execute(
            session,
            {"id": "o1", "action": "open", "params": {"url": "https://only"}},
        )
        tab = launcher.last_browser("pool").tabs[0]

        resp = await execute(session, {"id": "ct", "action": "close", "params": {}})
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.closed is True
        assert tab.closed is True
        assert session.has_tabs is False
        await runtime.close()


class TestSelectAction:
    async def test_select_dispatches_by_role(self) -> None:
        launcher = FakeBrowserLauncher()
        runtime = BrowserRuntime(browser_id="sel", browser_launcher=launcher)
        session = Session(name="sel", browser=runtime, settle_config=FAST_SETTLE_CONFIG)
        _ = await execute(
            session,
            {"id": "o1", "action": "open", "params": {"url": "https://sel.test"}},
        )
        tab = launcher.last_browser("sel").tabs[0]
        tab._aria_snapshot_override = "\n".join(
            [
                '- combobox "Color" [ref=e1]',
                '- checkbox "Agree" [ref=e2]',
                '- switch "Dark" [ref=e3]',
                '- radio "Small" [ref=e4]',
            ]
        )
        _ = await execute(session, {"id": "s0", "action": "snapshot", "params": {}})

        # Dropdown requires option label.
        ok_drop = await execute(
            session,
            {"id": "d1", "action": "select", "params": {"ref": "@e1", "value": "Blue"}},
        )
        assert isinstance(ok_drop, OkResponse)
        assert tab.selected_options[-1].text == "Blue"
        err_drop = await execute(
            session, {"id": "d2", "action": "select", "params": {"ref": "@e1"}}
        )
        assert isinstance(err_drop, ErrorResponse)

        # Checkbox: toggles when omitted, sets true/false, rejects invalid values.
        assert isinstance(
            await execute(
                session, {"id": "c1", "action": "select", "params": {"ref": "@e2"}}
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e2"] is True
        assert isinstance(
            await execute(
                session, {"id": "c2", "action": "select", "params": {"ref": "@e2"}}
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e2"] is False
        assert isinstance(
            await execute(
                session,
                {
                    "id": "c3",
                    "action": "select",
                    "params": {"ref": "@e2", "value": "TRUE"},
                },
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e2"] is True
        assert isinstance(
            await execute(
                session,
                {
                    "id": "c4",
                    "action": "select",
                    "params": {"ref": "@e2", "value": "false"},
                },
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e2"] is False
        assert isinstance(
            await execute(
                session,
                {
                    "id": "c5",
                    "action": "select",
                    "params": {"ref": "@e2", "value": "maybe"},
                },
            ),
            ErrorResponse,
        )

        # Switch supports explicit boolean and toggle.
        assert isinstance(
            await execute(
                session,
                {
                    "id": "w1",
                    "action": "select",
                    "params": {"ref": "@e3", "value": "true"},
                },
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e3"] is True

        # Radio checks idempotently and rejects values.
        assert isinstance(
            await execute(
                session, {"id": "r1", "action": "select", "params": {"ref": "@e4"}}
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e4"] is True
        assert isinstance(
            await execute(
                session, {"id": "r2", "action": "select", "params": {"ref": "@e4"}}
            ),
            OkResponse,
        )
        assert tab.checked_states["aria-ref=e4"] is True
        assert isinstance(
            await execute(
                session,
                {
                    "id": "r3",
                    "action": "select",
                    "params": {"ref": "@e4", "value": "Small"},
                },
            ),
            ErrorResponse,
        )

        await runtime.close()


class _CommandClock:
    def __init__(self) -> None:
        self.now_s: float = 50.0
        self._scheduled: list[tuple[float, Callable[[], None]]] = []

    def monotonic(self) -> float:
        return self.now_s

    def schedule(self, delay_ms: int, fn: Callable[[], None]) -> None:
        self._scheduled.append((self.now_s + delay_ms / 1000.0, fn))
        self._scheduled.sort(key=lambda item: item[0])

    def advance(self, ms: float) -> None:
        target_s = self.now_s + ms / 1000.0
        while self._scheduled and self._scheduled[0][0] <= target_s + 1e-9:
            at_s, fn = self._scheduled.pop(0)
            self.now_s = max(self.now_s, at_s)
            fn()
        self.now_s = target_s


class _PostSettleLocator:
    def __init__(
        self,
        page: "_PostSettlePage",
        selector: str,
    ) -> None:
        self._page: _PostSettlePage = page
        self._selector: str = selector

    async def aria_snapshot(self, *, mode: str = "default") -> str:
        assert mode == "ai"
        return self._page.aria_snapshots[self._page.url]

    async def evaluate(self, js: str) -> object:
        del js
        return None

    async def click(self, *, force: bool = False) -> None:
        assert force is True
        if self._page.on_click is not None:
            self._page.on_click()


class _PostSettlePage:
    def __init__(self, clock: _CommandClock) -> None:
        self.clock: _CommandClock = clock
        self.url: str = "about:blank"
        self.titles: dict[str, str] = {}
        self.aria_snapshots: dict[str, str] = {}
        self.title_calls: int = 0
        self.goto_urls: list[str] = []
        self.on_goto: Callable[[str], None] | None = None
        self.on_click: Callable[[], None] | None = None
        self.listeners: dict[str, list[Callable[..., None]]] = {}
        self.mutation_count: int = 0
        self.last_mutation_at_ms: float = 0.0
        self.observer_installed: bool = False
        self.globals: dict[str, str] = {}

    def on(self, event: str, fn: Callable[..., None]) -> None:
        self.listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event: str, fn: Callable[..., None]) -> None:
        if event in self.listeners:
            self.listeners[event] = [f for f in self.listeners[event] if f != fn]

    async def goto(self, url: str, *, wait_until: str = "load") -> None:
        del wait_until
        self.goto_urls.append(url)
        self.url = url
        if self.on_goto is not None:
            self.on_goto(url)

    async def title(self) -> str:
        self.title_calls += 1
        return self.titles[self.url]

    def trigger_mutation(self) -> None:
        self.mutation_count += 1
        self.last_mutation_at_ms = self.clock.now_s * 1000.0

    async def wait_for_timeout(self, ms: float) -> None:
        self.clock.advance(ms)

    def locator(self, selector: str) -> _PostSettleLocator:
        return _PostSettleLocator(self, selector)

    async def evaluate(self, js: str, arg: object = None) -> object:
        if isinstance(arg, list):
            pair = cast("list[str]", arg)
            key, fresh = pair[0], pair[1]
            if key not in self.globals:
                self.globals[key] = fresh
            return self.globals[key]
        if isinstance(arg, str):
            if "new MutationObserver" in js:
                self.observer_installed = True
                self.mutation_count = 0
                self.last_mutation_at_ms = 0.0
                return None
            if "delete globalThis" in js:
                self.observer_installed = False
                return None
            if not self.observer_installed:
                return None
            idle_ms = (
                max(0.0, self.clock.now_s * 1000.0 - self.last_mutation_at_ms)
                if self.last_mutation_at_ms > 0
                else -1.0
            )
            return {"count": self.mutation_count, "idleMs": idle_ms}
        return None


class _SinglePageContext:
    def __init__(self, page: _PostSettlePage) -> None:
        self.pages: list[_PostSettlePage] = [page]


class _SinglePageLaunchedBrowser:
    def __init__(self, page: _PostSettlePage) -> None:
        self._context: _SinglePageContext = _SinglePageContext(page)

    @property
    def context(self) -> BrowserContext:
        return cast(BrowserContext, cast(object, self._context))

    async def close(self) -> None:
        pass


class _SinglePageLauncher:
    def __init__(self, page: _PostSettlePage) -> None:
        self._page: _PostSettlePage = page

    async def launch(self, request: BrowserLaunchRequest) -> BrowserLaunchResult:
        del request
        return BrowserLaunchResult(
            browser=_SinglePageLaunchedBrowser(self._page),
            initial_page=cast(Page, cast(object, self._page)),
        )


def _make_observed_session(
    clock: _CommandClock,
    page: _PostSettlePage,
) -> Session:
    runtime = BrowserRuntime(
        browser_id="obs", browser_launcher=_SinglePageLauncher(page)
    )
    return Session(
        name="obs",
        browser=runtime,
        settle_config=SettleConfig(
            detection_ms=100, quiet_ms=200, max_wait_ms=2000, poll_ms=50
        ),
        clock=clock.monotonic,
    )


class TestPostSettleMetadataUpdates:
    async def test_open_back_forward_read_post_settle_url_title_once(self) -> None:
        clock = _CommandClock()
        page = _PostSettlePage(clock)
        page.titles = {
            "https://start.test": "Start",
            "https://redirected.test": "Redirected",
            "https://second.test": "Second",
        }
        page.aria_snapshots = {
            "https://start.test": '- link "Go" [ref=e1]',
            "https://redirected.test": '- link "Go" [ref=e1]',
            "https://second.test": '- button "Back" [ref=e1]',
        }

        def _redirect_during_settle(url: str) -> None:
            if url == "https://start.test":

                def _finish_redirect() -> None:
                    page.globals.clear()
                    page.url = "https://redirected.test"
                    page.trigger_mutation()

                clock.schedule(50, _finish_redirect)

        page.on_goto = _redirect_during_settle
        session = _make_observed_session(clock, page)
        try:
            open_resp = await execute(
                session,
                {"id": "r1", "action": "open", "params": {"url": "https://start.test"}},
            )
            assert isinstance(open_resp, OkResponse)
            assert open_resp.data is not None
            assert open_resp.data.url == "https://redirected.test"
            assert open_resp.data.title == "Redirected"
            # First open also populates initial tabs via tab-change injection.
            after_first_open = page.title_calls
            assert after_first_open == 2
            assert session._history == ["https://redirected.test"]

            second_resp = await execute(
                session,
                {
                    "id": "r2",
                    "action": "open",
                    "params": {"url": "https://second.test"},
                },
            )
            assert isinstance(second_resp, OkResponse)
            assert page.title_calls == after_first_open + 1
            assert session._history == [
                "https://redirected.test",
                "https://second.test",
            ]

            back_resp = await execute(
                session, {"id": "r3", "action": "back", "params": {}}
            )
            assert isinstance(back_resp, OkResponse)
            assert back_resp.data is not None
            assert back_resp.data.url == "https://redirected.test"
            assert back_resp.data.title == "Redirected"
            assert page.title_calls == after_first_open + 2
            assert session._history == [
                "https://redirected.test",
                "https://second.test",
            ]

            fwd_resp = await execute(
                session, {"id": "r4", "action": "forward", "params": {}}
            )
            assert isinstance(fwd_resp, OkResponse)
            assert fwd_resp.data is not None
            assert fwd_resp.data.url == "https://second.test"
            assert fwd_resp.data.title == "Second"
            assert page.title_calls == after_first_open + 3
        finally:
            session.clear_local_state()

    async def test_click_records_immediate_delayed_and_redirected_history_once(
        self,
    ) -> None:
        clock = _CommandClock()
        page = _PostSettlePage(clock)
        page.titles = {
            "https://app.test/#/home": "Home",
            "https://app.test/#/immediate": "Immediate",
            "https://app.test/#/spa": "SPA",
            "https://app.test/#/final": "Final",
        }
        page.aria_snapshots = {
            "https://app.test/#/home": '- link "Next" [ref=e1]',
            "https://app.test/#/immediate": '- link "SPA" [ref=e1]',
            "https://app.test/#/spa": '- link "Redirect" [ref=e1]',
            "https://app.test/#/final": '- button "Stay" [ref=e1]',
        }
        session = _make_observed_session(clock, page)
        try:
            _ = await execute(
                session,
                {
                    "id": "r0",
                    "action": "open",
                    "params": {"url": "https://app.test/#/home"},
                },
            )

            # 1. Immediate navigation during click -> pushed once.
            def _immediate_nav() -> None:
                page.url = "https://app.test/#/immediate"

            page.on_click = _immediate_nav
            _ = await execute(
                session, {"id": "r1", "action": "click", "params": {"ref": "@e1"}}
            )
            assert session._history == [
                "https://app.test/#/home",
                "https://app.test/#/immediate",
            ]

            # 2. Delayed SPA navigation during settle -> pushed once.
            def _delayed_spa() -> None:
                def _route() -> None:
                    page.url = "https://app.test/#/spa"
                    page.trigger_mutation()

                clock.schedule(50, _route)

            page.on_click = _delayed_spa
            _ = await execute(
                session, {"id": "r2", "action": "click", "params": {"ref": "@e1"}}
            )
            assert session._history == [
                "https://app.test/#/home",
                "https://app.test/#/immediate",
                "https://app.test/#/spa",
            ]

            # 3. Click changes URL then redirects during settle -> only final URL.
            def _click_and_redirect() -> None:
                page.url = "https://app.test/#/bounce"

                def _finish() -> None:
                    page.url = "https://app.test/#/final"
                    page.trigger_mutation()

                clock.schedule(50, _finish)

            page.on_click = _click_and_redirect
            _ = await execute(
                session, {"id": "r3", "action": "click", "params": {"ref": "@e1"}}
            )
            assert session._history == [
                "https://app.test/#/home",
                "https://app.test/#/immediate",
                "https://app.test/#/spa",
                "https://app.test/#/final",
            ]

            # 4. No-op click leaves history untouched and returns unchanged snapshot.
            page.on_click = None
            noop_resp = await execute(
                session, {"id": "r4", "action": "click", "params": {"ref": "@e1"}}
            )
            assert isinstance(noop_resp, OkResponse)
            assert noop_resp.data is not None
            assert noop_resp.data.snapshot_unchanged is True
            assert session._history == [
                "https://app.test/#/home",
                "https://app.test/#/immediate",
                "https://app.test/#/spa",
                "https://app.test/#/final",
            ]
        finally:
            session.clear_local_state()

    async def test_failed_observed_command_does_not_settle_or_snapshot(self) -> None:
        clock = _CommandClock()
        page = _PostSettlePage(clock)
        page.titles = {"https://start.test": "Start"}
        page.aria_snapshots = {"https://start.test": '- button "Go" [ref=e1]'}
        session = _make_observed_session(clock, page)
        try:
            _ = await execute(
                session,
                {"id": "r1", "action": "open", "params": {"url": "https://start.test"}},
            )
            now_before = clock.now_s

            back_err = await execute(
                session, {"id": "r2", "action": "back", "params": {}}
            )
            assert isinstance(back_err, ErrorResponse)
            assert "no previous" in back_err.error.lower()
            assert clock.now_s == now_before
            for event in (
                "request",
                "requestfinished",
                "requestfailed",
                "framenavigated",
            ):
                assert page.listeners.get(event, []) == []
            assert page.observer_installed is False
        finally:
            session.clear_local_state()


class TestBrowserIntegration:
    """Integration tests that launch a real Camoufox browser.

    These tests are slower and require camoufox to be installed.
    Mark with 'integration' to allow skipping in CI.
    """

    manager: SessionRegistry = SessionRegistry(
        default_timeout_s=60.0, on_shutdown=lambda _reason: None
    )

    @pytest.fixture(autouse=True)
    async def setup_browser(self) -> AsyncIterator[None]:
        self.manager = SessionRegistry(
            default_timeout_s=60.0, on_shutdown=lambda _reason: None
        )
        yield
        await self.manager.shutdown_all()

    @pytest.mark.integration
    async def test_open_and_navigate(self):
        resp = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.url is not None
        assert "example.com" in resp.data.url
        assert resp.data.title != ""

    @pytest.mark.integration
    async def test_url_after_open(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(self.manager, {"id": "r2", "action": "url", "params": {}})
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.url is not None
        assert "example.com" in resp.data.url

    @pytest.mark.integration
    async def test_title_after_open(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "title", "params": {}}
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.title is not None
        assert "Example" in resp.data.title

    @pytest.mark.integration
    async def test_snapshot(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "snapshot", "params": {}}
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.snapshot is not None
        assert "[ref=e" in resp.data.snapshot

    @pytest.mark.integration
    async def test_snapshot_interactive(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager,
            {"id": "r2", "action": "snapshot", "params": {"interactive": True}},
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        snapshot = resp.data.snapshot
        assert snapshot is not None
        assert "link" in snapshot

    @pytest.mark.integration
    async def test_click_link(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        # Take snapshot to build refs
        snap = await execute(
            self.manager,
            {"id": "r2", "action": "snapshot", "params": {"interactive": True}},
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "link")
        resp = await execute(
            self.manager,
            {"id": "r3", "action": "click", "params": {"ref": ref}},
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_click_invalid_ref(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "click", "params": {"ref": "@e999"}}
        )
        assert resp.success is False
        assert "not found" in resp.error.lower()

    @pytest.mark.integration
    async def test_eval(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager,
            {"id": "r2", "action": "eval", "params": {"expression": "1 + 1"}},
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result == 2

    @pytest.mark.integration
    async def test_eval_document_title(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager,
            {"id": "r2", "action": "eval", "params": {"expression": "document.title"}},
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert isinstance(resp.data.result, str)
        assert "Example" in resp.data.result

    @pytest.mark.integration
    async def test_screenshot_base64(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "screenshot", "params": {}}
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.base64 is not None
        assert len(resp.data.base64) > 100

    @pytest.mark.integration
    async def test_screenshot_to_file(self, tmp_path: Path):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        path = str(tmp_path / "test.png")
        resp = await execute(
            self.manager, {"id": "r2", "action": "screenshot", "params": {"path": path}}
        )
        assert resp.success is True
        import os

        assert os.path.exists(path)
        assert os.path.getsize(path) > 100

    @pytest.mark.integration
    async def test_scroll(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "scroll",
                "params": {"direction": "down", "amount": 200},
            },
        )
        assert resp.success is True
        # The X axis is a distinct branch in the handler (scrollBy(dx, 0)).
        right = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "scroll",
                "params": {"direction": "right", "amount": 200},
            },
        )
        assert right.success is True
        left = await execute(
            self.manager,
            {
                "id": "r4",
                "action": "scroll",
                "params": {"direction": "left", "amount": 200},
            },
        )
        assert left.success is True

    @pytest.mark.integration
    async def test_wait_ms(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "wait", "params": {"ms": 100}}
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_back_forward_history(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        _ = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "open",
                "params": {
                    "url": "https://www.iana.org/domains/reserved",
                    "headless": True,
                },
            },
        )
        # Go back
        resp = await execute(self.manager, {"id": "r3", "action": "back", "params": {}})
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.url is not None
        assert "example.com" in resp.data.url
        # Go forward
        resp = await execute(
            self.manager, {"id": "r4", "action": "forward", "params": {}}
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.url is not None
        assert "iana.org" in resp.data.url

    @pytest.mark.integration
    async def test_back_at_start(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(self.manager, {"id": "r2", "action": "back", "params": {}})
        assert resp.success is False
        assert "no previous" in resp.error.lower()

    @pytest.mark.integration
    async def test_reload(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "reload", "params": {}}
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_tabs(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(self.manager, {"id": "r2", "action": "tabs", "params": {}})
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        tabs = resp.data.tabs
        assert tabs is not None
        assert len(tabs) >= 1
        assert tabs[0]["active"] is True

    @pytest.mark.integration
    async def test_cookies_list(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(
            self.manager, {"id": "r2", "action": "cookies", "params": {"op": "list"}}
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.cookies is not None

    @pytest.mark.integration
    async def test_close(self):
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(self.manager, {"id": "r2", "action": "quit", "params": {}})
        assert resp.success is True
        assert self.manager.active_sessions() == []

    @pytest.mark.integration
    async def test_reopen_after_close(self):
        """Test that browser can be relaunched after close."""
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        _ = await execute(self.manager, {"id": "r2", "action": "quit", "params": {}})
        resp = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_history_resets_after_close(self):
        """After close + reopen, back should fail (history cleared)."""
        _ = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        _ = await execute(self.manager, {"id": "r2", "action": "quit", "params": {}})
        _ = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "open",
                "params": {"url": "https://example.com", "headless": True},
            },
        )
        resp = await execute(self.manager, {"id": "r4", "action": "back", "params": {}})
        assert resp.success is False


class TestFixtureIntegration:
    """Integration tests using local HTML fixture (no network needed)."""

    manager: SessionRegistry = SessionRegistry(
        default_timeout_s=60.0, on_shutdown=lambda _reason: None
    )

    @pytest.fixture(autouse=True)
    async def setup_browser(self) -> AsyncIterator[None]:
        self.manager = SessionRegistry(
            default_timeout_s=60.0, on_shutdown=lambda _reason: None
        )
        _ = await execute(
            self.manager,
            {
                "id": "r0",
                "action": "open",
                "params": {"url": FIXTURE_URL, "headless": True},
            },
        )
        yield
        await self.manager.shutdown_all()

    @pytest.mark.integration
    async def test_fill(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "textbox")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "type",
                "params": {"ref": ref, "text": "Alice", "clear": True},
            },
        )
        assert resp.success is True
        # Verify value was set
        resp = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "eval",
                "params": {"expression": "document.getElementById('name').value"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result == "Alice"

    @pytest.mark.integration
    async def test_type(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "textbox")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "type",
                "params": {"ref": ref, "text": "Bob"},
            },
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_select(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "combobox")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "select",
                "params": {"ref": ref, "value": "Blue"},
            },
        )
        assert resp.success is True
        resp = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "eval",
                "params": {"expression": "document.getElementById('color').value"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result == "blue"

    @pytest.mark.integration
    async def test_check_toggle(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "checkbox")
        # Check
        resp = await execute(
            self.manager, {"id": "r2", "action": "select", "params": {"ref": ref}}
        )
        assert resp.success is True
        resp = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "eval",
                "params": {"expression": "document.getElementById('agree').checked"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result is True
        # Uncheck
        resp = await execute(
            self.manager, {"id": "r4", "action": "select", "params": {"ref": ref}}
        )
        assert resp.success is True
        resp = await execute(
            self.manager,
            {
                "id": "r5",
                "action": "eval",
                "params": {"expression": "document.getElementById('agree').checked"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result is False

    @pytest.mark.integration
    async def test_hover(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "button")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "hover",
                "params": {"ref": ref},
            },
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_click_button(self):
        """Click a non-link button and verify side effect."""
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "button")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "click",
                "params": {"ref": ref},
            },
        )
        assert resp.success is True
        resp = await execute(
            self.manager,
            {
                "id": "r3",
                "action": "eval",
                "params": {
                    "expression": "document.getElementById('output').textContent"
                },
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result == "clicked"

    @pytest.mark.integration
    async def test_press(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "textbox")
        # Focus the textbox first
        _ = await execute(
            self.manager,
            {"id": "r2", "action": "click", "params": {"ref": ref}},
        )
        resp = await execute(
            self.manager, {"id": "r3", "action": "press", "params": {"key": "Tab"}}
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_text_by_ref(self):
        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "heading")
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "text",
                "params": {"target": ref},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.text is not None
        assert "Test Page" in resp.data.text

    @pytest.mark.integration
    async def test_text_by_selector(self):
        resp = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "text",
                "params": {"target": "#output"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.text == "ready"

    @pytest.mark.integration
    async def test_cookies_export_import(self, tmp_path: Path):
        cookie_file = str(tmp_path / "cookies.json")
        # Export
        resp = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "cookies",
                "params": {"op": "export", "path": cookie_file},
            },
        )
        assert resp.success is True
        assert os.path.exists(cookie_file)
        # Import
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "cookies",
                "params": {"op": "import", "path": cookie_file},
            },
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_snapshot_scoped(self):
        resp = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "snapshot",
                "params": {"selector": "form"},
            },
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.snapshot is not None
        assert "textbox" in resp.data.snapshot
        # heading is outside form, should not appear
        assert "Test Page" not in resp.data.snapshot

    @pytest.mark.integration
    async def test_wait_selector(self):
        resp = await execute(
            self.manager,
            {
                "id": "r1",
                "action": "wait",
                "params": {"selector": "#output"},
            },
        )
        assert resp.success is True

    @pytest.mark.integration
    async def test_forward_at_end(self):
        resp = await execute(
            self.manager, {"id": "r1", "action": "forward", "params": {}}
        )
        assert resp.success is False
        assert "no next" in resp.error.lower()

    @pytest.mark.integration
    async def test_click_waits_for_delayed_banner_dismissal(self):
        html = (
            "data:text/html,"
            "<div id='banner'>"
            "<button type='button' onclick=\""
            "document.getElementById('banner').dataset.closing='1';"
            "setTimeout(() => document.getElementById('banner').remove(), 400)"
            '">Accept All</button>'
            "</div>"
            "<main><h1>Article</h1></main>"
        )
        open_resp = await execute(
            self.manager,
            {"id": "r1", "action": "open", "params": {"url": html, "headless": True}},
        )
        assert isinstance(open_resp, OkResponse)
        assert open_resp.data is not None
        assert open_resp.data.snapshot is not None
        assert "Accept All" in open_resp.data.snapshot

        btn_ref = _find_ref(open_resp.data.snapshot, "button", name="Accept All")
        click_resp = await execute(
            self.manager,
            {"id": "r2", "action": "click", "params": {"ref": btn_ref}},
        )
        assert isinstance(click_resp, OkResponse)
        assert click_resp.data is not None
        assert click_resp.data.snapshot is None
        assert click_resp.data.snapshot_diff is not None
        assert "Accept All" in click_resp.data.snapshot_diff
        assert click_resp.data.snapshot_path is not None
        with open(click_resp.data.snapshot_path, encoding="utf-8") as f:
            full_after = f.read()
        assert "Accept All" not in full_after
        assert "Article" in full_after

    @pytest.mark.integration
    async def test_click_navigation_returns_full_snapshot(self):
        import http.server
        import threading
        from typing import override

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                body = (
                    b"<h1>Page 2</h1><button>Done</button>"
                    if self.path == "/p2"
                    else b'<a href="/p2">Go Page 2</a><p>Start</p>'
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                _ = self.wfile.write(body)

            @override
            def log_message(self, format: str, *args: object) -> None:
                del format, args

        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            open_resp = await execute(
                self.manager,
                {
                    "id": "r1",
                    "action": "open",
                    "params": {
                        "url": f"http://127.0.0.1:{port}/p1",
                        "headless": True,
                    },
                },
            )
            assert isinstance(open_resp, OkResponse) and open_resp.data is not None
            assert open_resp.data.snapshot is not None
            link_ref = _find_ref(open_resp.data.snapshot, "link")
            click_resp = await execute(
                self.manager,
                {"id": "r2", "action": "click", "params": {"ref": link_ref}},
            )
            assert isinstance(click_resp, OkResponse)
            assert click_resp.data is not None
            assert click_resp.data.snapshot is not None
            assert click_resp.data.snapshot_diff is None
            assert "Page 2" in click_resp.data.snapshot
        finally:
            srv.shutdown()
            srv.server_close()

    @pytest.mark.integration
    async def test_noop_click_returns_unchanged_with_path(self):
        html = "data:text/html,<button type='button'>Noop</button>"
        open_resp = await execute(
            self.manager,
            {"id": "r1", "action": "open", "params": {"url": html, "headless": True}},
        )
        assert isinstance(open_resp, OkResponse) and open_resp.data is not None
        assert open_resp.data.snapshot is not None
        btn_ref = _find_ref(open_resp.data.snapshot, "button")
        # First click moves focus ([active]) onto the button;
        # second click is a true no-op.
        first_click = await execute(
            self.manager,
            {"id": "r2", "action": "click", "params": {"ref": btn_ref}},
        )
        assert isinstance(first_click, OkResponse)
        assert first_click.data is not None
        baseline_path = first_click.data.snapshot_path
        assert baseline_path is not None

        second_click = await execute(
            self.manager,
            {"id": "r3", "action": "click", "params": {"ref": btn_ref}},
        )
        assert isinstance(second_click, OkResponse)
        assert second_click.data is not None
        assert second_click.data.snapshot is None
        assert second_click.data.snapshot_diff is None
        assert second_click.data.snapshot_unchanged is True
        assert second_click.data.snapshot_path == baseline_path
        assert os.path.exists(baseline_path)

    @pytest.mark.integration
    async def test_type_returns_diff_quickly(self):
        import time

        snap = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap, OkResponse) and snap.data is not None
        assert snap.data.snapshot is not None
        ref = _find_ref(snap.data.snapshot, "textbox")
        t0 = time.monotonic()
        resp = await execute(
            self.manager,
            {
                "id": "r2",
                "action": "type",
                "params": {"ref": ref, "text": "Bob", "humanize": False},
            },
        )
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.snapshot_diff is not None
        assert "Bob" in resp.data.snapshot_diff

    @pytest.mark.integration
    async def test_eval_does_not_return_snapshot(self):
        resp = await execute(
            self.manager,
            {"id": "r1", "action": "eval", "params": {"expression": "1 + 1"}},
        )
        assert isinstance(resp, OkResponse)
        assert resp.data is not None
        assert resp.data.result == 2
        assert resp.data.snapshot is None
        assert resp.data.snapshot_diff is None
        assert resp.data.snapshot_unchanged is None
        assert resp.data.snapshot_path is None

    @pytest.mark.integration
    async def test_explicit_snapshot_always_returns_full(self):
        first = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        second = await execute(
            self.manager, {"id": "r2", "action": "snapshot", "params": {}}
        )
        assert isinstance(first, OkResponse) and isinstance(second, OkResponse)
        assert second.data is not None
        assert second.data.snapshot is not None
        assert second.data.snapshot_unchanged is None
        assert second.data.snapshot_diff is None

    @pytest.mark.integration
    async def test_close_cleans_up_snapshot_temp_dir(self):
        snap_resp = await execute(
            self.manager, {"id": "r1", "action": "snapshot", "params": {}}
        )
        assert isinstance(snap_resp, OkResponse)
        assert snap_resp.data is not None
        snap_path = snap_resp.data.snapshot_path
        assert snap_path is not None
        assert os.path.exists(snap_path)

        quit_resp = await execute(
            self.manager, {"id": "r2", "action": "quit", "params": {}}
        )
        assert quit_resp.success is True
        assert not os.path.exists(snap_path)
