"""Tests for humanized and non-humanized typing via public Session execution."""

from collections.abc import AsyncIterator

import pytest

from camoufox_cli.browser import BrowserRuntime
from camoufox_cli.protocol import (
    FillCommand,
    OkResponse,
    OpenCommand,
    OpenParams,
    RefTextParams,
    TypeCommand,
)
from camoufox_cli.sessions import Session, execute_action

from .fake_browser import (
    FAST_SETTLE_CONFIG,
    FakeBrowserLauncher,
    FakeTab,
    RecordedTextInput,
)


@pytest.fixture
async def fake_session() -> AsyncIterator[tuple[Session, FakeTab]]:
    launcher = FakeBrowserLauncher()
    runtime = BrowserRuntime(browser_id="typing", browser_launcher=launcher)
    session = Session(name="typing", browser=runtime, settle_config=FAST_SETTLE_CONFIG)
    resp = await execute_action(
        session,
        OpenCommand(id="open", params=OpenParams(url="https://typing.test")),
    )
    assert isinstance(resp, OkResponse)
    try:
        yield session, launcher.last_browser("typing").tabs[0]
    finally:
        await runtime.close()


async def test_type_humanized_presses_with_dwell(
    fake_session: tuple[Session, FakeTab],
) -> None:
    session, tab = fake_session
    resp = await execute_action(
        session,
        TypeCommand(id="r1", params=RefTextParams(ref="@e1", text="hi there")),
    )
    assert isinstance(resp, OkResponse)
    assert tab.sequential_text == []
    assert tab.key_presses
    assert all(
        press.selector == "aria-ref=e1" and press.delay is not None
        for press in tab.key_presses
    )


async def test_type_no_humanize_uses_press_sequentially(
    fake_session: tuple[Session, FakeTab],
) -> None:
    session, tab = fake_session
    resp = await execute_action(
        session,
        TypeCommand(
            id="r1",
            params=RefTextParams(ref="@e1", text="hi", humanize=False),
        ),
    )
    assert isinstance(resp, OkResponse)
    assert tab.sequential_text == [RecordedTextInput("aria-ref=e1", "hi")]
    assert tab.key_presses == []


async def test_fill_humanized_clears_then_types(
    fake_session: tuple[Session, FakeTab],
) -> None:
    session, tab = fake_session
    resp = await execute_action(
        session,
        FillCommand(id="r1", params=RefTextParams(ref="@e1", text="abc")),
    )
    assert isinstance(resp, OkResponse)
    assert tab.filled_text == [RecordedTextInput("aria-ref=e1", "")]
    assert tab.key_presses


async def test_fill_no_humanize_sets_value(
    fake_session: tuple[Session, FakeTab],
) -> None:
    session, tab = fake_session
    resp = await execute_action(
        session,
        FillCommand(
            id="r1",
            params=RefTextParams(ref="@e1", text="abc", humanize=False),
        ),
    )
    assert isinstance(resp, OkResponse)
    assert tab.filled_text == [RecordedTextInput("aria-ref=e1", "abc")]
    assert tab.key_presses == []
