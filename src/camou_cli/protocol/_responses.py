"""Wire response models and constructors."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

from ..types import Tab


class SessionInfo(BaseModel):
    """Wire representation of one active Session returned by ``sessions``."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    name: str
    browser: str
    shared: bool


class ResponseData(BaseModel):
    """Typed ``data`` payload of an ok response.

    Every key is optional — each command fills only the subset it produces.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    url: str | None = None
    """Current active Tab URL after navigation or ``url`` query."""

    title: str | None = None
    """Current active Tab document title after navigation or ``title`` query."""

    snapshot: str | None = None
    """Full ARIA snapshot tree captured for the active Tab."""

    snapshot_diff: str | None = None
    """Unified diff against the previous ARIA snapshot for the active Tab."""

    snapshot_unchanged: bool | None = None
    """True when post-action observation saw no ARIA snapshot changes."""

    snapshot_path: str | None = None
    """Filesystem path where the full ARIA snapshot file was written."""

    text: str | None = None
    """Extracted text content returned by the ``text`` command."""

    result: JsonValue = None
    """JSON-serializable value returned by ``eval``."""

    path: str | None = None
    """Output file path written by ``screenshot``, ``pdf``, or ``cookies export``."""

    base64: str | None = None
    """Base64-encoded PNG screenshot returned when no output path is given."""

    closed: bool | None = None
    """True when ``close`` or closing the last Tab ended the Session."""

    count: int | None = None
    """Number of cookies exported or imported by ``cookies``."""

    tabs: list[Tab] | None = None
    """Owned Tab list returned by Tab commands or injected on Tab-set changes."""

    sessions: list[SessionInfo] | None = None
    """Active Sessions currently tracked by the daemon (``sessions`` command)."""

    cookies: list[dict[str, JsonValue]] | None = None
    """Raw Playwright cookie records returned by ``cookies list``."""


class OkResponse(BaseModel):
    id: str
    success: Literal[True] = True
    data: ResponseData | None = None


class ErrorResponse(BaseModel):
    id: str
    success: Literal[False] = False
    error: str


Response = Annotated[
    OkResponse | ErrorResponse,
    Field(discriminator="success"),
]

response_adapter: TypeAdapter[Response] = TypeAdapter(Response)


def ok_response(id: str, data: ResponseData | None = None) -> OkResponse:
    """Build a typed ``OkResponse``."""
    return OkResponse(id=id, data=data)


def error_response(id: str, error: str) -> ErrorResponse:
    """Build a typed ``ErrorResponse``."""
    return ErrorResponse(id=id, error=error)
