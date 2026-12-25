"""Wire command models and parameter validation."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from ..browser import BrowserLaunchConfig, Engine
from ..types import DEFAULT_IDLE_TIMEOUT, DEFAULT_SESSION


class _Params(BaseModel):
    """Base for command params: reject unknown keys to catch drift."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class _NoParams(_Params):
    """Commands that take no parameters."""


class _Command(BaseModel):
    """Base wire command envelope."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    id: str


class SessionCommandBase(_Command):
    """Base wire envelope for Session-scoped commands."""

    session: str = DEFAULT_SESSION
    share: str | None = None


# --- Navigation ------------------------------------------------------------


class OpenParams(_Params):
    url: str = Field(min_length=1)
    engine: Engine | None = None
    headless: bool | None = None
    timeout: float = Field(default=DEFAULT_IDLE_TIMEOUT, ge=0)
    persistent: str | None = None
    proxy: str | None = None
    geoip: bool | None = None
    locale: str | None = None
    clone_from: str | None = None

    def launch_config(self) -> BrowserLaunchConfig:
        """Convert wire launch fields into a ``BrowserLaunchConfig``."""
        return BrowserLaunchConfig.from_optional(
            engine=self.engine,
            headless=self.headless,
            persistent=self.persistent,
            proxy=self.proxy,
            geoip=self.geoip,
            locale=self.locale,
            clone_from=self.clone_from,
        )


class OpenCommand(SessionCommandBase):
    action: Literal["open"] = "open"
    params: OpenParams


class BackCommand(SessionCommandBase):
    action: Literal["back"] = "back"
    params: _NoParams = _NoParams()


class ForwardCommand(SessionCommandBase):
    action: Literal["forward"] = "forward"
    params: _NoParams = _NoParams()


class ReloadCommand(SessionCommandBase):
    action: Literal["reload"] = "reload"
    params: _NoParams = _NoParams()


class UrlCommand(SessionCommandBase):
    action: Literal["url"] = "url"
    params: _NoParams = _NoParams()


class TitleCommand(SessionCommandBase):
    action: Literal["title"] = "title"
    params: _NoParams = _NoParams()


class QuitCommand(SessionCommandBase):
    """Close the targeted Session (and its Browser if no Sessions remain)."""

    action: Literal["quit"] = "quit"
    params: _NoParams = _NoParams()


# --- Snapshot --------------------------------------------------------------


class SnapshotParams(_Params):
    interactive: bool = False
    selector: str | None = None


class SnapshotCommand(SessionCommandBase):
    action: Literal["snapshot"] = "snapshot"
    params: SnapshotParams = SnapshotParams()


# --- Interaction -----------------------------------------------------------


class RefParams(_Params):
    ref: str = Field(min_length=1)


class ClickCommand(SessionCommandBase):
    action: Literal["click"] = "click"
    params: RefParams


class HoverCommand(SessionCommandBase):
    action: Literal["hover"] = "hover"
    params: RefParams


class TypeParams(_Params):
    """Parameters for the ``type`` command."""

    ref: str = Field(min_length=1)
    """Snapshot ``@ref`` of the target input element."""
    text: str
    """Text to type into the element."""
    clear: bool = False
    """Clear existing field contents before typing."""
    submit: bool = False
    """Press Enter on the element after typing."""
    humanize: bool = True
    """Simulate human keystroke timing instead of instant/raw input."""
    wpm: float = 60.0
    """Target typing speed in words per minute when ``humanize`` is true."""


class TypeCommand(SessionCommandBase):
    """Type text into an element, optionally clearing first or submitting."""

    action: Literal["type"] = "type"
    params: TypeParams


class SelectParams(_Params):
    """Parameters for the ``select`` command."""

    ref: str = Field(min_length=1)
    """Snapshot ``@ref`` of the dropdown, checkbox, switch, or radio element."""
    value: str | None = None
    """Dropdown label, ``'true'``/``'false'`` for checkboxes, or ``None``."""


class SelectCommand(SessionCommandBase):
    """Select a dropdown option, toggle/set a checkbox or switch, or check a radio."""

    action: Literal["select"] = "select"
    params: SelectParams


class PressParams(_Params):
    key: str = Field(min_length=1)


class PressCommand(SessionCommandBase):
    action: Literal["press"] = "press"
    params: PressParams


# --- Data extraction -------------------------------------------------------


class TextParams(_Params):
    target: str = Field(min_length=1)


class TextCommand(SessionCommandBase):
    action: Literal["text"] = "text"
    params: TextParams


class EvalParams(_Params):
    expression: str = Field(min_length=1)


class EvalCommand(SessionCommandBase):
    action: Literal["eval"] = "eval"
    params: EvalParams


class ScreenshotParams(_Params):
    path: str | None = None
    full_page: bool = False


class ScreenshotCommand(SessionCommandBase):
    action: Literal["screenshot"] = "screenshot"
    params: ScreenshotParams = ScreenshotParams()


class PathParams(_Params):
    path: str = Field(min_length=1)


class PdfCommand(SessionCommandBase):
    action: Literal["pdf"] = "pdf"
    params: PathParams


# --- Scroll & wait ---------------------------------------------------------


class ScrollDirection(StrEnum):
    up = "up"
    down = "down"
    left = "left"
    right = "right"


class ScrollParams(_Params):
    direction: ScrollDirection = ScrollDirection.down
    amount: int = 500


class ScrollCommand(SessionCommandBase):
    action: Literal["scroll"] = "scroll"
    params: ScrollParams


class WaitParams(_Params):
    # Exactly one of these is set by the CLI; the handler checks in order.
    ms: int | None = None
    ref: str | None = None
    selector: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def _require_wait_target(self) -> Self:
        if self.ms is None and not self.ref and not self.selector and not self.url:
            raise ValueError("wait requires ms, ref, selector, or url parameter")
        return self


class WaitCommand(SessionCommandBase):
    action: Literal["wait"] = "wait"
    params: WaitParams


# --- Tab management --------------------------------------------------------


class TabsCommand(SessionCommandBase):
    action: Literal["tabs"] = "tabs"
    params: _NoParams = _NoParams()


class SwitchParams(_Params):
    index: int


class SwitchCommand(SessionCommandBase):
    action: Literal["switch"] = "switch"
    params: SwitchParams


class CloseCommand(SessionCommandBase):
    """Close the active Tab in the targeted Session."""

    action: Literal["close"] = "close"
    params: _NoParams = _NoParams()


# --- Daemon-level queries --------------------------------------------------


class SessionsCommand(_Command):
    action: Literal["sessions"] = "sessions"
    params: _NoParams = _NoParams()


# --- Cookies ---------------------------------------------------------------


class CookiesParams(_Params):
    op: Literal["list", "export", "import"] = "list"
    path: str | None = None

    @model_validator(mode="after")
    def _require_path_for_file_ops(self) -> Self:
        if self.op in ("export", "import") and not self.path:
            raise ValueError(f"Missing 'path' parameter for {self.op}")
        return self


class CookiesCommand(SessionCommandBase):
    action: Literal["cookies"] = "cookies"
    params: CookiesParams = CookiesParams()


# --- Discriminated unions --------------------------------------------------

SessionActionCommand = Annotated[
    OpenCommand
    | BackCommand
    | ForwardCommand
    | ReloadCommand
    | UrlCommand
    | TitleCommand
    | SnapshotCommand
    | ClickCommand
    | TypeCommand
    | SelectCommand
    | HoverCommand
    | PressCommand
    | TextCommand
    | EvalCommand
    | ScreenshotCommand
    | PdfCommand
    | ScrollCommand
    | WaitCommand
    | TabsCommand
    | SwitchCommand
    | CloseCommand
    | CookiesCommand,
    Field(discriminator="action"),
]

SessionCommand = Annotated[
    SessionActionCommand | QuitCommand,
    Field(discriminator="action"),
]

Command = Annotated[
    SessionCommand | SessionsCommand,
    Field(discriminator="action"),
]

command_adapter: TypeAdapter[Command] = TypeAdapter(Command)
