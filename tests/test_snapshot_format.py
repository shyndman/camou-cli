"""Unit tests for 24-bit Snapshot and Snapshot Diff formatting."""

from __future__ import annotations

import io

import pytest
from rich.console import Console
from rich.text import Text

from camou_cli.snapshot_format import (
    _S_EMPH_ADD_BG,
    _S_EMPH_DEL_BG,
    _S_GUTTER_ADD,
    _S_GUTTER_CTX,
    _S_GUTTER_DEL,
    _S_LINE_ADD_BG,
    _S_LINE_DEL_BG,
    _S_NAME_ESCAPE,
    _S_REF_NUM,
    _S_REF_PILL_BG,
    _S_ROLE_ACTION,
    _S_ROLE_CONTENT,
    _S_ROLE_FRAME,
    _S_ROLE_HEADING,
    _S_ROLE_INPUT,
    _S_ROLE_LANDMARK,
    _S_ROLE_OTHER,
    _S_ROLE_WRAPPER,
    _S_STATE_ACTIVE_BG,
    _S_STATE_ACTIVE_NAME,
    _S_STATE_DISABLED_NAME,
    _S_STATE_MIXED_VAL,
    _S_STATE_POS_NAME,
    _S_URL_FRAGMENT,
    _S_URL_HOST,
    _S_URL_PATH,
    _S_URL_PORT,
    _S_URL_QUERY_KEY,
    _S_URL_QUERY_VAL,
    _S_URL_SCHEME,
    format_snapshot,
    format_snapshot_diff,
    format_snapshot_footer,
    format_snapshot_unchanged,
    print_colored_snapshot,
    should_use_color,
)
from camou_cli.types import ColorMode


def _render_to_ansi(
    *,
    snapshot: str | None = None,
    snapshot_diff: str | None = None,
    snapshot_unchanged: bool | None = None,
    snapshot_path: str | None = None,
    width: int = 80,
) -> str:
    buf = io.StringIO()
    console = Console(
        file=buf,
        force_terminal=True,
        color_system="truecolor",
        width=width,
        highlight=False,
        soft_wrap=True,
    )
    print_colored_snapshot(
        snapshot=snapshot,
        snapshot_diff=snapshot_diff,
        snapshot_unchanged=snapshot_unchanged,
        snapshot_path=snapshot_path,
        console=console,
    )
    return buf.getvalue()


def _styles_for_substring(text: Text, sub: str) -> list[object]:
    """Return every span style overlapping the first occurrence of ``sub``."""
    idx = text.plain.index(sub)
    end = idx + len(sub)
    return [span.style for span in text.spans if span.start < end and span.end > idx]


class TestShouldUseColor:
    @pytest.mark.parametrize(
        ("mode", "is_tty", "environ", "expected"),
        [
            (ColorMode.NEVER, True, {"FORCE_COLOR": "1"}, False),
            (ColorMode.ALWAYS, False, {"NO_COLOR": "1"}, True),
            (ColorMode.AUTO, True, {"NO_COLOR": "1", "FORCE_COLOR": "1"}, False),
            (ColorMode.AUTO, True, {"NO_COLOR": ""}, True),
            (ColorMode.AUTO, False, {"FORCE_COLOR": "1"}, True),
            (ColorMode.AUTO, False, {"FORCE_COLOR": "0"}, False),
            (ColorMode.AUTO, True, {}, True),
            (ColorMode.AUTO, False, {}, False),
        ],
    )
    def test_activation_policy(
        self,
        mode: ColorMode,
        is_tty: bool,
        environ: dict[str, str],
        expected: bool,
    ):
        assert should_use_color(mode, is_tty=is_tty, environ=environ) is expected


class TestFormatSnapshot:
    def test_tree_connectors_and_alignment(self):
        tree = "\n".join(
            [
                "- banner:",
                '  - navigation "Primary" [ref=e1]:',
                '    - link "Home" [ref=e2]',
                '    - link "Docs" [ref=e3]',
                "- main:",
                '  - heading "Hi" [level=1] [ref=e4]',
            ]
        )
        lines = [line.plain for line in format_snapshot(tree)]
        assert lines[0].startswith("├─ banner")
        assert lines[1].startswith("│  └─ navigation")
        assert lines[2].startswith("│     ├─ link")
        assert lines[3].startswith("│     └─ link")
        assert lines[4].startswith("└─ main")
        assert lines[5].startswith("   └─ heading")

    def test_semantic_role_tiers(self):
        samples = [
            ('- button "Go" [ref=e1]', "button", _S_ROLE_ACTION),
            ('- textbox "Email" [ref=e2]', "textbox", _S_ROLE_INPUT),
            ('- heading "Title" [level=1] [ref=e3]', "heading", _S_ROLE_HEADING),
            ("- navigation:", "navigation", _S_ROLE_LANDMARK),
            ("- iframe [ref=e4]:", "iframe", _S_ROLE_FRAME),
            ("- paragraph: Hello", "paragraph", _S_ROLE_CONTENT),
            ("- generic [ref=e5]:", "generic", _S_ROLE_WRAPPER),
            ("- customwidget [ref=e6]", "customwidget", _S_ROLE_OTHER),
        ]
        for raw, role, expected_style in samples:
            rendered = format_snapshot(raw)[0]
            assert expected_style in _styles_for_substring(rendered, role)

    def test_ref_badge_subtokens_and_pill_bg(self):
        rendered = format_snapshot('- link "Home" [ref=e42]')[0]
        assert "@e42" in rendered.plain
        assert "[ref=" not in rendered.plain
        digit_styles = _styles_for_substring(rendered, "42")
        assert (_S_REF_NUM + _S_REF_PILL_BG) in digit_styles

    def test_accessible_name_escapes_and_regex(self):
        rendered = format_snapshot(r'- button "Say \"hi\"" [ref=e1]')[0]
        assert _S_NAME_ESCAPE in _styles_for_substring(rendered, r"\"")

        regex_rendered = format_snapshot("- heading /Page \\d+/ [level=2]")[0]
        assert "/Page \\d+/" in regex_rendered.plain

    def test_differentiated_state_attributes(self):
        raw = (
            '- checkbox "All" [checked=mixed] [disabled] [active] '
            "[expanded] [level=2] [cursor=pointer] [custom=yes] [ref=e9]"
        )
        rendered = format_snapshot(raw)[0]
        assert _S_STATE_MIXED_VAL in _styles_for_substring(rendered, "mixed")
        assert _S_STATE_DISABLED_NAME in _styles_for_substring(rendered, "disabled")
        assert (_S_STATE_ACTIVE_NAME + _S_STATE_ACTIVE_BG) in _styles_for_substring(
            rendered, "active"
        )
        assert _S_STATE_POS_NAME in _styles_for_substring(rendered, "expanded")
        assert "[level=2]" in rendered.plain
        assert "[cursor=pointer]" in rendered.plain
        assert "[custom=yes]" in rendered.plain

    def test_url_property_subtokenization(self):
        raw = "  - /url: https://example.com:8443/docs/api?tab=1&mode=fast#top"
        rendered = format_snapshot(raw)[0]
        assert _S_URL_SCHEME in _styles_for_substring(rendered, "https://")
        assert _S_URL_HOST in _styles_for_substring(rendered, "example.com")
        assert _S_URL_PORT in _styles_for_substring(rendered, "8443")
        assert _S_URL_PATH in _styles_for_substring(rendered, "/docs/api")
        assert _S_URL_QUERY_KEY in _styles_for_substring(rendered, "tab")
        assert _S_URL_QUERY_VAL in _styles_for_substring(rendered, "fast")
        assert _S_URL_FRAGMENT in _styles_for_substring(rendered, "top")

    def test_yaml_quoted_key_with_colon_and_inline_text(self):
        raw = """- 'link "Step 1: Intro" [ref=e3]': Click here"""
        rendered = format_snapshot(raw)[0]
        assert 'link "Step 1: Intro"' in rendered.plain
        assert "@e3" in rendered.plain
        assert ": Click here" in rendered.plain
        assert _S_ROLE_ACTION in _styles_for_substring(rendered, "link")

    def test_text_node_and_unchanged_ref_line(self):
        text_line = format_snapshot("  - text: Hello world")[0]
        assert "text: Hello world" in text_line.plain

        unchanged_line = format_snapshot("  - ref=e7 [unchanged]")[0]
        assert "@e7" in unchanged_line.plain
        assert "[unchanged]" in unchanged_line.plain


class TestFormatSnapshotDiff:
    def test_gutters_full_width_and_intraline_emphasis(self):
        diff = "\n".join(
            [
                "@@ -1,3 +1,3 @@",
                " - main:",
                '-  - button "Submit" [disabled] [ref=e9]',
                '+  - button "Submitting..." [ref=e9]',
            ]
        )
        width = 80
        lines = format_snapshot_diff(diff, width=width)
        assert len(lines) == 4

        hunk, ctx, deleted, added = lines
        assert hunk.cell_len == width
        assert deleted.cell_len == width
        assert added.cell_len == width

        # Distinct gutter vs body backgrounds
        assert _S_GUTTER_CTX in _styles_for_substring(ctx, "   ")
        assert _S_GUTTER_DEL in _styles_for_substring(deleted, " - ")
        assert _S_GUTTER_ADD in _styles_for_substring(added, " + ")
        assert _S_LINE_DEL_BG in _styles_for_substring(deleted, "button")
        assert _S_LINE_ADD_BG in _styles_for_substring(added, "button")

        # Intra-line emphasis on changed spans while keeping syntax foreground
        assert _S_EMPH_DEL_BG in _styles_for_substring(deleted, "Submit")
        assert _S_EMPH_DEL_BG in _styles_for_substring(deleted, "disabled")
        assert _S_EMPH_ADD_BG in _styles_for_substring(added, "Submitting...")
        assert _S_ROLE_ACTION in _styles_for_substring(deleted, "button")
        assert _S_ROLE_ACTION in _styles_for_substring(added, "button")

    def test_standalone_add_and_low_similarity_pair(self):
        diff = "\n".join(
            [
                "@@ -1,1 +1,2 @@",
                '-  - link "Alpha" [ref=e1]',
                '+  - heading "Completely Different Content Here" [level=1] [ref=e99]',
                "+  - status [ref=e100]: Ready",
            ]
        )
        lines = format_snapshot_diff(diff, width=90)
        assert len(lines) == 4
        # Unrelated pair should not get noisy intra-line emphasis
        assert _S_EMPH_DEL_BG not in _styles_for_substring(lines[1], "Alpha")
        assert _S_EMPH_ADD_BG not in _styles_for_substring(lines[2], "Completely")
        assert lines[3].cell_len == 90

    def test_truecolor_ansi_escape_sequences_emitted(self):
        diff = '@@ -1,1 +1,1 @@\n-- button "Old" [ref=e1]\n+- button "New" [ref=e1]'
        ansi = _render_to_ansi(
            snapshot_diff=diff,
            snapshot_path="/tmp/camou/snapshot-0002.yml",
        )
        assert "\x1b[38;2;" in ansi
        assert "\x1b[48;2;" in ansi
        assert "snapshot-0002.yml" in ansi


class TestFooterAndUnchanged:
    def test_footer_and_unchanged_formatting(self):
        footer = format_snapshot_footer("/tmp/dir/snapshot-0001.yml")
        assert footer.plain == "[snapshot: /tmp/dir/snapshot-0001.yml]"

        unchanged = format_snapshot_unchanged("/tmp/dir/snapshot-0001.yml")
        assert "no change" in unchanged.plain
        assert "snapshot-0001.yml" in unchanged.plain

        unchanged_no_path = format_snapshot_unchanged(None)
        assert "no change" in unchanged_no_path.plain
        assert "snapshot" not in unchanged_no_path.plain
