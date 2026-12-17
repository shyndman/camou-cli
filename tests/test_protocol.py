"""Tests for the symmetric JSON-line wire protocol."""

import json

import pytest
from pydantic import ValidationError

from camoufox_cli.protocol import (
    CloseCommand,
    CookiesParams,
    ErrorResponse,
    FillCommand,
    OkResponse,
    OpenCommand,
    OpenParams,
    RefTextParams,
    ResponseData,
    SessionsCommand,
    WaitParams,
    decode_command_line,
    decode_response,
    encode_command,
    encode_response,
    error_response,
    ok_response,
)


class TestCommandCodec:
    def test_round_trip_open_command(self) -> None:
        cmd = OpenCommand(id="r1", params=OpenParams(url="https://example.com"))
        wire = encode_command(cmd)
        assert wire.endswith(b"\n")
        decoded = decode_command_line(wire.decode("utf-8"))
        assert decoded == cmd

    def test_decode_with_surrounding_whitespace(self) -> None:
        decoded = decode_command_line('  {"id": "r2", "action": "close"}  \n')
        assert isinstance(decoded, CloseCommand)
        assert decoded.id == "r2"

    def test_decode_unicode(self) -> None:
        wire = encode_command(
            FillCommand(id="r3", params=RefTextParams(ref="@e1", text="你好"))
        )
        assert "你好" in wire.decode("utf-8")
        decoded = decode_command_line(wire.decode("utf-8"))
        assert isinstance(decoded, FillCommand)
        assert decoded.params.text == "你好"

    def test_decode_sessions_command(self) -> None:
        decoded = decode_command_line('{"id": "r4", "action": "sessions"}')
        assert isinstance(decoded, SessionsCommand)
        assert decoded.id == "r4"

    def test_invalid_json_returns_error_response(self) -> None:
        resp = decode_command_line("not json")
        assert isinstance(resp, ErrorResponse)
        assert resp.id == "?"
        assert "Invalid JSON" in resp.error

    @pytest.mark.parametrize(
        ("payload", "expected_id"),
        [
            ({"id": "abc", "action": "nonexistent"}, "abc"),
            ({"id": "i1", "action": "install", "params": {}}, "i1"),
            ({"id": "m1", "params": {}}, "m1"),
            ({"action": "nonexistent"}, "?"),
        ],
    )
    def test_unknown_or_missing_action_preserves_id(
        self, payload: dict[str, object], expected_id: str
    ) -> None:
        resp = decode_command_line(json.dumps(payload))
        assert isinstance(resp, ErrorResponse)
        assert resp.id == expected_id
        assert "Unknown action" in resp.error

    @pytest.mark.parametrize(
        ("action", "params"),
        [
            ("open", {}),
            ("open", {"url": ""}),
            ("click", {}),
            ("click", {"ref": ""}),
            ("fill", {"ref": "", "text": "x"}),
            ("type", {"ref": "", "text": "x"}),
            ("select", {"ref": "", "value": "x"}),
            ("check", {"ref": ""}),
            ("hover", {"ref": ""}),
            ("press", {"key": ""}),
            ("text", {"target": ""}),
            ("eval", {"expression": ""}),
            ("pdf", {"path": ""}),
            ("wait", {}),
            ("switch", {}),
            ("close", {"all": True}),
        ],
    )
    def test_invalid_or_empty_params_rejected_at_wire_seam(
        self, action: str, params: dict[str, object]
    ) -> None:
        line = json.dumps({"id": "v1", "action": action, "params": params})
        resp = decode_command_line(line)
        assert isinstance(resp, ErrorResponse)
        assert resp.id == "v1"
        assert "Invalid command" in resp.error

    def test_wait_params_requires_target(self) -> None:
        with pytest.raises(ValidationError, match="wait requires"):
            _ = WaitParams()

        assert WaitParams(ms=0).ms == 0
        assert WaitParams(ref="@e1").ref == "@e1"

    def test_cookies_params_requires_path_for_export_and_import(self) -> None:
        assert CookiesParams(op="list").path is None
        with pytest.raises(ValidationError, match="export"):
            _ = CookiesParams(op="export")
        with pytest.raises(ValidationError, match="import"):
            _ = CookiesParams(op="import", path="")


class TestResponseCodec:
    def test_round_trip_ok_and_error(self) -> None:
        ok = ok_response("r1", ResponseData(url="https://example.com"))
        assert isinstance(ok, OkResponse)
        wire = encode_response(ok)
        assert wire.endswith(b"\n")
        assert decode_response(wire) == ok

        err = error_response("r2", "boom")
        assert decode_response(encode_response(err)) == err

    def test_unicode_preserved_without_ascii_escaping(self) -> None:
        result = encode_response(ok_response("r1", ResponseData(title="腾讯网")))
        assert "腾讯网" in result.decode("utf-8")
        assert b"\\u" not in result

    def test_response_data_forbids_unknown_fields(self) -> None:
        with pytest.raises(ValidationError):
            _ = ResponseData.model_validate({"unknown_key": 123})
