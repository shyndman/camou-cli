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
    title: str | None = None
    snapshot: str | None = None
    snapshot_diff: str | None = None
    snapshot_unchanged: bool | None = None
    snapshot_path: str | None = None
    text: str | None = None
    result: JsonValue = None
    path: str | None = None
    base64: str | None = None
    closed: bool | None = None
    count: int | None = None
    tabs: list[Tab] | None = None
    sessions: list[SessionInfo] | None = None
    cookies: list[dict[str, JsonValue]] | None = None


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
