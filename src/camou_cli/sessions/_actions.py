"""Session Tab action execution, post-action settling, and Tab-diff injection."""

from __future__ import annotations

import base64
import io
import json
import logging
from typing import NamedTuple, cast

from humantyping import HumanTyper
from playwright._impl._api_structures import SetCookieParam
from playwright.async_api import Locator
from pydantic import JsonValue

from ..browser import LaunchConfigConflictError
from ..observation import RefEntry, SettledTab
from ..protocol import (
    BackCommand,
    ClickCommand,
    CloseCommand,
    CookiesCommand,
    CookiesParams,
    EvalCommand,
    EvalParams,
    ForwardCommand,
    HoverCommand,
    OkResponse,
    OpenCommand,
    OpenParams,
    PathParams,
    PdfCommand,
    PressCommand,
    PressParams,
    RefParams,
    ReloadCommand,
    Response,
    ResponseData,
    ScreenshotCommand,
    ScreenshotParams,
    ScrollCommand,
    ScrollDirection,
    ScrollParams,
    SelectCommand,
    SelectParams,
    SessionActionCommand,
    SnapshotCommand,
    SnapshotParams,
    SwitchCommand,
    SwitchParams,
    TabsCommand,
    TextCommand,
    TextParams,
    TitleCommand,
    TypeCommand,
    TypeParams,
    UrlCommand,
    WaitCommand,
    WaitParams,
    error_response,
    ok_response,
)
from ._session import Session

logger = logging.getLogger(__name__)

# Mutating interaction and navigation commands wrapped in settle + snapshot.
_OBSERVED_ACTIONS = frozenset(
    {
        "open",
        "back",
        "forward",
        "reload",
        "switch",
        "close",
        "click",
        "type",
        "select",
        "hover",
        "press",
        "scroll",
    }
)


async def execute_action(session: Session, command: SessionActionCommand) -> Response:
    """Execute a validated Session command, applying observation and Tab diffs."""
    try:
        if command.action in _OBSERVED_ACTIONS:
            response = await _execute_observed(session, command)
        else:
            response = await _dispatch(session, command)
    except Exception as e:
        logger.exception(
            "Command %s (%s) failed for session=%s browser=%s",
            command.action,
            command.id,
            session.name,
            session.browser_id,
        )
        return error_response(command.id, str(e))

    if session.is_running:
        await _inject_tab_changes(session, response)

    return response


async def _inject_tab_changes(session: Session, response: Response) -> None:
    """Attach updated owned Tab metadata when the Session's Tab set changed."""
    if not isinstance(response, OkResponse):
        return

    changed_tabs = await session.tabs_if_changed()
    if changed_tabs is None:
        return

    if response.data is None:
        response.data = ResponseData()
    if response.data.tabs is None:
        response.data.tabs = changed_tabs


async def _execute_observed(
    session: Session, command: SessionActionCommand
) -> Response:
    """Run an action with post-action settling and snapshot diffing/capture."""
    logger.info(
        "Executing observed command %s (%s) for session=%s browser=%s",
        command.action,
        command.id,
        session.name,
        session.browser_id,
    )
    observation = await session.observe_action(
        lambda: _dispatch(session, command),
        should_observe=lambda resp: isinstance(resp, OkResponse),
    )
    response = observation.value
    if not isinstance(response, OkResponse) or observation.settled is None:
        return response

    await _apply_post_settle_updates(session, command, response, observation.settled)
    return response


async def _apply_post_settle_updates(
    session: Session,
    command: SessionActionCommand,
    response: OkResponse,
    settled: SettledTab,
) -> None:
    if isinstance(command, OpenCommand) or (
        isinstance(command, ClickCommand) and settled.url_changed
    ):
        logger.debug(
            "Recording navigation history %s after %s (session=%s browser=%s)",
            settled.url,
            command.action,
            session.name,
            session.browser_id,
        )
        session.push_history(settled.url)

    if response.data is None:
        response.data = ResponseData()

    if isinstance(command, (OpenCommand, BackCommand, ForwardCommand)):
        response.data.url = settled.url
        response.data.title = await settled.tab.title()

    outcome = settled.snapshot
    response.data.snapshot_path = outcome.file_path
    if outcome.kind == "full":
        response.data.snapshot = outcome.content
    elif outcome.kind == "diff":
        response.data.snapshot_diff = outcome.content
    else:
        response.data.snapshot_unchanged = True


async def _dispatch(session: Session, cmd: SessionActionCommand) -> Response:
    match cmd:
        case OpenCommand():
            return await _cmd_open(session, cmd.id, cmd.params)
        case BackCommand():
            return await _cmd_back(session, cmd.id)
        case ForwardCommand():
            return await _cmd_forward(session, cmd.id)
        case ReloadCommand():
            return await _cmd_reload(session, cmd.id)
        case UrlCommand():
            return await _cmd_url(session, cmd.id)
        case TitleCommand():
            return await _cmd_title(session, cmd.id)
        case SnapshotCommand():
            return await _cmd_snapshot(session, cmd.id, cmd.params)
        case ClickCommand():
            return await _cmd_click(session, cmd.id, cmd.params)
        case TypeCommand():
            return await _cmd_type(session, cmd.id, cmd.params)
        case SelectCommand():
            return await _cmd_select(session, cmd.id, cmd.params)
        case HoverCommand():
            return await _cmd_hover(session, cmd.id, cmd.params)
        case PressCommand():
            return await _cmd_press(session, cmd.id, cmd.params)
        case TextCommand():
            return await _cmd_text(session, cmd.id, cmd.params)
        case EvalCommand():
            return await _cmd_eval(session, cmd.id, cmd.params)
        case ScreenshotCommand():
            return await _cmd_screenshot(session, cmd.id, cmd.params)
        case PdfCommand():
            return await _cmd_pdf(session, cmd.id, cmd.params)
        case ScrollCommand():
            return await _cmd_scroll(session, cmd.id, cmd.params)
        case WaitCommand():
            return await _cmd_wait(session, cmd.id, cmd.params)
        case TabsCommand():
            return await _cmd_tabs(session, cmd.id)
        case SwitchCommand():
            return await _cmd_switch(session, cmd.id, cmd.params)
        case CloseCommand():
            return await _cmd_close(session, cmd.id)
        case CookiesCommand():
            return await _cmd_cookies(session, cmd.id, cmd.params)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _ResolvedRef(NamedTuple):
    entry: RefEntry
    locator: Locator


def _resolve_ref_with_entry(session: Session, ref_str: str) -> _ResolvedRef:
    """Resolve a ref string to its ``RefEntry`` and ``aria-ref=`` locator, or raise."""
    entry = session.resolve_ref(ref_str)
    if entry is None:
        raise ValueError(
            f"Ref @{ref_str.lstrip('@')} not found. "
            + "Run 'camou-cli snapshot' to refresh refs."
        )
    return _ResolvedRef(
        entry=entry,
        locator=session.get_page().locator(f"aria-ref={entry.ref}"),
    )


def _resolve_ref(session: Session, ref_str: str) -> Locator:
    """Resolve a ref string to an ``aria-ref=`` locator, or raise."""
    return _resolve_ref_with_entry(session, ref_str).locator


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


async def _cmd_open(session: Session, cmd_id: str, params: OpenParams) -> Response:
    try:
        page = await session.ensure_tab(config=params.launch_config())
    except LaunchConfigConflictError as e:
        return error_response(cmd_id, str(e))

    _ = await page.goto(params.url, wait_until="domcontentloaded")
    return ok_response(cmd_id)


async def _cmd_back(session: Session, cmd_id: str) -> Response:
    url = await session.go_back()
    if url is None:
        return error_response(cmd_id, "No previous page in history")
    return ok_response(cmd_id)


async def _cmd_forward(session: Session, cmd_id: str) -> Response:
    url = await session.go_forward()
    if url is None:
        return error_response(cmd_id, "No next page in history")
    return ok_response(cmd_id)


async def _cmd_reload(session: Session, cmd_id: str) -> Response:
    page = session.get_page()
    _ = await page.goto(page.url, wait_until="domcontentloaded")
    return ok_response(cmd_id)


async def _cmd_url(session: Session, cmd_id: str) -> Response:
    return ok_response(cmd_id, ResponseData(url=session.get_page().url))


async def _cmd_title(session: Session, cmd_id: str) -> Response:
    return ok_response(cmd_id, ResponseData(title=await session.get_page().title()))


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------


async def _cmd_snapshot(
    session: Session, cmd_id: str, params: SnapshotParams
) -> Response:
    outcome = await session.capture_snapshot(
        selector=params.selector,
        interactive=params.interactive,
    )
    return ok_response(
        cmd_id,
        ResponseData(snapshot=outcome.content, snapshot_path=outcome.file_path),
    )


# ---------------------------------------------------------------------------
# Interaction
# ---------------------------------------------------------------------------


async def _cmd_click(session: Session, cmd_id: str, params: RefParams) -> Response:
    locator = _resolve_ref(session, params.ref)
    page = session.get_page()

    blank_href = cast(
        "str | None",
        await locator.evaluate(
            "el => { const a = el.closest('a'); "
            + "return a && a.target === '_blank' ? a.href : null; }"
        ),
    )
    if blank_href:
        _ = await page.goto(blank_href, wait_until="domcontentloaded")
    else:
        await locator.click(force=True)

    return ok_response(cmd_id)


async def _cmd_type(session: Session, cmd_id: str, params: TypeParams) -> Response:
    """Type into a ref, optionally clearing first and/or pressing Enter after.

    Humanized typing clears with ``fill("")`` before ``HumanTyper``; non-humanized
    typing uses ``fill(text)`` when clearing and ``press_sequentially`` when appending.
    """
    locator = _resolve_ref(session, params.ref)
    if not params.humanize:
        if params.clear:
            await locator.fill(params.text)
        else:
            await locator.press_sequentially(params.text)
    else:
        if params.clear:
            await locator.fill("")
        if params.text:
            await HumanTyper(wpm=params.wpm).type(locator, params.text)
    if params.submit:
        await locator.press("Enter")
    return ok_response(cmd_id)


async def _cmd_select(session: Session, cmd_id: str, params: SelectParams) -> Response:
    """Dispatch ``select`` by ARIA role: checkbox/switch, radio, or dropdown."""
    entry, locator = _resolve_ref_with_entry(session, params.ref)

    if entry.role in {"checkbox", "switch"}:
        if params.value is None:
            checked = not await locator.is_checked()
        elif (lowered := params.value.lower()) in {"true", "false"}:
            checked = lowered == "true"
        else:
            raise ValueError(
                f"select on {entry.role} expects 'true', 'false', or no value; "
                + f"got {params.value!r}"
            )
        if checked:
            await locator.check(force=True)
        else:
            await locator.uncheck(force=True)
        return ok_response(cmd_id)

    if entry.role == "radio":
        if params.value is not None:
            raise ValueError(
                "select on radio does not accept a value; "
                + "pass the target radio's @ref directly"
            )
        await locator.check(force=True)
        return ok_response(cmd_id)

    if params.value is None:
        raise ValueError(f"select requires an option label for {entry.role}")

    _ = await locator.select_option(label=params.value)
    return ok_response(cmd_id)


async def _cmd_hover(session: Session, cmd_id: str, params: RefParams) -> Response:
    await _resolve_ref(session, params.ref).hover(force=True)
    return ok_response(cmd_id)


async def _cmd_press(session: Session, cmd_id: str, params: PressParams) -> Response:
    await session.get_page().keyboard.press(params.key)
    return ok_response(cmd_id)


# ---------------------------------------------------------------------------
# Data extraction
# ---------------------------------------------------------------------------


async def _cmd_text(session: Session, cmd_id: str, params: TextParams) -> Response:
    target = params.target
    if target.startswith("@"):
        text = await _resolve_ref(session, target).text_content() or ""
    else:
        text = await session.get_page().locator(target).text_content() or ""

    return ok_response(cmd_id, ResponseData(text=text))


async def _cmd_eval(session: Session, cmd_id: str, params: EvalParams) -> Response:
    result = cast("JsonValue", await session.get_page().evaluate(params.expression))
    return ok_response(cmd_id, ResponseData(result=result))


async def _cmd_screenshot(
    session: Session, cmd_id: str, params: ScreenshotParams
) -> Response:
    page = session.get_page()
    if params.path:
        _ = await page.screenshot(path=params.path, full_page=params.full_page)
        return ok_response(cmd_id, ResponseData(path=params.path))

    buf = await page.screenshot(full_page=params.full_page)
    b64 = base64.b64encode(buf).decode("ascii")
    return ok_response(cmd_id, ResponseData(base64=b64))


async def _cmd_pdf(session: Session, cmd_id: str, params: PathParams) -> Response:
    page = session.get_page()
    buf = await page.screenshot(full_page=True)

    from PIL import Image

    img = Image.open(io.BytesIO(buf))
    if img.mode == "RGBA":
        img = img.convert("RGB")
    img.save(params.path, "PDF", resolution=72.0)

    return ok_response(cmd_id, ResponseData(path=params.path))


# ---------------------------------------------------------------------------
# Scroll & Wait
# ---------------------------------------------------------------------------


async def _cmd_scroll(session: Session, cmd_id: str, params: ScrollParams) -> Response:
    d = params.direction
    if d in (ScrollDirection.up, ScrollDirection.down):
        delta = -params.amount if d == ScrollDirection.up else params.amount
        await session.get_page().evaluate(f"window.scrollBy(0, {delta})")
    else:
        delta = -params.amount if d == ScrollDirection.left else params.amount
        await session.get_page().evaluate(f"window.scrollBy({delta}, 0)")
    return ok_response(cmd_id)


async def _cmd_wait(session: Session, cmd_id: str, params: WaitParams) -> Response:
    page = session.get_page()

    if params.ms is not None:
        await page.wait_for_timeout(params.ms)
    elif params.ref:
        _ = await _resolve_ref(session, params.ref).wait_for()
    elif params.selector:
        _ = await page.wait_for_selector(params.selector)
    elif params.url:
        await page.wait_for_url(params.url)

    return ok_response(cmd_id)


# ---------------------------------------------------------------------------
# Tab management
# ---------------------------------------------------------------------------


async def _cmd_tabs(session: Session, cmd_id: str) -> Response:
    return ok_response(cmd_id, ResponseData(tabs=await session.get_tabs()))


async def _cmd_switch(session: Session, cmd_id: str, params: SwitchParams) -> Response:
    _ = await session.switch_to_tab(params.index)
    return ok_response(cmd_id, ResponseData(tabs=await session.get_tabs()))


async def _cmd_close(session: Session, cmd_id: str) -> Response:
    has_survivor = await session.close_current_tab()
    if not has_survivor:
        return ok_response(cmd_id, ResponseData(closed=True))
    return ok_response(cmd_id, ResponseData(tabs=await session.get_tabs()))


# ---------------------------------------------------------------------------
# Cookies
# ---------------------------------------------------------------------------


async def _cmd_cookies(
    session: Session, cmd_id: str, params: CookiesParams
) -> Response:
    ctx = session.get_context()
    op = params.op

    if op == "list":
        cookies = cast("list[dict[str, JsonValue]]", await ctx.cookies())
        return ok_response(cmd_id, ResponseData(cookies=cookies))

    assert params.path is not None
    if op == "export":
        cookies = await ctx.cookies()
        with open(params.path, "w") as f:
            json.dump(cookies, f, indent=2)
        return ok_response(cmd_id, ResponseData(path=params.path, count=len(cookies)))

    with open(params.path) as f:
        loaded = cast("JsonValue", json.load(f))
    if not isinstance(loaded, list):
        return error_response(cmd_id, "Cookie import file must contain a JSON array")
    await ctx.add_cookies(cast("list[SetCookieParam]", loaded))
    return ok_response(cmd_id, ResponseData(count=len(loaded)))
