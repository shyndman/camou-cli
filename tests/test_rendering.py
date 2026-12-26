"""Unit tests for 24-bit Snapshot and Snapshot Diff rendering."""

from __future__ import annotations

import io

import pytest
from rich.console import Console
from rich.text import Text

from camou_cli.protocol import ResponseData
from camou_cli.rendering import (
    print_colored_snapshot,
    render_snapshot,
    render_snapshot_diff,
    render_snapshot_footer,
    render_snapshot_unchanged,
    should_use_color,
)
from camou_cli.rendering._palette import (
    S_EMPH_ADD_BG,
    S_EMPH_DEL_BG,
    S_GUTTER_ADD,
    S_GUTTER_CTX,
    S_GUTTER_DEL,
    S_LINE_ADD_BG,
    S_LINE_DEL_BG,
    S_NAME_ESCAPE,
    S_REF_NUM,
    S_REF_PILL_BG,
    S_ROLE_ACTION,
    S_ROLE_CONTENT,
    S_ROLE_FRAME,
    S_ROLE_HEADING,
    S_ROLE_INPUT,
    S_ROLE_LANDMARK,
    S_ROLE_OTHER,
    S_ROLE_WRAPPER,
    S_STATE_ACTIVE_BG,
    S_STATE_ACTIVE_NAME,
    S_STATE_DISABLED_NAME,
    S_STATE_MIXED_VAL,
    S_STATE_POS_NAME,
    S_URL_FRAGMENT,
    S_URL_HOST,
    S_URL_PATH,
    S_URL_PORT,
    S_URL_QUERY_KEY,
    S_URL_QUERY_VAL,
    S_URL_SCHEME,
)
from camou_cli.types import ColorMode


def _render_to_ansi(resp_data: ResponseData, *, width: int = 80) -> str:
    buf = io.StringIO()
    console = Console(
        file=buf,
        force_terminal=True,
        color_system="truecolor",
        no_color=False,
        width=width,
        highlight=False,
        soft_wrap=True,
    )
    print_colored_snapshot(resp_data, console=console)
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


class TestRenderSnapshot:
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
        lines = [line.plain for line in render_snapshot(tree)]
        assert lines[0].startswith("├─ banner")
        assert lines[1].startswith("│  └─ navigation")
        assert lines[2].startswith("│     ├─ link")
        assert lines[3].startswith("│     └─ link")
        assert lines[4].startswith("└─ main")
        assert lines[5].startswith("   └─ heading")

    def test_semantic_role_tiers(self):
        samples = [
            ('- button "Go" [ref=e1]', "button", S_ROLE_ACTION),
            ('- textbox "Email" [ref=e2]', "textbox", S_ROLE_INPUT),
            ('- heading "Title" [level=1] [ref=e3]', "heading", S_ROLE_HEADING),
            ("- navigation:", "navigation", S_ROLE_LANDMARK),
            ("- iframe [ref=e4]:", "iframe", S_ROLE_FRAME),
            ("- paragraph: Hello", "paragraph", S_ROLE_CONTENT),
            ("- generic [ref=e5]:", "generic", S_ROLE_WRAPPER),
            ("- customwidget [ref=e6]", "customwidget", S_ROLE_OTHER),
        ]
        for raw, role, expected_style in samples:
            rendered = render_snapshot(raw)[0]
            assert expected_style in _styles_for_substring(rendered, role)

    def test_ref_badge_subtokens_and_pill_bg(self):
        rendered = render_snapshot('- link "Home" [ref=e42]')[0]
        assert "@e42" in rendered.plain
        assert "[ref=" not in rendered.plain
        digit_styles = _styles_for_substring(rendered, "42")
        assert (S_REF_NUM + S_REF_PILL_BG) in digit_styles

    def test_accessible_name_escapes_and_regex(self):
        rendered = render_snapshot(r'- button "Say \"hi\"" [ref=e1]')[0]
        assert S_NAME_ESCAPE in _styles_for_substring(rendered, r"\"")

        regex_rendered = render_snapshot("- heading /Page \\d+/ [level=2]")[0]
        assert "/Page \\d+/" in regex_rendered.plain

    def test_differentiated_state_attributes(self):
        raw = (
            '- checkbox "All" [checked=mixed] [disabled] [active] '
            "[expanded] [level=2] [cursor=pointer] [custom=yes] [ref=e9]"
        )
        rendered = render_snapshot(raw)[0]
        assert S_STATE_MIXED_VAL in _styles_for_substring(rendered, "mixed")
        assert S_STATE_DISABLED_NAME in _styles_for_substring(rendered, "disabled")
        assert (S_STATE_ACTIVE_NAME + S_STATE_ACTIVE_BG) in _styles_for_substring(
            rendered, "active"
        )
        assert S_STATE_POS_NAME in _styles_for_substring(rendered, "expanded")
        assert "[level=2]" in rendered.plain
        assert "[cursor=pointer]" in rendered.plain
        assert "[custom=yes]" in rendered.plain

    def test_url_property_subtokenization(self):
        raw = "  - /url: https://example.com:8443/docs/api?tab=1&mode=fast#top"
        rendered = render_snapshot(raw)[0]
        assert S_URL_SCHEME in _styles_for_substring(rendered, "https://")
        assert S_URL_HOST in _styles_for_substring(rendered, "example.com")
        assert S_URL_PORT in _styles_for_substring(rendered, "8443")
        assert S_URL_PATH in _styles_for_substring(rendered, "/docs/api")
        assert S_URL_QUERY_KEY in _styles_for_substring(rendered, "tab")
        assert S_URL_QUERY_VAL in _styles_for_substring(rendered, "fast")
        assert S_URL_FRAGMENT in _styles_for_substring(rendered, "top")

    def test_yaml_single_and_double_quoted_keys(self):
        single = render_snapshot("""- 'link "Step 1: Intro" [ref=e3]': Click here""")[0]
        assert 'link "Step 1: Intro"' in single.plain
        assert "@e3" in single.plain
        assert ": Click here" in single.plain
        assert S_ROLE_ACTION in _styles_for_substring(single, "link")

        double = render_snapshot(r'- "button \"A: B\" [ref=e4]": Go')[0]
        assert 'button "A: B"' in double.plain
        assert "@e4" in double.plain
        assert ": Go" in double.plain
        assert S_ROLE_ACTION in _styles_for_substring(double, "button")

    def test_text_node_and_unchanged_ref_line(self):
        text_line = render_snapshot("  - text: Hello world")[0]
        assert "text: Hello world" in text_line.plain

        unchanged_line = render_snapshot("  - ref=e7 [unchanged]")[0]
        assert "@e7" in unchanged_line.plain
        assert "[unchanged]" in unchanged_line.plain


class TestRenderSnapshotDiff:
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
        lines = render_snapshot_diff(diff, width=width)
        assert len(lines) == 4

        hunk, ctx, deleted, added = lines
        assert hunk.cell_len == width
        assert deleted.cell_len == width
        assert added.cell_len == width

        assert S_GUTTER_CTX in _styles_for_substring(ctx, "   ")
        assert S_GUTTER_DEL in _styles_for_substring(deleted, " - ")
        assert S_GUTTER_ADD in _styles_for_substring(added, " + ")
        assert S_LINE_DEL_BG in _styles_for_substring(deleted, "button")
        assert S_LINE_ADD_BG in _styles_for_substring(added, "button")

        assert S_EMPH_DEL_BG in _styles_for_substring(deleted, "Submit")
        assert S_EMPH_DEL_BG in _styles_for_substring(deleted, "disabled")
        assert S_EMPH_ADD_BG in _styles_for_substring(added, "Submitting...")
        assert S_ROLE_ACTION in _styles_for_substring(deleted, "button")
        assert S_ROLE_ACTION in _styles_for_substring(added, "button")

    def test_offset_paired_and_indent_shifted_emphasis(self):
        diff = "\n".join(
            [
                "@@ -1,2 +1,1 @@",
                '-  - link "Removed banner" [ref=e1]',
                '-  - button "Save" [disabled] [ref=e2]',
                '+    - button "Saved" [ref=e2]',
            ]
        )
        lines = render_snapshot_diff(diff, width=80)
        assert S_EMPH_DEL_BG not in _styles_for_substring(lines[1], "Removed")
        assert S_EMPH_DEL_BG in _styles_for_substring(lines[2], "Save")
        assert S_EMPH_ADD_BG in _styles_for_substring(lines[3], "Saved")

    def test_wrapped_diff_line_pads_continuation_row_to_width(self):
        long_diff = "@@ -1,1 +1,1 @@\n+  - paragraph [ref=e1]: " + ("x" * 60)
        width = 40
        lines = render_snapshot_diff(long_diff, width=width)
        assert lines[1].cell_len > width
        assert lines[1].cell_len % width == 0

    def test_truecolor_ansi_escape_sequences_emitted(self):
        diff = '@@ -1,1 +1,1 @@\n-- button "Old" [ref=e1]\n+- button "New" [ref=e1]'
        ansi = _render_to_ansi(
            ResponseData(
                snapshot_diff=diff,
                snapshot_path="/tmp/camou/snapshot-0002.yml",
            )
        )
        assert "\x1b[38;2;" in ansi
        assert "\x1b[48;2;" in ansi
        assert "snapshot-0002.yml" in ansi


class TestFooterAndUnchanged:
    def test_footer_and_unchanged_formatting(self):
        footer = render_snapshot_footer("/tmp/dir/snapshot-0001.yml")
        assert footer.plain == "[snapshot: /tmp/dir/snapshot-0001.yml]"

        unchanged = render_snapshot_unchanged("/tmp/dir/snapshot-0001.yml")
        assert "no change" in unchanged.plain
        assert "snapshot-0001.yml" in unchanged.plain

        unchanged_no_path = render_snapshot_unchanged(None)
        assert "no change" in unchanged_no_path.plain
        assert "snapshot" not in unchanged_no_path.plain
