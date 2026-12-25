"""Tests for humanized and non-humanized typing via Session action execution."""

from collections.abc import AsyncIterator
from typing import NamedTuple

import pytest

from camou_cli.browser import BrowserRuntime
from camou_cli.protocol import (
    OkResponse,
    OpenCommand,
    OpenParams,
    TypeCommand,
    TypeParams,
)
from camou_cli.sessions._actions import execute_action
from camou_cli.sessions._session import Session

from .fake_browser import (
    FAST_SETTLE_CONFIG,
    FakeBrowserLauncher,
    FakeTab,
    RecordedTextInput,
)


class _TypingFixture(NamedTuple):
    session: Session
    tab: FakeTab


@pytest.fixture
async def fake_session() -> AsyncIterator[_TypingFixture]:
    launcher = FakeBrowserLauncher()
    runtime = BrowserRuntime(browser_id="typing", browser_launcher=launcher)
    session = Session(name="typing", browser=runtime, settle_config=FAST_SETTLE_CONFIG)
    resp = await execute_action(
        session,
        OpenCommand(id="open", params=OpenParams(url="https://typing.test")),
    )
    assert isinstance(resp, OkResponse)
    try:
        yield _TypingFixture(
            session=session, tab=launcher.last_browser("typing").tabs[0]
        )
    finally:
        await runtime.close()


async def test_type_humanized_presses_with_dwell(fake_session: _TypingFixture) -> None:
    resp = await execute_action(
        fake_session.session,
        TypeCommand(id="r1", params=TypeParams(ref="@e1", text="hi there")),
    )
    assert isinstance(resp, OkResponse)
    assert fake_session.tab.sequential_text == []
    assert fake_session.tab.key_presses
    assert all(
        press.selector == "aria-ref=e1" and press.delay is not None
        for press in fake_session.tab.key_presses
    )


async def test_type_no_humanize_uses_press_sequentially(
    fake_session: _TypingFixture,
) -> None:
    resp = await execute_action(
        fake_session.session,
        TypeCommand(
            id="r1",
            params=TypeParams(ref="@e1", text="hi", humanize=False),
        ),
    )
    assert isinstance(resp, OkResponse)
    assert fake_session.tab.sequential_text == [RecordedTextInput("aria-ref=e1", "hi")]
    assert fake_session.tab.key_presses == []


async def test_type_clear_humanized_clears_then_types(
    fake_session: _TypingFixture,
) -> None:
    resp = await execute_action(
        fake_session.session,
        TypeCommand(id="r1", params=TypeParams(ref="@e1", text="abc", clear=True)),
    )
    assert isinstance(resp, OkResponse)
    assert fake_session.tab.filled_text == [RecordedTextInput("aria-ref=e1", "")]
    assert fake_session.tab.key_presses


async def test_type_clear_no_humanize_sets_value(fake_session: _TypingFixture) -> None:
    resp = await execute_action(
        fake_session.session,
        TypeCommand(
            id="r1",
            params=TypeParams(ref="@e1", text="abc", clear=True, humanize=False),
        ),
    )
    assert isinstance(resp, OkResponse)
    assert fake_session.tab.filled_text == [RecordedTextInput("aria-ref=e1", "abc")]
    assert fake_session.tab.key_presses == []


async def test_type_submit_presses_enter(fake_session: _TypingFixture) -> None:
    resp = await execute_action(
        fake_session.session,
        TypeCommand(
            id="r1",
            params=TypeParams(ref="@e1", text="query", humanize=False, submit=True),
        ),
    )
    assert isinstance(resp, OkResponse)
    assert fake_session.tab.sequential_text == [
        RecordedTextInput("aria-ref=e1", "query")
    ]
    assert len(fake_session.tab.key_presses) == 1
    assert fake_session.tab.key_presses[0].selector == "aria-ref=e1"
    assert fake_session.tab.key_presses[0].key == "Enter"
