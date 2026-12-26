"""24-bit dark-mode color palette and ARIA role classification for terminal rendering.

This module defines the self-contained truecolor palette used when rendering
Snapshots and Snapshot Diffs on dark terminals. Every style uses explicit 24-bit
RGB colors rather than ANSI 16-color slots so visual hierarchy stays consistent
across differing per-tab terminal themes.
"""

from __future__ import annotations

from rich.style import Style
from rich.text import Text

# Tree chrome & punctuation
S_TREE_RAIL = Style.parse("#3d475c")
S_TREE_BRANCH = Style.parse("#4f5d78")
S_DIFF_BULLET = Style.parse("#586784")
S_DIFF_SUB_BULLET = Style.parse("#47536b")
S_COLON = Style.parse("#5a6780")
S_CHANGED_TAG = Style.parse("bold #fbbf24")

# Semantic ARIA role tiers
S_ROLE_ACTION = Style.parse("bold #67c8ff")
S_ROLE_INPUT = Style.parse("bold #f6a868")
S_ROLE_HEADING = Style.parse("bold #c99eff")
S_ROLE_LANDMARK = Style.parse("#6dd3b8")
S_ROLE_FRAME = Style.parse("bold #e888b8")
S_ROLE_CONTENT = Style.parse("#8fa8c8")
S_ROLE_WRAPPER = Style.parse("italic #647084")
S_ROLE_OTHER = Style.parse("#9ab0d4")

# Accessible names & strings
S_QUOTE = Style.parse("#7e6c52")
S_NAME_BODY = Style.parse("#f2e5c6")
S_NAME_ESCAPE = Style.parse("bold #f5a742")
S_REGEX_SLASH = Style.parse("#9e6b84")
S_REGEX_BODY = Style.parse("#f0a0b8")

# Inline & explicit text nodes
S_TEXT_KEYWORD = Style.parse("italic #6c8099")
S_INLINE_TEXT = Style.parse("#d4dce8")

# @ref badge sub-tokens (with and without pill background)
S_REF_PILL_BG = Style.parse("on #192c3b")
S_REF_AT = Style.parse("#54a6c9")
S_REF_PREFIX = Style.parse("#7dd3fc")
S_REF_NUM = Style.parse("bold #dff7ff")

# State & attribute bracket sub-tokens
S_ATTR_BRACKET = Style.parse("#525f78")
S_ATTR_EQ = Style.parse("#5a6780")

S_STATE_POS_BRACKET = Style.parse("#366656")
S_STATE_POS_NAME = Style.parse("#6ee7b7")

S_STATE_MIXED_BRACKET = Style.parse("#6e5a38")
S_STATE_MIXED_KEY = Style.parse("#d4b483")
S_STATE_MIXED_VAL = Style.parse("bold #fbbf24")

S_STATE_DISABLED_BRACKET = Style.parse("#5e4b56")
S_STATE_DISABLED_NAME = Style.parse("italic strike #8c7682")

S_STATE_ACTIVE_BG = Style.parse("on #332a14")
S_STATE_ACTIVE_BRACKET = Style.parse("#8a6e28")
S_STATE_ACTIVE_NAME = Style.parse("bold #ffd166")

S_LEVEL_BRACKET = Style.parse("#5b4d78")
S_LEVEL_KEY = Style.parse("#9c88c9")
S_LEVEL_NUM = Style.parse("bold #e8c27a")

S_CURSOR_BRACKET = Style.parse("#434e63")
S_CURSOR_KEY = Style.parse("#6a7994")
S_CURSOR_VAL = Style.parse("italic #84a5c7")

S_UNCHANGED_TEXT = Style.parse("italic #5e687a")
S_GENERIC_ATTR_KEY = Style.parse("#8596b0")
S_GENERIC_ATTR_VAL = Style.parse("#a8bad4")

# Slash properties (/url, /placeholder, ...)
S_PROP_SLASH = Style.parse("#a674ab")
S_PROP_NAME = Style.parse("italic #b89ad9")
S_PROP_VALUE = Style.parse("#b6c2d2")

# URL sub-tokens inside /url
S_URL_SCHEME = Style.parse("#59919e")
S_URL_HOST = Style.parse("#7ecae6")
S_URL_PORT_COLON = Style.parse("#556e80")
S_URL_PORT = Style.parse("#e5b567")
S_URL_PATH = Style.parse("#a8c4de")
S_URL_QUERY_PUNCT = Style.parse("#5c6c82")
S_URL_QUERY_KEY = Style.parse("#d9b47a")
S_URL_QUERY_VAL = Style.parse("#93c985")
S_URL_FRAGMENT = Style.parse("#c49eff")

# Diff hunk header
S_HUNK_BG = Style.parse("on #1a2133")
S_HUNK_MARK = Style.parse("bold #6376ad")
S_HUNK_OLD = Style.parse("#e07c86")
S_HUNK_NEW = Style.parse("#74d6a2")
S_HUNK_TAIL = Style.parse("italic #7a88a6")

# Diff gutters (distinct richer background from line body)
S_GUTTER_ADD = Style.parse("bold #6ee7b7 on #163d2b")
S_GUTTER_DEL = Style.parse("bold #f87171 on #421922")
S_GUTTER_CTX = Style.parse("#465269 on #171c26")

# Diff line body backgrounds + intra-line emphasis backgrounds
S_LINE_ADD_BG = Style.parse("on #10261c")
S_LINE_DEL_BG = Style.parse("on #2b1319")
S_EMPH_ADD_BG = Style.parse("on #1f5239")
S_EMPH_DEL_BG = Style.parse("on #59202d")
S_CTX_DIM = Style(dim=True)

# Footer & unchanged metadata
S_FOOTER_BRACKET = Style.parse("#475369")
S_FOOTER_LABEL = Style.parse("#6a7a96")
S_FOOTER_DIR = Style.parse("#58667d")
S_FOOTER_FILE = Style.parse("#93a8c7")
S_NO_CHANGE_GLYPH = Style.parse("#5f738a")
S_NO_CHANGE_TEXT = Style.parse("italic #75869e")

# Role semantic tiers
ACTION_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "link",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "tab",
    }
)
INPUT_ROLES: frozenset[str] = frozenset(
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
LANDMARK_ROLES: frozenset[str] = frozenset(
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
FRAME_ROLES: frozenset[str] = frozenset({"application", "document", "iframe"})
CONTENT_ROLES: frozenset[str] = frozenset(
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
WRAPPER_ROLES: frozenset[str] = frozenset(
    {"generic", "group", "none", "presentation", "rowgroup", "separator"}
)
POSITIVE_STATES: frozenset[str] = frozenset(
    {"checked", "expanded", "pressed", "selected"}
)


def role_style(role: str) -> Style:
    """Map an ARIA role name to its semantic 24-bit foreground style."""
    if role == "heading":
        return S_ROLE_HEADING
    if role in ACTION_ROLES:
        return S_ROLE_ACTION
    if role in INPUT_ROLES:
        return S_ROLE_INPUT
    if role in LANDMARK_ROLES:
        return S_ROLE_LANDMARK
    if role in FRAME_ROLES:
        return S_ROLE_FRAME
    if role in CONTENT_ROLES:
        return S_ROLE_CONTENT
    if role in WRAPPER_ROLES:
        return S_ROLE_WRAPPER
    return S_ROLE_OTHER


def push(out: Text, text: str, style: Style | None = None) -> None:
    """Append styled text to ``out`` without triggering unused-return warnings."""
    _ = out.append(text, style=style)


def push_text(out: Text, other: Text) -> None:
    """Append a ``Text`` instance to ``out``."""
    _ = out.append_text(other)
