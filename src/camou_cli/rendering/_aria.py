"""ARIA Snapshot line parsing and 24-bit tree rendering.

Playwright's ``aria_snapshot(mode="ai")`` emits indented YAML-like trees of
roles, accessible names, bracketed state/ref annotations, inline text values,
``text:`` nodes, and ``/<prop>:`` metadata lines. This module parses each line
into typed syntactic components and renders full Snapshots with box-drawing
connectors, semantic role tiers, ``@ref`` pills, and sub-tokenized URLs so
humans inspecting a Tab in a terminal can scan structure and refs at a glance.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from rich.style import Style
from rich.text import Text

from ._palette import (
    POSITIVE_STATES,
    S_ATTR_BRACKET,
    S_ATTR_EQ,
    S_CHANGED_TAG,
    S_COLON,
    S_CURSOR_BRACKET,
    S_CURSOR_KEY,
    S_CURSOR_VAL,
    S_FOOTER_BRACKET,
    S_FOOTER_DIR,
    S_FOOTER_FILE,
    S_FOOTER_LABEL,
    S_GENERIC_ATTR_KEY,
    S_GENERIC_ATTR_VAL,
    S_INLINE_TEXT,
    S_LEVEL_BRACKET,
    S_LEVEL_KEY,
    S_LEVEL_NUM,
    S_NAME_BODY,
    S_NAME_ESCAPE,
    S_NO_CHANGE_GLYPH,
    S_NO_CHANGE_TEXT,
    S_PROP_NAME,
    S_PROP_SLASH,
    S_PROP_VALUE,
    S_QUOTE,
    S_REF_AT,
    S_REF_NUM,
    S_REF_PILL_BG,
    S_REF_PREFIX,
    S_REGEX_BODY,
    S_REGEX_SLASH,
    S_STATE_ACTIVE_BG,
    S_STATE_ACTIVE_BRACKET,
    S_STATE_ACTIVE_NAME,
    S_STATE_DISABLED_BRACKET,
    S_STATE_DISABLED_NAME,
    S_STATE_MIXED_BRACKET,
    S_STATE_MIXED_KEY,
    S_STATE_MIXED_VAL,
    S_STATE_POS_BRACKET,
    S_STATE_POS_NAME,
    S_TEXT_KEYWORD,
    S_TREE_BRANCH,
    S_TREE_RAIL,
    S_UNCHANGED_TEXT,
    S_URL_FRAGMENT,
    S_URL_HOST,
    S_URL_PATH,
    S_URL_PORT,
    S_URL_PORT_COLON,
    S_URL_QUERY_KEY,
    S_URL_QUERY_PUNCT,
    S_URL_QUERY_VAL,
    S_URL_SCHEME,
    push,
    push_text,
    role_style,
)

logger = logging.getLogger(__name__)

INDENT_LINE_RE = re.compile(r"^(?P<indent> *)-\s+(?P<body>.*)$")
_TEXT_NODE_RE = re.compile(r"^text:(?:\s+(?P<value>.*))?$")
_PROP_NODE_RE = re.compile(r"^/(?P<name>[A-Za-z0-9_-]+):(?:\s+(?P<value>.*))?$")
_UNCHANGED_REF_RE = re.compile(r"^ref=(?P<ref>e\d+)\s+\[unchanged\]$")
_ROLE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*")
_REF_ID_RE = re.compile(r"^(?P<prefix>[A-Za-z]+)(?P<digits>\d+)$")
_STRING_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|.)")


@dataclass(frozen=True)
class RenderedBody:
    """Styled ARIA line body and whether it represents a leaf metadata annotation."""

    text: Text
    is_meta: bool


@dataclass(frozen=True)
class _ParsedLine:
    depth: int
    body: str


@dataclass(frozen=True)
class _QuotedKey:
    key_part: str
    inline_text: str | None


@dataclass(frozen=True)
class _ParsedAttr:
    key: str
    value: str | None


@dataclass(frozen=True)
class _ParsedName:
    value: str
    is_regex: bool
    end_pos: int


@dataclass(frozen=True)
class _ParsedAttrs:
    attrs: tuple[_ParsedAttr, ...]
    end_pos: int


@dataclass(frozen=True)
class _ParsedElement:
    changed: bool
    role: str
    name: str | None
    name_is_regex: bool
    attrs: tuple[_ParsedAttr, ...]
    inline_text: str | None


# ---------------------------------------------------------------------------
# Public Snapshot & metadata renderers (caller-first)
# ---------------------------------------------------------------------------


def render_snapshot(snapshot: str) -> list[Text]:
    """Render a full ARIA Snapshot into 24-bit styled Rich ``Text`` lines."""
    raw_lines = snapshot.splitlines()
    parsed: list[_ParsedLine | None] = [
        _ParsedLine(depth=len(m.group("indent")) // 2, body=m.group("body"))
        if (m := INDENT_LINE_RE.match(line))
        else None
        for line in raw_lines
    ]

    active_rails: list[bool] = []
    result: list[Text] = []

    for idx, item in enumerate(parsed):
        if item is None:
            result.append(Text(raw_lines[idx], style=S_INLINE_TEXT))
            continue

        has_next = _has_following_sibling(parsed, idx, item.depth)
        while len(active_rails) < item.depth:
            active_rails.append(False)
        active_rails = active_rails[: item.depth]

        line_text = Text()
        for rail in active_rails:
            push(line_text, "│  " if rail else "   ", S_TREE_RAIL if rail else None)
        push(line_text, "├─ " if has_next else "└─ ", S_TREE_BRANCH)

        rendered = render_aria_body(item.body, allow_pill_bg=True)
        push_text(line_text, rendered.text)
        result.append(line_text)
        active_rails.append(has_next)

    logger.debug("Rendered Snapshot (%d lines)", len(result))
    return result


def render_aria_body(body: str, *, allow_pill_bg: bool) -> RenderedBody:
    """Render an ARIA line body (after ``- ``) into styled ``Text``."""
    out = Text()

    if (m_text := _TEXT_NODE_RE.match(body)) is not None:
        push(out, "text", S_TEXT_KEYWORD)
        push(out, ":", S_COLON)
        if (val := m_text.group("value")) is not None:
            push(out, " ")
            push(out, val, S_INLINE_TEXT)
        return RenderedBody(text=out, is_meta=True)

    if (m_prop := _PROP_NODE_RE.match(body)) is not None:
        _append_prop_node(out, m_prop.group("name"), m_prop.group("value"))
        return RenderedBody(text=out, is_meta=True)

    if (m_unchanged := _UNCHANGED_REF_RE.match(body)) is not None:
        _append_ref_badge(out, m_unchanged.group("ref"), allow_pill_bg=allow_pill_bg)
        push(out, " ")
        _append_attr(
            out,
            _ParsedAttr(key="unchanged", value=None),
            allow_pill_bg=allow_pill_bg,
        )
        return RenderedBody(text=out, is_meta=True)

    elem = _parse_element_body(body)
    if elem is None:
        push(out, body, S_INLINE_TEXT)
        return RenderedBody(text=out, is_meta=False)

    _append_element(out, elem, allow_pill_bg=allow_pill_bg)
    return RenderedBody(text=out, is_meta=False)


def render_snapshot_footer(snapshot_path: str) -> Text:
    """Render the ``[snapshot: /path/to/file.yml]`` footer line."""
    directory, filename = os.path.split(snapshot_path)
    out = Text()
    push(out, "[", S_FOOTER_BRACKET)
    push(out, "snapshot", S_FOOTER_LABEL)
    push(out, ": ", S_FOOTER_BRACKET)
    if directory:
        push(out, f"{directory}{os.sep}", S_FOOTER_DIR)
    push(out, filename, S_FOOTER_FILE)
    push(out, "]", S_FOOTER_BRACKET)
    return out


def render_snapshot_unchanged(snapshot_path: str | None) -> Text:
    """Render the ``(no change)`` status line, with optional snapshot path."""
    out = Text()
    push(out, "○ ", S_NO_CHANGE_GLYPH)
    push(out, "no change", S_NO_CHANGE_TEXT)
    if snapshot_path is not None:
        push(out, "  ")
        push_text(out, render_snapshot_footer(snapshot_path))
    return out


# ---------------------------------------------------------------------------
# Element & sub-token emitters
# ---------------------------------------------------------------------------


def _append_element(out: Text, elem: _ParsedElement, *, allow_pill_bg: bool) -> None:
    if elem.changed:
        push(out, "<changed> ", S_CHANGED_TAG)
    push(out, elem.role, role_style(elem.role))

    if elem.name is not None:
        push(out, " ")
        if elem.name_is_regex:
            push(out, "/", S_REGEX_SLASH)
            push(out, elem.name, S_REGEX_BODY)
            push(out, "/", S_REGEX_SLASH)
        else:
            _append_quoted_name(out, elem.name)

    for attr in elem.attrs:
        push(out, " ")
        _append_attr(out, attr, allow_pill_bg=allow_pill_bg)

    if elem.inline_text is not None:
        push(out, ": ", S_COLON)
        push(out, elem.inline_text, S_INLINE_TEXT)


def _append_prop_node(out: Text, prop_name: str, value: str | None) -> None:
    push(out, "/", S_PROP_SLASH)
    push(out, prop_name, S_PROP_NAME)
    push(out, ":", S_COLON)
    if value is not None:
        push(out, " ")
        if prop_name == "url":
            _append_url(out, value)
        else:
            push(out, value, S_PROP_VALUE)


def _append_quoted_name(out: Text, raw_inner: str) -> None:
    push(out, '"', S_QUOTE)
    pos = 0
    for m in _STRING_ESCAPE_RE.finditer(raw_inner):
        if m.start() > pos:
            push(out, raw_inner[pos : m.start()], S_NAME_BODY)
        push(out, m.group(0), S_NAME_ESCAPE)
        pos = m.end()
    if pos < len(raw_inner):
        push(out, raw_inner[pos:], S_NAME_BODY)
    push(out, '"', S_QUOTE)


def _append_ref_badge(out: Text, ref_id: str, *, allow_pill_bg: bool) -> None:
    """Render ``[ref=eN]`` as a crisp ``@eN`` badge (with pill bg in tree mode)."""
    bg = S_REF_PILL_BG if allow_pill_bg else Style()
    if allow_pill_bg:
        push(out, " ", bg)
    push(out, "@", S_REF_AT + bg)
    m = _REF_ID_RE.match(ref_id)
    if m:
        push(out, m.group("prefix"), S_REF_PREFIX + bg)
        push(out, m.group("digits"), S_REF_NUM + bg)
    else:
        push(out, ref_id, S_REF_NUM + bg)
    if allow_pill_bg:
        push(out, " ", bg)


def _append_attr(out: Text, attr: _ParsedAttr, *, allow_pill_bg: bool) -> None:
    """Render one bracketed ARIA attribute with sub-token semantic styling."""
    if attr.key == "ref" and attr.value is not None:
        _append_ref_badge(out, attr.value, allow_pill_bg=allow_pill_bg)
        return

    bracket_s, key_s, eq_s, val_s = (
        S_ATTR_BRACKET,
        S_GENERIC_ATTR_KEY,
        S_ATTR_EQ,
        S_GENERIC_ATTR_VAL,
    )
    if attr.key == "disabled" and attr.value is None:
        bracket_s, key_s = S_STATE_DISABLED_BRACKET, S_STATE_DISABLED_NAME
    elif attr.key == "active" and attr.value is None:
        bg = S_STATE_ACTIVE_BG if allow_pill_bg else Style()
        bracket_s, key_s = S_STATE_ACTIVE_BRACKET + bg, S_STATE_ACTIVE_NAME + bg
    elif attr.key in POSITIVE_STATES and attr.value is None:
        bracket_s, key_s = S_STATE_POS_BRACKET, S_STATE_POS_NAME
    elif attr.key in POSITIVE_STATES and attr.value == "mixed":
        bracket_s, key_s, eq_s, val_s = (
            S_STATE_MIXED_BRACKET,
            S_STATE_MIXED_KEY,
            S_STATE_MIXED_BRACKET,
            S_STATE_MIXED_VAL,
        )
    elif attr.key == "level" and attr.value is not None:
        bracket_s, key_s, eq_s, val_s = (
            S_LEVEL_BRACKET,
            S_LEVEL_KEY,
            S_LEVEL_BRACKET,
            S_LEVEL_NUM,
        )
    elif attr.key == "cursor" and attr.value is not None:
        bracket_s, key_s, eq_s, val_s = (
            S_CURSOR_BRACKET,
            S_CURSOR_KEY,
            S_CURSOR_BRACKET,
            S_CURSOR_VAL,
        )
    elif attr.key == "unchanged" and attr.value is None:
        key_s = S_UNCHANGED_TEXT

    push(out, "[", bracket_s)
    push(out, attr.key, key_s)
    if attr.value is not None:
        push(out, "=", eq_s)
        push(out, attr.value, val_s)
    push(out, "]", bracket_s)


def _append_url(out: Text, raw_value: str) -> None:
    """Sub-tokenize a URL value via ``urlsplit`` into styled components."""
    quote_char: str | None = None
    inner = raw_value
    if (
        len(raw_value) >= 2
        and raw_value[0] == raw_value[-1]
        and raw_value[0] in ("'", '"')
    ):
        quote_char = raw_value[0]
        inner = raw_value[1:-1]

    parts = urlsplit(inner)
    if not parts.scheme and not parts.path.startswith("/"):
        push(out, raw_value, S_PROP_VALUE)
        return

    if quote_char is not None:
        push(out, quote_char, S_QUOTE)
    if parts.scheme:
        push(out, f"{parts.scheme}://", S_URL_SCHEME)
    if parts.netloc:
        _append_url_netloc(out, parts.netloc)
    if parts.path:
        push(out, parts.path, S_URL_PATH)
    if parts.query:
        _append_url_query(out, parts.query)
    if parts.fragment:
        push(out, "#", S_URL_QUERY_PUNCT)
        push(out, parts.fragment, S_URL_FRAGMENT)
    if quote_char is not None:
        push(out, quote_char, S_QUOTE)


def _append_url_netloc(out: Text, netloc: str) -> None:
    if ":" in netloc and not netloc.endswith("]"):
        host, port = netloc.rsplit(":", 1)
        if port.isdigit():
            push(out, host, S_URL_HOST)
            push(out, ":", S_URL_PORT_COLON)
            push(out, port, S_URL_PORT)
            return
    push(out, netloc, S_URL_HOST)


def _append_url_query(out: Text, query: str) -> None:
    push(out, "?", S_URL_QUERY_PUNCT)
    for idx, pair in enumerate(query.split("&")):
        if idx > 0:
            push(out, "&", S_URL_QUERY_PUNCT)
        if "=" in pair:
            k, v = pair.split("=", 1)
            push(out, k, S_URL_QUERY_KEY)
            push(out, "=", S_URL_QUERY_PUNCT)
            push(out, v, S_URL_QUERY_VAL)
        else:
            push(out, pair, S_URL_QUERY_KEY)


# ---------------------------------------------------------------------------
# ARIA element line parser
# ---------------------------------------------------------------------------


def _parse_element_body(body: str) -> _ParsedElement | None:
    """Parse an ARIA element line body (after ``- ``) into typed components."""
    changed = body.startswith("<changed> ")
    work = body[len("<changed> ") :] if changed else body

    quoted = _split_yaml_quoted_key(work)
    key_part = quoted.key_part if quoted is not None else work
    inline_text = quoted.inline_text if quoted is not None else None

    role_match = _ROLE_RE.match(key_part)
    if not role_match:
        return None
    role = role_match.group(0)
    pos = role_match.end()

    parsed_name = _parse_accessible_name(key_part, pos)
    if parsed_name is not None:
        pos = parsed_name.end_pos

    parsed_attrs = _parse_attrs(key_part, pos)
    tail = key_part[parsed_attrs.end_pos :]
    if quoted is None:
        if tail in ("", ":"):
            pass
        elif tail.startswith(": "):
            inline_text = tail[2:]
        else:
            return None
    elif tail != "":
        return None

    return _ParsedElement(
        changed=changed,
        role=role,
        name=parsed_name.value if parsed_name is not None else None,
        name_is_regex=parsed_name.is_regex if parsed_name is not None else False,
        attrs=parsed_attrs.attrs,
        inline_text=inline_text,
    )


def _split_yaml_quoted_key(body: str) -> _QuotedKey | None:
    """Unpack a YAML-quoted key (``'...'`` or ``"..."``) and optional inline value.

    Double-quoted YAML keys unescape ``\"`` and ``\\`` so the inner ARIA key
    parses identically to an unquoted key.
    """
    if not body or body[0] not in ("'", '"'):
        return None

    quote = body[0]
    i = 1
    chars: list[str] = []
    n = len(body)
    while i < n:
        ch = body[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and body[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                break
            chars.append(ch)
            i += 1
        else:
            if ch == "\\" and i + 1 < n:
                nxt = body[i + 1]
                chars.append(nxt if nxt in ('"', "\\") else f"\\{nxt}")
                i += 2
                continue
            if ch == '"':
                break
            chars.append(ch)
            i += 1
    else:
        return None

    rest = body[i + 1 :]
    if rest in ("", ":"):
        return _QuotedKey(key_part="".join(chars), inline_text=None)
    if rest.startswith(": "):
        return _QuotedKey(key_part="".join(chars), inline_text=rest[2:])
    return None


def _parse_accessible_name(key_part: str, pos: int) -> _ParsedName | None:
    n = len(key_part)
    if pos + 1 >= n or key_part[pos] != " " or key_part[pos + 1] not in ('"', "/"):
        return None
    delim = key_part[pos + 1]
    i = pos + 2
    while i < n:
        ch = key_part[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == delim:
            return _ParsedName(
                value=key_part[pos + 2 : i],
                is_regex=(delim == "/"),
                end_pos=i + 1,
            )
        i += 1
    return None


def _parse_attrs(key_part: str, pos: int) -> _ParsedAttrs:
    attrs: list[_ParsedAttr] = []
    n = len(key_part)
    while pos + 1 < n and key_part[pos] == " " and key_part[pos + 1] == "[":
        close = key_part.find("]", pos + 2)
        if close == -1:
            break
        raw_attr = key_part[pos + 2 : close]
        if "=" in raw_attr:
            k, v = raw_attr.split("=", 1)
            attrs.append(_ParsedAttr(key=k, value=v))
        else:
            attrs.append(_ParsedAttr(key=raw_attr, value=None))
        pos = close + 1
    return _ParsedAttrs(attrs=tuple(attrs), end_pos=pos)


def _has_following_sibling(
    parsed: list[_ParsedLine | None], index: int, depth: int
) -> bool:
    for item in parsed[index + 1 :]:
        if item is None:
            continue
        if item.depth < depth:
            return False
        if item.depth == depth:
            return True
    return False
