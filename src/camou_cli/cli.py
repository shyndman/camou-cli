"""CLI client (Typer): resolves flags, emits shell bindings, and talks to the daemon."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
import re
import secrets
import shlex
import sys
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, NoReturn, cast

import typer
from pydantic import ValidationError

from . import operations as ops
from .browser import DEFAULT_ENGINE, Engine
from .protocol import (
    BackCommand,
    ClickCommand,
    CloseCommand,
    CookiesCommand,
    CookiesParams,
    ErrorResponse,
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
    QuitCommand,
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
    SessionCommand,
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
)
from .snapshot_format import print_colored_snapshot, should_use_color
from .types import (
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_RUNTIME_DIR,
    ColorMode,
    Flags,
    Tab,
)

PACKAGE_NAME = "camou-cli"
CLI_CONNECT_MAX_ATTEMPTS: int = 5
CLI_CONNECT_RETRY_DELAY_S: float = 0.2

logger = logging.getLogger(__name__)

app = typer.Typer(no_args_is_help=True)

_PANEL_NAVIGATION = "Navigation"
_PANEL_INSPECTION = "Inspection"
_PANEL_INTERACTION = "Interaction"
_PANEL_TABS = "Tabs"
_PANEL_SESSIONS = "Sessions & Browser"

_DEFAULT_BIND_NAME: str = "mycamou"
_BIND_SESSION_BYTES: int = 4
_BIND_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_FISH_SAFE_RE = re.compile(r"[A-Za-z0-9_./:@%+=,-]+")
_BIND_ALLOWED_PARAMS: frozenset[str] = frozenset({"engine", "share", "runtime_dir"})
# Typer vendors Click privately (typer._click.core), so click.core.ParameterSource
# is a distinct Enum class; match by member name instead of importing private APIs.
_PARAM_SOURCE_COMMANDLINE: str = "COMMANDLINE"


class Shell(StrEnum):
    """Target shell syntax for ``camou bind``."""

    POSIX = "posix"
    FISH = "fish"


@dataclass(frozen=True)
class _BindOptions:
    """Global options forwarded into ``camou bind``."""

    engine: Engine | None
    share: str | None
    runtime_dir: str | None


def _version_callback(value: bool) -> None:
    """Print the installed package version and exit when --version is passed."""
    if not value:
        return

    version = importlib.metadata.version(PACKAGE_NAME)
    logger.debug("Resolved CLI version v%s for %s", version, PACKAGE_NAME)

    typer.echo(f"v{version}")
    raise typer.Exit()


def _format_flag_error(exc: ValidationError | ValueError) -> str:
    """Extract a clean single-line CLI error message from flag validation."""
    if isinstance(exc, ValidationError):
        raw_msg = exc.errors()[0]["msg"]
        return raw_msg.removeprefix("Value error, ")
    return str(exc)


@app.callback()
def global_options(
    ctx: typer.Context,
    engine: Annotated[
        Engine | None,
        typer.Option(
            "--engine",
            help="Browser engine: camoucat (Firefox) or camouwolf (Chromium).",
        ),
    ] = None,
    session: Annotated[
        str | None,
        typer.Option(
            "--session", help="Session name; isolates Tabs, refs, and history."
        ),
    ] = None,
    share: Annotated[
        str | None,
        typer.Option(
            "--share",
            help=(
                "Shared Browser name to attach this Tenant Session to "
                "(requires --session)."
            ),
        ),
    ] = None,
    runtime_dir: Annotated[
        str,
        typer.Option(
            "--runtime-dir",
            help="Directory for daemon socket, pid, lock, and log files.",
        ),
    ] = DEFAULT_RUNTIME_DIR,
    headed: Annotated[
        bool,
        typer.Option("--headed", help="Run the browser with a visible window."),
    ] = False,
    timeout: Annotated[
        int,
        typer.Option(
            "--timeout",
            min=1,
            help="Session idle timeout in seconds before closing its Browser.",
        ),
    ] = DEFAULT_IDLE_TIMEOUT,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print raw JSON instead of formatted output."),
    ] = False,
    color: Annotated[
        ColorMode,
        typer.Option(
            "--color",
            help=(
                "Color output for Snapshots and Snapshot Diffs: auto, always, or never."
            ),
        ),
    ] = ColorMode.AUTO,
    persistent: Annotated[
        bool,
        typer.Option(
            "--persistent",
            help="Reuse a fixed identity and profile under ~/.camou-cli/profiles.",
        ),
    ] = False,
    user_data_dir: Annotated[
        str | None,
        typer.Option(
            "--user-data-dir", help="Explicit profile dir; overrides --persistent."
        ),
    ] = None,
    proxy: Annotated[
        str | None,
        typer.Option("--proxy", help="Proxy URL passed to the browser."),
    ] = None,
    geoip: Annotated[
        bool,
        typer.Option(
            " /--no-geoip",
            help="Spoof geolocation from the proxy's GeoIP; --no-geoip disables it.",
        ),
    ] = True,
    locale: Annotated[
        str | None,
        typer.Option("--locale", help="Browser locale, e.g. en-US."),
    ] = None,
    clone_from: Annotated[
        str | None,
        typer.Option(
            "--clone-from",
            help=(
                "Seed an ephemeral session from a persistent profile; "
                "discarded on close."
            ),
        ),
    ] = None,
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Anti-detect browser CLI & Skills for AI agents, powered by CamouBrowser.

    Delegates cross-flag validation and profile path resolution to ``Flags``
    so option ordering on the command line never changes validation behavior.
    """
    try:
        if ctx.invoked_subcommand == "bind":
            rejected = [
                (p.opts or p.secondary_opts)[0]
                for p in ctx.command.params
                if p.name is not None
                and p.name not in _BIND_ALLOWED_PARAMS
                and (src := ctx.get_parameter_source(p.name)) is not None
                and src.name == _PARAM_SOURCE_COMMANDLINE
            ]
            if rejected:
                raise ValueError(f"{', '.join(rejected)} cannot be used with 'bind'")

            ctx.obj = _BindOptions(
                engine=engine,
                share=share,
                runtime_dir=runtime_dir if runtime_dir != DEFAULT_RUNTIME_DIR else None,
            )
            return

        resolved_engine = engine or DEFAULT_ENGINE
        engine_explicit = engine is not None

        ctx.obj = Flags.from_cli_options(
            engine=resolved_engine,
            engine_explicit=engine_explicit,
            session=session,
            share=share,
            runtime_dir=runtime_dir,
            headed=headed,
            timeout=timeout,
            json_output=json_output,
            color=color,
            persistent=persistent,
            user_data_dir=user_data_dir,
            proxy=proxy,
            geoip=geoip,
            locale=locale,
            clone_from=clone_from,
            resolve_profile_path=lambda name: ops.get_profile_path(
                name, resolved_engine
            ),
        )
    except (ValidationError, ValueError) as e:
        print(f"Error: {_format_flag_error(e)}", file=sys.stderr)
        raise typer.Exit(1) from e


def _abort_on_response_error(e: ops.ResponseError) -> NoReturn:
    """Fail immediately when the daemon reply fails after command delivery."""
    # Command was already delivered; the daemon may have executed it.
    # Retrying would re-run a possibly non-idempotent action.
    print(
        f"Error: command sent but reply failed ({e}); "
        + "not retrying to avoid re-running the action.",
        file=sys.stderr,
    )
    raise typer.Exit(1) from e


def _run(ctx: typer.Context, command: SessionCommand) -> None:
    """Attach routing metadata from ``Flags``, ensure the daemon, and send a command."""
    f = cast(Flags, ctx.obj)
    cmd = command.model_copy(update={"session": f.session, "share": f.share})
    ops.ensure_daemon(f.runtime_dir)
    sock = ops.get_socket_path(f.runtime_dir)
    last_err = ""
    for attempt in range(CLI_CONNECT_MAX_ATTEMPTS):
        try:
            response = ops.send_command(sock, cmd)
            print_response(response, f.json_output, color=f.color)
            return
        except ops.ResponseError as e:
            _abort_on_response_error(e)
        except Exception as e:
            last_err = str(e)
            if attempt < CLI_CONNECT_MAX_ATTEMPTS - 1:
                time.sleep(CLI_CONNECT_RETRY_DELAY_S * (attempt + 1))
                ops.ensure_daemon(f.runtime_dir)
    print(
        f"Error: Failed to connect to daemon after {CLI_CONNECT_MAX_ATTEMPTS} "
        + f"attempts: {last_err}",
        file=sys.stderr,
    )
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


@app.command(name="open", rich_help_panel=_PANEL_NAVIGATION)
def open_(
    ctx: typer.Context,
    url: Annotated[str, typer.Argument(help="URL to navigate to.")],
) -> None:
    """Open a URL, launching the browser if needed."""
    f = cast(Flags, ctx.obj)
    _run(
        ctx,
        OpenCommand(
            id="r1",
            params=OpenParams(
                url=url,
                engine=f.engine if f.engine_explicit else None,
                headless=False if f.headed else None,
                timeout=f.timeout,
                persistent=f.persistent,
                proxy=f.proxy,
                geoip=False if not f.geoip else None,
                locale=f.locale,
                clone_from=f.clone_from,
            ),
        ),
    )


@app.command(rich_help_panel=_PANEL_NAVIGATION)
def back(ctx: typer.Context) -> None:
    """Go back in history."""
    _run(ctx, BackCommand(id="r1"))


@app.command(rich_help_panel=_PANEL_NAVIGATION)
def forward(ctx: typer.Context) -> None:
    """Go forward in history."""
    _run(ctx, ForwardCommand(id="r1"))


@app.command(rich_help_panel=_PANEL_NAVIGATION)
def reload(ctx: typer.Context) -> None:
    """Reload the current page."""
    _run(ctx, ReloadCommand(id="r1"))


@app.command(rich_help_panel=_PANEL_INSPECTION)
def url(ctx: typer.Context) -> None:
    """Print the current page URL."""
    _run(ctx, UrlCommand(id="r1"))


@app.command(rich_help_panel=_PANEL_INSPECTION)
def title(ctx: typer.Context) -> None:
    """Print the current page title."""
    _run(ctx, TitleCommand(id="r1"))


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_INSPECTION)
def snapshot(
    ctx: typer.Context,
    interactive: Annotated[
        bool,
        typer.Option("-i", "--interactive", help="List interactive elements only."),
    ] = False,
    selector: Annotated[
        str | None,
        typer.Option(
            "-s", "--selector", help="Scope to a CSS selector (default: body)."
        ),
    ] = None,
) -> None:
    """Print the page aria tree with @ref ids for interaction commands."""
    _run(
        ctx,
        SnapshotCommand(
            id="r1",
            params=SnapshotParams(interactive=interactive, selector=selector),
        ),
    )


# ---------------------------------------------------------------------------
# Interaction
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_INTERACTION)
def click(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(help="Element @ref from snapshot.")],
) -> None:
    """Click the element at a snapshot @ref."""
    _run(ctx, ClickCommand(id="r1", params=RefParams(ref=ref)))


@app.command(rich_help_panel=_PANEL_INTERACTION)
def hover(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(help="Element @ref from snapshot.")],
) -> None:
    """Hover over the element at a snapshot @ref."""
    _run(ctx, HoverCommand(id="r1", params=RefParams(ref=ref)))


@app.command(name="type", rich_help_panel=_PANEL_INTERACTION)
def type_(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(help="Element @ref from snapshot.")],
    text: Annotated[str, typer.Argument(help="Text to type.")],
    clear: Annotated[
        bool,
        typer.Option("--clear", help="Clear the field before typing."),
    ] = False,
    submit: Annotated[
        bool,
        typer.Option("--submit", help="Press Enter after typing."),
    ] = False,
    humanize: Annotated[
        bool,
        typer.Option(
            " /--no-humanize",
            help=(
                "Human-typing is on by default. --no-humanize skips keystroke "
                "timing: faster, but trivially detectable as a bot."
            ),
        ),
    ] = True,
    wpm: Annotated[
        float, typer.Option("--wpm", help="Human typing speed in words per minute.")
    ] = 60.0,
) -> None:
    """Type text into a snapshot @ref (appends by default; use --clear to replace)."""
    _run(
        ctx,
        TypeCommand(
            id="r1",
            params=TypeParams(
                ref=ref,
                text=text,
                clear=clear,
                submit=submit,
                humanize=humanize,
                wpm=wpm,
            ),
        ),
    )


@app.command(rich_help_panel=_PANEL_INTERACTION)
def select(
    ctx: typer.Context,
    ref: Annotated[str, typer.Argument(help="Element @ref from snapshot.")],
    value: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Option label for dropdowns, or true/false for checkboxes; "
                "omit to toggle a checkbox or select a radio."
            )
        ),
    ] = None,
) -> None:
    """Select a dropdown option, toggle/set a checkbox or switch, or check a radio."""
    _run(ctx, SelectCommand(id="r1", params=SelectParams(ref=ref, value=value)))


@app.command(rich_help_panel=_PANEL_INTERACTION)
def press(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Key or combo, e.g. Enter or Control+a.")],
) -> None:
    """Press a keyboard key or combination."""
    _run(ctx, PressCommand(id="r1", params=PressParams(key=key)))


# ---------------------------------------------------------------------------
# Data extraction
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_INSPECTION)
def text(
    ctx: typer.Context,
    target: Annotated[str, typer.Argument(help="Snapshot @ref or CSS selector.")],
) -> None:
    """Print the text content of an element."""
    _run(ctx, TextCommand(id="r1", params=TextParams(target=target)))


@app.command(name="eval", rich_help_panel=_PANEL_INSPECTION)
def eval_(
    ctx: typer.Context,
    expression: Annotated[
        str, typer.Argument(help="JavaScript expression to evaluate.")
    ],
) -> None:
    """Evaluate a JavaScript expression in the page and print its result."""
    _run(ctx, EvalCommand(id="r1", params=EvalParams(expression=expression)))


@app.command(rich_help_panel=_PANEL_INSPECTION)
def screenshot(
    ctx: typer.Context,
    path: Annotated[
        str | None,
        typer.Argument(help="Output file; omit to return base64 JSON."),
    ] = None,
    full: Annotated[
        bool, typer.Option("--full", help="Capture the full scrollable page.")
    ] = False,
) -> None:
    """Capture a screenshot to a file or as base64 JSON."""
    _run(
        ctx,
        ScreenshotCommand(id="r1", params=ScreenshotParams(path=path, full_page=full)),
    )


@app.command(rich_help_panel=_PANEL_INSPECTION)
def pdf(
    ctx: typer.Context,
    path: Annotated[str, typer.Argument(help="Output PDF file path.")],
) -> None:
    """Save the current page as a PDF."""
    _run(ctx, PdfCommand(id="r1", params=PathParams(path=path)))


# ---------------------------------------------------------------------------
# Scroll & Wait
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_INTERACTION)
def scroll(
    ctx: typer.Context,
    direction: Annotated[
        ScrollDirection, typer.Argument(help="Direction: up, down, left, or right.")
    ],
    amount: Annotated[
        int, typer.Argument(min=1, help="Distance in pixels (default 500).")
    ] = 500,
) -> None:
    """Scroll the page in a direction."""
    _run(
        ctx,
        ScrollCommand(id="r1", params=ScrollParams(direction=direction, amount=amount)),
    )


@app.command(rich_help_panel=_PANEL_INTERACTION)
def wait(
    ctx: typer.Context,
    target: Annotated[
        str | None,
        typer.Argument(help="Snapshot @ref, milliseconds, or CSS selector."),
    ] = None,
    url: Annotated[
        str | None,
        typer.Option("--url", help="Wait for a URL glob pattern, e.g. */dashboard."),
    ] = None,
) -> None:
    """Wait for a snapshot @ref, a delay, a selector, or a URL pattern."""
    if url is not None:
        params = WaitParams(url=url)
    elif target is None:
        raise typer.BadParameter(
            "provide @ref, milliseconds, a selector, or --url <pattern>"
        )
    elif target.startswith("@"):
        params = WaitParams(ref=target)
    elif target[0].isdigit():
        try:
            ms = int(target)
        except ValueError:
            raise typer.BadParameter(
                f"wait duration must be an integer, got '{target}'"
            ) from None
        if ms < 1:
            raise typer.BadParameter("wait duration must be >= 1")
        params = WaitParams(ms=ms)
    else:
        params = WaitParams(selector=target)
    _run(ctx, WaitCommand(id="r1", params=params))


# ---------------------------------------------------------------------------
# Tab management
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_TABS)
def tabs(ctx: typer.Context) -> None:
    """List open tabs."""
    _run(ctx, TabsCommand(id="r1"))


@app.command(rich_help_panel=_PANEL_TABS)
def switch(
    ctx: typer.Context,
    index: Annotated[int, typer.Argument(help="Zero-based tab index from `tabs`.")],
) -> None:
    """Switch to the tab at a zero-based index."""
    _run(ctx, SwitchCommand(id="r1", params=SwitchParams(index=index)))


@app.command(rich_help_panel=_PANEL_TABS)
def close(ctx: typer.Context) -> None:
    """Close the current tab."""
    _run(ctx, CloseCommand(id="r1"))


# ---------------------------------------------------------------------------
# Client-side commands (never reach the daemon via _run)
# ---------------------------------------------------------------------------


@app.command(rich_help_panel=_PANEL_SESSIONS)
def bind(
    ctx: typer.Context,
    name: Annotated[
        str,
        typer.Argument(
            help=f"Shell alias name to define (default: {_DEFAULT_BIND_NAME})."
        ),
    ] = _DEFAULT_BIND_NAME,
    shell: Annotated[
        Shell | None,
        typer.Option(
            "--shell",
            help="Target shell syntax: posix or fish (auto-detected from $SHELL).",
        ),
    ] = None,
) -> None:
    """Print a shell alias bound to a fresh Session ID for eval/source."""
    if not _BIND_NAME_RE.fullmatch(name):
        logger.debug("Rejected invalid bind alias name: %r", name)
        print(
            f"Error: invalid alias name '{name}'; "
            + f"must match {_BIND_NAME_RE.pattern}",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    opts = cast(_BindOptions, ctx.obj)
    session_id = secrets.token_hex(_BIND_SESSION_BYTES)
    parts: list[str] = ["camou"]
    if opts.engine is not None:
        parts.extend(["--engine", str(opts.engine)])
    if opts.runtime_dir is not None:
        parts.extend(["--runtime-dir", opts.runtime_dir])
    parts.extend(["--session", session_id])
    if opts.share is not None:
        parts.extend(["--share", opts.share])

    target_shell = shell or (
        Shell.FISH
        if os.path.basename(os.environ.get("SHELL", "")) == "fish"
        else Shell.POSIX
    )
    logger.debug(
        "Bound alias '%s' (%s) to session '%s' (share=%s)",
        name,
        target_shell,
        session_id,
        opts.share,
    )
    quote = _fish_quote if target_shell is Shell.FISH else shlex.quote
    cmd = " ".join(quote(p) for p in parts)
    print(f"alias {name}={quote(cmd)}")


def _fish_quote(value: str) -> str:
    """Quote a single argument for fish shell."""
    if value and _FISH_SAFE_RE.fullmatch(value):
        return value
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


@app.command(rich_help_panel=_PANEL_SESSIONS)
def install(
    ctx: typer.Context,
    engine: Annotated[
        Engine | None,
        typer.Option(
            "--engine",
            help="Engine to install: camoucat (Firefox) or camouwolf (Chromium).",
        ),
    ] = None,
    with_deps: Annotated[
        bool,
        typer.Option("--with-deps", help="Also install system libraries (Linux only)."),
    ] = False,
    all_engines: Annotated[
        bool,
        typer.Option(
            "--all",
            help="Install all supported engines (camoucat and camouwolf).",
        ),
    ] = False,
) -> None:
    """Download the browser binary for the selected Engine."""
    f = cast(Flags, ctx.obj)
    if engine is not None and f.engine_explicit and engine != f.engine:
        print(
            f"Error: --engine {engine} conflicts with '{f.engine}'",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    target_engine = engine if engine is not None else f.engine
    engines = tuple(Engine) if all_engines else (target_engine,)
    ops.install_browser(with_deps, engines=engines)


@app.command(rich_help_panel=_PANEL_SESSIONS)
def sessions(
    ctx: typer.Context,
    persistent: Annotated[
        bool,
        typer.Option("--persistent", help="List on-disk persistent profiles instead."),
    ] = False,
) -> None:
    """List active sessions, or persistent profiles with --persistent."""
    f = cast(Flags, ctx.obj)
    if persistent:
        _print_persistent_profiles(f.json_output, f.engine)
        return

    try:
        active = ops.list_sessions(f.runtime_dir)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        raise typer.Exit(1) from e

    if f.json_output:
        print(json.dumps([s.model_dump() for s in active], indent=2))
    elif not active:
        print("No active sessions.")
    else:
        for s in active:
            print(f"{s.name} (browser: {s.browser})" if s.shared else s.name)


def _print_persistent_profiles(
    json_mode: bool, engine: Engine = DEFAULT_ENGINE
) -> None:
    try:
        names = ops.list_persistent_sessions(engine)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        raise typer.Exit(1) from e

    if json_mode:
        print(json.dumps(names, indent=2))
    elif not names:
        print("No persistent profiles.")
    else:
        print(f"From {os.path.join(ops.PROFILES_DIR, str(engine))}/:\n")
        for s in names:
            print(f"  {s}")


@app.command(name="quit", rich_help_panel=_PANEL_SESSIONS)
def quit_(ctx: typer.Context) -> None:
    """Close the current Session (and its Browser if no Sessions remain)."""
    f = cast(Flags, ctx.obj)
    sock = ops.get_socket_path(f.runtime_dir)
    cmd = QuitCommand(id="r1", session=f.session, share=f.share)
    try:
        response = ops.send_command(sock, cmd)
        print_response(response, f.json_output)
    except ops.ResponseError as e:
        _abort_on_response_error(e)
    except OSError:
        print_response(
            OkResponse(id="r1", data=ResponseData(closed=True)), f.json_output
        )


# ---------------------------------------------------------------------------
# Cookies sub-app
# ---------------------------------------------------------------------------

cookies_app = typer.Typer(help="Manage browser cookies.")
app.add_typer(cookies_app, name="cookies", rich_help_panel=_PANEL_SESSIONS)


@cookies_app.command(name="list")
def cookies_list(ctx: typer.Context) -> None:
    """Dump cookies as JSON."""
    _run(ctx, CookiesCommand(id="r1", params=CookiesParams(op="list")))


@cookies_app.command()
def export(
    ctx: typer.Context,
    path: Annotated[str, typer.Argument(help="Destination JSON file (overwritten).")],
) -> None:
    """Export cookies to a JSON file."""
    _run(ctx, CookiesCommand(id="r1", params=CookiesParams(op="export", path=path)))


@cookies_app.command(name="import")
def import_(
    ctx: typer.Context,
    path: Annotated[str, typer.Argument(help="Source JSON file with a cookie array.")],
) -> None:
    """Import cookies from a JSON file into the browser context."""
    _run(ctx, CookiesCommand(id="r1", params=CookiesParams(op="import", path=path)))


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------


def print_response(
    response: Response,
    json_mode: bool,
    *,
    color: ColorMode = ColorMode.AUTO,
) -> None:
    if json_mode:
        print(response.model_dump_json(indent=2, exclude_none=True))
        return

    if isinstance(response, ErrorResponse):
        print(f"Error: {response.error}", file=sys.stderr)
        sys.exit(1)

    if response.data is None:
        return

    resp_data = response.data
    tabs = resp_data.tabs

    data = resp_data.model_dump(exclude_none=True)
    if not data:
        return

    has_snapshot = (
        resp_data.snapshot is not None
        or resp_data.snapshot_diff is not None
        or bool(resp_data.snapshot_unchanged)
    )

    if resp_data.url is not None:
        if resp_data.title is not None:
            print(resp_data.title)
        print(resp_data.url)

    if has_snapshot:
        _print_snapshot(resp_data, color=color)
    elif resp_data.text is not None:
        print(resp_data.text)
    elif resp_data.result is not None:
        v = resp_data.result
        print(json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v)
    elif resp_data.closed:
        pass  # silent
    elif resp_data.title is not None:
        print(resp_data.title)
    elif resp_data.url is None and tabs is None:
        print(json.dumps(data, indent=2, ensure_ascii=False))

    if tabs is not None:
        print(_format_tabs(tabs))


def _print_snapshot(resp_data: ResponseData, *, color: ColorMode) -> None:
    if should_use_color(color, is_tty=sys.stdout.isatty()):
        print_colored_snapshot(
            snapshot=resp_data.snapshot,
            snapshot_diff=resp_data.snapshot_diff,
            snapshot_unchanged=resp_data.snapshot_unchanged,
            snapshot_path=resp_data.snapshot_path,
        )
        return

    text = (
        resp_data.snapshot
        if resp_data.snapshot is not None
        else resp_data.snapshot_diff
    )
    if text is not None:
        print(text)
        if resp_data.snapshot_path is not None:
            print(f"[snapshot: {resp_data.snapshot_path}]")
    elif resp_data.snapshot_unchanged:
        if resp_data.snapshot_path is not None:
            print(f"(no change) [snapshot: {resp_data.snapshot_path}]")
        else:
            print("(no change)")


def _format_tabs(tabs: list[Tab]) -> str:
    if not tabs:
        return "(no tabs)"
    title_width = max(len(t.get("title") or "") for t in tabs)
    lines: list[str] = []
    for t in tabs:
        marker = "*" if t.get("active") else " "
        title = (t.get("title") or "").ljust(title_width)
        lines.append(f"{marker} {t['index']}  {title}  {t['url']}")
    return "\n".join(lines)


def main() -> None:
    """CLI entry point for ``camou``."""
    app()
