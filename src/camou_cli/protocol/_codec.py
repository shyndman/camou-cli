"""Symmetric JSON-line codec for CLI <-> Daemon wire communication."""

from __future__ import annotations

import json
from typing import cast

from pydantic import ValidationError

from ._commands import Command, command_adapter
from ._responses import ErrorResponse, Response, error_response, response_adapter

MAX_COMMAND_LINE_BYTES: int = 1024 * 1024
UNKNOWN_COMMAND_ID: str = "?"

_UNKNOWN_ACTION_ERRORS: frozenset[str] = frozenset(
    {"union_tag_invalid", "union_tag_not_found"}
)


def encode_command(command: Command) -> bytes:
    """Serialize a typed ``Command`` to a newline-delimited JSON frame."""
    return command_adapter.dump_json(command, exclude_none=True) + b"\n"


def encode_response(response: Response) -> bytes:
    """Serialize a typed ``Response`` to a newline-delimited JSON frame."""
    return response_adapter.dump_json(response, exclude_none=True) + b"\n"


def decode_response(data: bytes | str) -> Response:
    """Deserialize a JSON-line response payload into a typed ``Response``."""
    return response_adapter.validate_json(data)


def decode_command_line(line: str) -> Command | ErrorResponse:
    """Decode one JSON-line request into a typed ``Command`` or ``ErrorResponse``."""
    stripped = line.strip()
    try:
        return command_adapter.validate_json(stripped)
    except ValidationError as exc:
        return _validation_error_to_response(stripped, exc)


def _validation_error_to_response(raw_line: str, exc: ValidationError) -> ErrorResponse:
    err = exc.errors()[0]
    if err["type"] == "json_invalid":
        return error_response(UNKNOWN_COMMAND_ID, f"Invalid JSON: {err['msg']}")

    parsed = cast(object, json.loads(raw_line))
    if isinstance(parsed, dict):
        raw_dict = cast(dict[str, object], parsed)
        cmd_id = str(raw_dict.get("id", UNKNOWN_COMMAND_ID))
        action = raw_dict.get("action")
    else:
        cmd_id, action = UNKNOWN_COMMAND_ID, None

    if err["type"] in _UNKNOWN_ACTION_ERRORS:
        return error_response(cmd_id, f"Unknown action: {action}")

    loc = ".".join(str(part) for part in err["loc"]) or "command"
    return error_response(cmd_id, f"Invalid command ({loc}): {err['msg']}")
