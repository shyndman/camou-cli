"""24-bit Rich formatting for Snapshots and Snapshot Diffs."""

from __future__ import annotations

import difflib
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from rich.console import Console
from rich.style import Style
from rich.text import Text

from .types import ColorMode

# ---------------------------------------------------------------------------
# Color activation policy
# ---------------------------------------------------------------------------


def should_use_color(
    mode: ColorMode,
    *,
    is_tty: bool,
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Resolve whether 24-bit color output should be enabled."""
    if mode is ColorMode.NEVER:
        return False
    if mode is ColorMode.ALWAYS:
        return True

    env = os.environ if environ is None else environ
    if env.get("NO_COLOR"):
        return False
    force = env.get("FORCE_COLOR")
    if force and force != "0":
        return True
    return is_tty


# ---------------------------------------------------------------------------
# 24-bit dark-mode palette (self-contained across varying dark terminal themes)
# ---------------------------------------------------------------------------

# Tree chrome & punctuation
_S_TREE_RAIL = Style.parse("#3d475c")
_S_TREE_BRANCH = Style.parse("#4f5d78")
_S_DIFF_BULLET = Style.parse("#586784")
_S_DIFF_SUB_BULLET = Style.parse("#47536b")
_S_COLON = Style.parse("#5a6780")
_S_CHANGED_TAG = Style.parse("bold #fbbf24")

# Semantic ARIA role tiers
_S_ROLE_ACTION = Style.parse("bold #67c8ff")
_S_ROLE_INPUT = Style.parse("bold #f6a868")
_S_ROLE_HEADING = Style.parse("bold #c99eff")
_S_ROLE_LANDMARK = Style.parse("#6dd3b8")
_S_ROLE_FRAME = Style.parse("bold #e888b8")
_S_ROLE_CONTENT = Style.parse("#8fa8c8")
_S_ROLE_WRAPPER = Style.parse("italic #647084")
_S_ROLE_OTHER = Style.parse("#9ab0d4")

# Accessible names & strings
_S_QUOTE = Style.parse("#7e6c52")
_S_NAME_BODY = Style.parse("#f2e5c6")
_S_NAME_ESCAPE = Style.parse("bold #f5a742")
_S_REGEX_SLASH = Style.parse("#9e6b84")
_S_REGEX_BODY = Style.parse("#f0a0b8")

# Inline & explicit text nodes
_S_TEXT_KEYWORD = Style.parse("italic #6c8099")
_S_INLINE_TEXT = Style.parse("#d4dce8")

# @ref badge sub-tokens (with and without pill background)
_S_REF_PILL_BG = Style.parse("on #192c3b")
_S_REF_AT = Style.parse("#54a6c9")
_S_REF_PREFIX = Style.parse("#7dd3fc")
_S_REF_NUM = Style.parse("bold #dff7ff")

# State & attribute bracket sub-tokens
_S_ATTR_BRACKET = Style.parse("#525f78")
_S_ATTR_EQ = Style.parse("#5a6780")

_S_STATE_POS_BRACKET = Style.parse("#366656")
_S_STATE_POS_NAME = Style.parse("#6ee7b7")

_S_STATE_MIXED_BRACKET = Style.parse("#6e5a38")
_S_STATE_MIXED_KEY = Style.parse("#d4b483")
_S_STATE_MIXED_VAL = Style.parse("bold #fbbf24")

_S_STATE_DISABLED_BRACKET = Style.parse("#5e4b56")
_S_STATE_DISABLED_NAME = Style.parse("italic strike #8c7682")

_S_STATE_ACTIVE_BG = Style.parse("on #332a14")
_S_STATE_ACTIVE_BRACKET = Style.parse("#8a6e28")
_S_STATE_ACTIVE_NAME = Style.parse("bold #ffd166")

_S_LEVEL_BRACKET = Style.parse("#5b4d78")
_S_LEVEL_KEY = Style.parse("#9c88c9")
_S_LEVEL_NUM = Style.parse("bold #e8c27a")

_S_CURSOR_BRACKET = Style.parse("#434e63")
_S_CURSOR_KEY = Style.parse("#6a7994")
_S_CURSOR_VAL = Style.parse("italic #84a5c7")

_S_UNCHANGED_TEXT = Style.parse("italic #5e687a")
_S_GENERIC_ATTR_KEY = Style.parse("#8596b0")
_S_GENERIC_ATTR_VAL = Style.parse("#a8bad4")

# Slash properties (/url, /placeholder, ...)
_S_PROP_SLASH = Style.parse("#a674ab")
_S_PROP_NAME = Style.parse("italic #b89ad9")
_S_PROP_VALUE = Style.parse("#b6c2d2")

# URL sub-tokens inside /url
_S_URL_SCHEME = Style.parse("#59919e")
_S_URL_HOST = Style.parse("#7ecae6")
_S_URL_PORT_COLON = Style.parse("#556e80")
_S_URL_PORT = Style.parse("#e5b567")
_S_URL_PATH = Style.parse("#a8c4de")
_S_URL_QUERY_PUNCT = Style.parse("#5c6c82")
_S_URL_QUERY_KEY = Style.parse("#d9b47a")
_S_URL_QUERY_VAL = Style.parse("#93c985")
_S_URL_FRAGMENT = Style.parse("#c49eff")

# Diff hunk header
_S_HUNK_BG = Style.parse("on #1a2133")
_S_HUNK_MARK = Style.parse("bold #6376ad")
_S_HUNK_OLD = Style.parse("#e07c86")
_S_HUNK_NEW = Style.parse("#74d6a2")
_S_HUNK_TAIL = Style.parse("italic #7a88a6")

# Diff gutters (distinct richer background from line body)
_S_GUTTER_ADD = Style.parse("bold #6ee7b7 on #163d2b")
_S_GUTTER_DEL = Style.parse("bold #f87171 on #421922")
_S_GUTTER_CTX = Style.parse("#465269 on #171c26")

# Diff line body backgrounds + intra-line emphasis backgrounds
_S_LINE_ADD_BG = Style.parse("on #10261c")
_S_LINE_DEL_BG = Style.parse("on #2b1319")
_S_EMPH_ADD_BG = Style.parse("on #1f5239")
_S_EMPH_DEL_BG = Style.parse("on #59202d")
_S_CTX_DIM = Style(dim=True)

# Footer & unchanged metadata
_S_FOOTER_BRACKET = Style.parse("#475369")
_S_FOOTER_LABEL = Style.parse("#6a7a96")
_S_FOOTER_DIR = Style.parse("#58667d")
_S_FOOTER_FILE = Style.parse("#93a8c7")
_S_NO_CHANGE_GLYPH = Style.parse("#5f738a")
_S_NO_CHANGE_TEXT = Style.parse("italic #75869e")

# ---------------------------------------------------------------------------
# Role semantic classification
# ---------------------------------------------------------------------------

_ACTION_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "link",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "tab",
    }
)
_INPUT_ROLES: frozenset[str] = frozenset(
    {
        "checkbox",
        "combobox",
        "listbox",
        "option",
        "radio",
        "searchbox",
        "select",
        "slider",
        "spinbutton",
        "switch",
        "textarea",
        "textbox",
    }
)
_LANDMARK_ROLES: frozenset[str] = frozenset(
    {
        "alert",
        "alertdialog",
        "banner",
        "complementary",
        "contentinfo",
        "dialog",
        "form",
        "main",
        "menu",
        "menubar",
        "navigation",
        "region",
        "search",
        "status",
        "tablist",
        "tabpanel",
        "toolbar",
    }
)
_FRAME_ROLES: frozenset[str] = frozenset({"application", "document", "iframe"})
_CONTENT_ROLES: frozenset[str] = frozenset(
    {
        "article",
        "blockquote",
        "caption",
        "cell",
        "code",
        "columnheader",
        "definition",
        "emphasis",
        "figcaption",
        "figure",
        "grid",
        "gridcell",
        "img",
        "list",
        "listitem",
        "paragraph",
        "row",
        "rowheader",
        "section",
        "strong",
        "table",
        "term",
        "time",
        "tree",
        "treeitem",
    }
)
_WRAPPER_ROLES: frozenset[str] = frozenset(
    {"generic", "group", "none", "presentation", "rowgroup", "separator"}
)
_POSITIVE_STATES: frozenset[str] = frozenset(
    {"checked", "expanded", "pressed", "selected"}
)


def _role_style(role: str) -> Style:
    if role == "heading":
        return _S_ROLE_HEADING
    if role in _ACTION_ROLES:
        return _S_ROLE_ACTION
    if role in _INPUT_ROLES:
        return _S_ROLE_INPUT
    if role in _LANDMARK_ROLES:
        return _S_ROLE_LANDMARK
    if role in _FRAME_ROLES:
        return _S_ROLE_FRAME
    if role in _CONTENT_ROLES:
        return _S_ROLE_CONTENT
    if role in _WRAPPER_ROLES:
        return _S_ROLE_WRAPPER
    return _S_ROLE_OTHER


# ---------------------------------------------------------------------------
# Regexes for ARIA snapshot syntax & URLs
# ---------------------------------------------------------------------------

_INDENT_LINE_RE = re.compile(r"^(?P<indent> *)-\s+(?P<body>.*)$")
_TEXT_NODE_RE = re.compile(r"^text:(?:\s+(?P<value>.*))?$")
_PROP_NODE_RE = re.compile(r"^/(?P<name>[A-Za-z0-9_-]+):(?:\s+(?P<value>.*))?$")
_UNCHANGED_REF_RE = re.compile(r"^ref=(?P<ref>e\d+)\s+\[unchanged\]$")
_ROLE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*")
_REF_ID_RE = re.compile(r"^(?P<prefix>[A-Za-z]+)(?P<digits>\d+)$")
_STRING_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|.)")
_HUNK_HEADER_RE = re.compile(
    r"^(?P<open>@@)\s+(?P<old>-\d+(?:,\d+)?)\s+(?P<new>\+\d+(?:,\d+)?)\s+(?P<close>@@)(?P<tail>.*)$"
)
_URL_RE = re.compile(
    r"^(?:(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)"
    + r"(?P<host>[^/:?#]+)(?::(?P<port>\d+))?)?"
    + r"(?P<path>/[^?#]*)?"
    + r"(?:\?(?P<query>[^#]*))?"
    + r"(?:#(?P<fragment>.*))?$"
)
_DIFF_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|\s+")

_INTRA_LINE_SIMILARITY_THRESHOLD: float = 0.55


# ---------------------------------------------------------------------------
# Structured line & diff representations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ParsedAttr:
    key: str
    value: str | None


@dataclass(frozen=True)
class _ParsedElement:
    changed: bool
    role: str
    name: str | None
    name_is_regex: bool
    attrs: tuple[_ParsedAttr, ...]
    inline_text: str | None


@dataclass(frozen=True)
class _DiffEntry:
    kind: Literal["hunk", "add", "del", "ctx", "other"]
    raw: str


@dataclass(frozen=True)
class _CharSpan:
    start: int
    end: int


# ---------------------------------------------------------------------------
# Low-level token renderers
# ---------------------------------------------------------------------------


def _push(out: Text, text: str, style: Style | None = None) -> None:
    """Append styled text to ``out`` without triggering unused-return warnings."""
    _ = out.append(text, style=style)


def _push_text(out: Text, other: Text) -> None:
    """Append a ``Text`` instance to ``out``."""
    _ = out.append_text(other)


def _append_quoted_name(out: Text, raw_inner: str) -> None:
    """Append a double-quoted accessible name with highlighted escape sequences."""
    _push(out, '"', _S_QUOTE)
    pos = 0
    for m in _STRING_ESCAPE_RE.finditer(raw_inner):
        if m.start() > pos:
            _push(out, raw_inner[pos : m.start()], _S_NAME_BODY)
        _push(out, m.group(0), _S_NAME_ESCAPE)
        pos = m.end()
    if pos < len(raw_inner):
        _push(out, raw_inner[pos:], _S_NAME_BODY)
    _push(out, '"', _S_QUOTE)


def _append_ref_badge(out: Text, ref_id: str, *, allow_pill_bg: bool) -> None:
    """Render ``[ref=eN]`` as a crisp ``@eN`` badge (with pill bg in tree mode)."""
    bg = _S_REF_PILL_BG if allow_pill_bg else Style()
    if allow_pill_bg:
        _push(out, " ", bg)
    _push(out, "@", _S_REF_AT + bg)
    m = _REF_ID_RE.match(ref_id)
    if m:
        _push(out, m.group("prefix"), _S_REF_PREFIX + bg)
        _push(out, m.group("digits"), _S_REF_NUM + bg)
    else:
        _push(out, ref_id, _S_REF_NUM + bg)
    if allow_pill_bg:
        _push(out, " ", bg)


def _append_attr(out: Text, attr: _ParsedAttr, *, allow_pill_bg: bool) -> None:
    """Render one bracketed ARIA attribute with sub-token semantic styling."""
    if attr.key == "ref" and attr.value is not None:
        _append_ref_badge(out, attr.value, allow_pill_bg=allow_pill_bg)
        return

    bracket_s, key_s, eq_s, val_s = (
        _S_ATTR_BRACKET,
        _S_GENERIC_ATTR_KEY,
        _S_ATTR_EQ,
        _S_GENERIC_ATTR_VAL,
    )
    if attr.key == "disabled" and attr.value is None:
        bracket_s, key_s = _S_STATE_DISABLED_BRACKET, _S_STATE_DISABLED_NAME
    elif attr.key == "active" and attr.value is None:
        bg = _S_STATE_ACTIVE_BG if allow_pill_bg else Style()
        bracket_s, key_s = _S_STATE_ACTIVE_BRACKET + bg, _S_STATE_ACTIVE_NAME + bg
    elif attr.key in _POSITIVE_STATES and attr.value is None:
        bracket_s, key_s = _S_STATE_POS_BRACKET, _S_STATE_POS_NAME
    elif attr.key in _POSITIVE_STATES and attr.value == "mixed":
        bracket_s, key_s, eq_s, val_s = (
            _S_STATE_MIXED_BRACKET,
            _S_STATE_MIXED_KEY,
            _S_STATE_MIXED_BRACKET,
            _S_STATE_MIXED_VAL,
        )
    elif attr.key == "level" and attr.value is not None:
        bracket_s, key_s, eq_s, val_s = (
            _S_LEVEL_BRACKET,
            _S_LEVEL_KEY,
            _S_LEVEL_BRACKET,
            _S_LEVEL_NUM,
        )
    elif attr.key == "cursor" and attr.value is not None:
        bracket_s, key_s, eq_s, val_s = (
            _S_CURSOR_BRACKET,
            _S_CURSOR_KEY,
            _S_CURSOR_BRACKET,
            _S_CURSOR_VAL,
        )
    elif attr.key == "unchanged" and attr.value is None:
        key_s = _S_UNCHANGED_TEXT

    _push(out, "[", bracket_s)
    _push(out, attr.key, key_s)
    if attr.value is not None:
        _push(out, "=", eq_s)
        _push(out, attr.value, val_s)
    _push(out, "]", bracket_s)


def _append_url(out: Text, raw_value: str) -> None:
    """Sub-tokenize a URL value into scheme, host, port, path, query, fragment."""
    # Unwrap YAML single/double quotes if Playwright quoted the URL value.
    quote_char: str | None = None
    inner = raw_value
    if (
        len(raw_value) >= 2
        and raw_value[0] == raw_value[-1]
        and raw_value[0] in ("'", '"')
    ):
        quote_char = raw_value[0]
        inner = raw_value[1:-1]

    m = _URL_RE.fullmatch(inner)
    if not m or (m.group("scheme") is None and m.group("path") is None):
        _push(out, raw_value, _S_PROP_VALUE)
        return

    if quote_char is not None:
        _push(out, quote_char, _S_QUOTE)

    if (scheme := m.group("scheme")) is not None:
        _push(out, scheme, _S_URL_SCHEME)
    if (host := m.group("host")) is not None:
        _push(out, host, _S_URL_HOST)
    if (port := m.group("port")) is not None:
        _push(out, ":", _S_URL_PORT_COLON)
        _push(out, port, _S_URL_PORT)
    if (path := m.group("path")) is not None:
        _push(out, path, _S_URL_PATH)
    if (query := m.group("query")) is not None:
        _push(out, "?", _S_URL_QUERY_PUNCT)
        for idx, pair in enumerate(query.split("&")):
            if idx > 0:
                _push(out, "&", _S_URL_QUERY_PUNCT)
            if "=" in pair:
                k, v = pair.split("=", 1)
                _push(out, k, _S_URL_QUERY_KEY)
                _push(out, "=", _S_URL_QUERY_PUNCT)
                _push(out, v, _S_URL_QUERY_VAL)
            else:
                _push(out, pair, _S_URL_QUERY_KEY)
    if (fragment := m.group("fragment")) is not None:
        _push(out, "#", _S_URL_QUERY_PUNCT)
        _push(out, fragment, _S_URL_FRAGMENT)

    if quote_char is not None:
        _push(out, quote_char, _S_QUOTE)


# ---------------------------------------------------------------------------
# ARIA element line parser
# ---------------------------------------------------------------------------


def _split_yaml_quoted_key(body: str) -> tuple[str, str | None] | None:
    """If ``body`` begins with a YAML-quoted key (``'...'`` or ``"..."``), unpack it.

    Returns ``(unquoted_key, inline_text)`` or ``None`` if not quoted.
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
                chars.append(ch)
                chars.append(body[i + 1])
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
        return "".join(chars), None
    if rest.startswith(": "):
        return "".join(chars), rest[2:]
    return None


def _parse_element_body(body: str) -> _ParsedElement | None:
    """Parse an ARIA element line body (after ``- ``) into typed components."""
    changed = False
    work = body
    if work.startswith("<changed> "):
        changed = True
        work = work[len("<changed> ") :]

    quoted = _split_yaml_quoted_key(work)
    if quoted is not None:
        key_part, inline_text = quoted
    else:
        key_part = work
        inline_text = None

    pos = 0
    n = len(key_part)

    role_match = _ROLE_RE.match(key_part)
    if not role_match:
        return None
    role = role_match.group(0)
    pos = role_match.end()

    # Optional accessible name ("..." or /.../)
    name: str | None = None
    name_is_regex = False
    if pos + 1 < n and key_part[pos] == " " and key_part[pos + 1] in ('"', "/"):
        delim = key_part[pos + 1]
        i = pos + 2
        while i < n:
            ch = key_part[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == delim:
                name = key_part[pos + 2 : i]
                name_is_regex = delim == "/"
                pos = i + 1
                break
            i += 1

    # Zero or more [attr] or [key=value] tokens
    attrs: list[_ParsedAttr] = []
    while pos < n:
        if key_part[pos] == " " and pos + 1 < n and key_part[pos + 1] == "[":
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
        else:
            break

    # Trailing colon / inline text (when key was not YAML-quoted)
    tail = key_part[pos:]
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
        name=name,
        name_is_regex=name_is_regex,
        attrs=tuple(attrs),
        inline_text=inline_text,
    )


def _render_aria_body(body: str, *, allow_pill_bg: bool) -> tuple[Text, bool]:
    """Render an ARIA line body (after ``- ``) into styled ``Text``.

    Returns ``(rendered_text, is_meta_node)`` where ``is_meta_node`` is True
    for ``text:`` and ``/prop:`` leaf annotations.
    """
    out = Text()

    if (m_text := _TEXT_NODE_RE.match(body)) is not None:
        _push(out, "text", _S_TEXT_KEYWORD)
        _push(out, ":", _S_COLON)
        if (val := m_text.group("value")) is not None:
            _push(out, " ")
            _push(out, val, _S_INLINE_TEXT)
        return out, True

    if (m_prop := _PROP_NODE_RE.match(body)) is not None:
        prop_name = m_prop.group("name")
        _push(out, "/", _S_PROP_SLASH)
        _push(out, prop_name, _S_PROP_NAME)
        _push(out, ":", _S_COLON)
        if (val := m_prop.group("value")) is not None:
            _push(out, " ")
            if prop_name == "url":
                _append_url(out, val)
            else:
                _push(out, val, _S_PROP_VALUE)
        return out, True

    if (m_unchanged := _UNCHANGED_REF_RE.match(body)) is not None:
        _append_ref_badge(out, m_unchanged.group("ref"), allow_pill_bg=allow_pill_bg)
        _push(out, " ")
        _append_attr(
            out,
            _ParsedAttr(key="unchanged", value=None),
            allow_pill_bg=allow_pill_bg,
        )
        return out, True

    elem = _parse_element_body(body)
    if elem is None:
        _push(out, body, _S_INLINE_TEXT)
        return out, False

    if elem.changed:
        _push(out, "<changed> ", _S_CHANGED_TAG)

    _push(out, elem.role, _role_style(elem.role))

    if elem.name is not None:
        _push(out, " ")
        if elem.name_is_regex:
            _push(out, "/", _S_REGEX_SLASH)
            _push(out, elem.name, _S_REGEX_BODY)
            _push(out, "/", _S_REGEX_SLASH)
        else:
            _append_quoted_name(out, elem.name)

    for attr in elem.attrs:
        _push(out, " ")
        _append_attr(out, attr, allow_pill_bg=allow_pill_bg)

    if elem.inline_text is not None:
        _push(out, ": ", _S_COLON)
        _push(out, elem.inline_text, _S_INLINE_TEXT)

    return out, False


# ---------------------------------------------------------------------------
# Full Snapshot renderer (true box-drawing tree connectors)
# ---------------------------------------------------------------------------


def _has_following_sibling(
    parsed: list[tuple[int, str] | None], index: int, depth: int
) -> bool:
    for item in parsed[index + 1 :]:
        if item is None:
            continue
        if item[0] < depth:
            return False
        if item[0] == depth:
            return True
    return False


def format_snapshot(snapshot: str) -> list[Text]:
    """Render a full ARIA Snapshot into 24-bit styled Rich ``Text`` lines."""
    raw_lines = snapshot.splitlines()
    parsed: list[tuple[int, str] | None] = [
        (len(m.group("indent")) // 2, m.group("body"))
        if (m := _INDENT_LINE_RE.match(line))
        else None
        for line in raw_lines
    ]

    active_rails: list[bool] = []
    result: list[Text] = []

    for idx, item in enumerate(parsed):
        if item is None:
            result.append(Text(raw_lines[idx], style=_S_INLINE_TEXT))
            continue

        depth, body = item
        has_next = _has_following_sibling(parsed, idx, depth)

        while len(active_rails) < depth:
            active_rails.append(False)
        active_rails = active_rails[:depth]

        line_text = Text()
        for rail in active_rails:
            if rail:
                _push(line_text, "│  ", _S_TREE_RAIL)
            else:
                _push(line_text, "   ")

        connector = "├─ " if has_next else "└─ "
        _push(line_text, connector, _S_TREE_BRANCH)

        rendered_body, _ = _render_aria_body(body, allow_pill_bg=True)
        _push_text(line_text, rendered_body)
        result.append(line_text)

        active_rails.append(has_next)

    return result


# ---------------------------------------------------------------------------
# Snapshot Diff renderer (gutters, full-width bands, intra-line emphasis)
# ---------------------------------------------------------------------------


def _compute_intraline_spans(
    old_plain: str, new_plain: str, *, prefix_len: int = 0
) -> tuple[list[_CharSpan], list[_CharSpan]]:
    """Compute changed character spans between a paired ``-`` and ``+`` line."""
    old_matches = list(_DIFF_TOKEN_RE.finditer(old_plain[prefix_len:]))
    new_matches = list(_DIFF_TOKEN_RE.finditer(new_plain[prefix_len:]))

    matcher = difflib.SequenceMatcher(
        a=[m.group(0) for m in old_matches],
        b=[m.group(0) for m in new_matches],
        autojunk=False,
    )
    if matcher.ratio() < _INTRA_LINE_SIMILARITY_THRESHOLD:
        return [], []

    old_emph: list[_CharSpan] = []
    new_emph: list[_CharSpan] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 < i2:
            old_emph.append(
                _CharSpan(
                    start=prefix_len + old_matches[i1].start(),
                    end=prefix_len + old_matches[i2 - 1].end(),
                )
            )
        if j1 < j2:
            new_emph.append(
                _CharSpan(
                    start=prefix_len + new_matches[j1].start(),
                    end=prefix_len + new_matches[j2 - 1].end(),
                )
            )

    return old_emph, new_emph


def _render_diff_aria_content(raw_after_prefix: str) -> tuple[Text, int]:
    """Render the ARIA content of one diff line and return ``(text, prefix_len)``."""
    m = _INDENT_LINE_RE.match(raw_after_prefix)
    if not m:
        return Text(raw_after_prefix, style=_S_INLINE_TEXT), 0

    depth = len(m.group("indent")) // 2
    body = m.group("body")

    content = Text()
    if depth:
        _push(content, "│ " * depth, _S_TREE_RAIL)

    rendered_body, is_meta = _render_aria_body(body, allow_pill_bg=False)
    if is_meta:
        _push(content, "· ", _S_DIFF_SUB_BULLET)
    else:
        _push(content, "• ", _S_DIFF_BULLET)
    prefix_len = len(content.plain)
    _push_text(content, rendered_body)
    return content, prefix_len


def _pad_to_width(line: Text, width: int, bg_style: Style) -> None:
    """Pad a diff line to full terminal width with ``bg_style``."""
    pad = width - line.cell_len
    if pad > 0:
        _push(line, " " * pad, bg_style)


def _render_hunk_header(raw: str, width: int) -> Text:
    line = Text()
    m = _HUNK_HEADER_RE.match(raw)
    if m:
        _push(line, " ", _S_HUNK_BG)
        _push(line, m.group("open"), _S_HUNK_MARK + _S_HUNK_BG)
        _push(line, " ", _S_HUNK_BG)
        _push(line, m.group("old"), _S_HUNK_OLD + _S_HUNK_BG)
        _push(line, " ", _S_HUNK_BG)
        _push(line, m.group("new"), _S_HUNK_NEW + _S_HUNK_BG)
        _push(line, " ", _S_HUNK_BG)
        _push(line, m.group("close"), _S_HUNK_MARK + _S_HUNK_BG)
        if tail := m.group("tail"):
            _push(line, tail, _S_HUNK_TAIL + _S_HUNK_BG)
    else:
        _push(line, f" {raw}", _S_HUNK_MARK + _S_HUNK_BG)
    _pad_to_width(line, width, _S_HUNK_BG)
    return line


def _assemble_diff_line(
    *,
    gutter: str,
    gutter_style: Style,
    content: Text,
    width: int,
    line_bg: Style | None = None,
    emph_bg: Style | None = None,
    emph_spans: Sequence[_CharSpan] = (),
    dim: bool = False,
) -> Text:
    if dim:
        content.stylize(_S_CTX_DIM)
    if line_bg is not None:
        content.stylize(line_bg)
    if emph_bg is not None:
        for span in emph_spans:
            content.stylize(emph_bg, span.start, span.end)

    line = Text()
    _push(line, gutter, gutter_style)
    _push(line, " ", line_bg if line_bg is not None else Style())
    _push_text(line, content)

    if line_bg is not None:
        _pad_to_width(line, width, line_bg)
    return line


def _classify_diff_lines(diff: str) -> list[_DiffEntry]:
    entries: list[_DiffEntry] = []
    for raw in diff.splitlines():
        if raw.startswith("@@"):
            entries.append(_DiffEntry(kind="hunk", raw=raw))
        elif raw.startswith("+"):
            entries.append(_DiffEntry(kind="add", raw=raw[1:]))
        elif raw.startswith("-"):
            entries.append(_DiffEntry(kind="del", raw=raw[1:]))
        elif raw.startswith(" "):
            entries.append(_DiffEntry(kind="ctx", raw=raw[1:]))
        else:
            entries.append(_DiffEntry(kind="other", raw=raw))
    return entries


def format_snapshot_diff(diff: str, *, width: int) -> list[Text]:
    """Render a unified Snapshot Diff with gutters, full-width bands, and emphasis."""
    entries = _classify_diff_lines(diff)
    result: list[Text] = []
    i = 0
    n = len(entries)

    while i < n:
        entry = entries[i]
        if entry.kind == "hunk":
            result.append(_render_hunk_header(entry.raw, width))
            i += 1
            continue

        if entry.kind == "ctx":
            content, _ = _render_diff_aria_content(entry.raw)
            result.append(
                _assemble_diff_line(
                    gutter="   ",
                    gutter_style=_S_GUTTER_CTX,
                    content=content,
                    width=width,
                    dim=True,
                )
            )
            i += 1
            continue

        if entry.kind == "del":
            # Collect contiguous '-' block and any immediately following '+' block
            del_start = i
            while i < n and entries[i].kind == "del":
                i += 1
            del_block = entries[del_start:i]

            add_start = i
            while i < n and entries[i].kind == "add":
                i += 1
            add_block = entries[add_start:i]

            del_rendered = [_render_diff_aria_content(e.raw) for e in del_block]
            add_rendered = [_render_diff_aria_content(e.raw) for e in add_block]

            del_emph: list[list[_CharSpan]] = [[] for _ in del_rendered]
            add_emph: list[list[_CharSpan]] = [[] for _ in add_rendered]

            pair_count = min(len(del_rendered), len(add_rendered))
            for k in range(pair_count):
                del_text, del_prefix = del_rendered[k]
                add_text, add_prefix = add_rendered[k]
                if del_prefix == add_prefix:
                    d_spans, a_spans = _compute_intraline_spans(
                        del_text.plain, add_text.plain, prefix_len=del_prefix
                    )
                    del_emph[k] = d_spans
                    add_emph[k] = a_spans

            for (content, _), spans in zip(del_rendered, del_emph, strict=True):
                result.append(
                    _assemble_diff_line(
                        gutter=" - ",
                        gutter_style=_S_GUTTER_DEL,
                        content=content,
                        line_bg=_S_LINE_DEL_BG,
                        emph_bg=_S_EMPH_DEL_BG,
                        emph_spans=spans,
                        width=width,
                    )
                )

            for (content, _), spans in zip(add_rendered, add_emph, strict=True):
                result.append(
                    _assemble_diff_line(
                        gutter=" + ",
                        gutter_style=_S_GUTTER_ADD,
                        content=content,
                        line_bg=_S_LINE_ADD_BG,
                        emph_bg=_S_EMPH_ADD_BG,
                        emph_spans=spans,
                        width=width,
                    )
                )
            continue

        if entry.kind == "add":
            content, _ = _render_diff_aria_content(entry.raw)
            result.append(
                _assemble_diff_line(
                    gutter=" + ",
                    gutter_style=_S_GUTTER_ADD,
                    content=content,
                    line_bg=_S_LINE_ADD_BG,
                    width=width,
                )
            )
            i += 1
            continue

        result.append(Text(entry.raw, style=_S_INLINE_TEXT))
        i += 1

    return result


# ---------------------------------------------------------------------------
# Footer & unchanged status
# ---------------------------------------------------------------------------


def format_snapshot_footer(snapshot_path: str) -> Text:
    """Render the ``[snapshot: /path/to/file.yml]`` footer line."""
    directory, filename = os.path.split(snapshot_path)
    out = Text()
    _push(out, "[", _S_FOOTER_BRACKET)
    _push(out, "snapshot", _S_FOOTER_LABEL)
    _push(out, ": ", _S_FOOTER_BRACKET)
    if directory:
        _push(out, f"{directory}{os.sep}", _S_FOOTER_DIR)
    _push(out, filename, _S_FOOTER_FILE)
    _push(out, "]", _S_FOOTER_BRACKET)
    return out


def format_snapshot_unchanged(snapshot_path: str | None) -> Text:
    """Render the ``(no change)`` status line, with optional snapshot path."""
    out = Text()
    _push(out, "○ ", _S_NO_CHANGE_GLYPH)
    _push(out, "no change", _S_NO_CHANGE_TEXT)
    if snapshot_path is not None:
        _push(out, "  ")
        _push_text(out, format_snapshot_footer(snapshot_path))
    return out


# ---------------------------------------------------------------------------
# Top-level Console print entry points
# ---------------------------------------------------------------------------


def print_colored_snapshot(
    *,
    snapshot: str | None,
    snapshot_diff: str | None,
    snapshot_unchanged: bool | None,
    snapshot_path: str | None,
    console: Console | None = None,
) -> None:
    """Render Snapshot, Snapshot Diff, or unchanged status to a 24-bit Console."""
    out = (
        Console(
            force_terminal=True,
            color_system="truecolor",
            no_color=False,
            highlight=False,
            soft_wrap=True,
        )
        if console is None
        else console
    )

    if snapshot is not None:
        for line in format_snapshot(snapshot):
            out.print(line)
        if snapshot_path is not None:
            out.print(format_snapshot_footer(snapshot_path))
    elif snapshot_diff is not None:
        for line in format_snapshot_diff(snapshot_diff, width=out.width):
            out.print(line)
        if snapshot_path is not None:
            out.print(format_snapshot_footer(snapshot_path))
    elif snapshot_unchanged:
        out.print(format_snapshot_unchanged(snapshot_path))
