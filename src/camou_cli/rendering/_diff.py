"""24-bit Snapshot Diff rendering with gutters, full-width bands, and emphasis.

Unified diffs produced by ``TabObserver`` are rendered for dark terminals with
four visual layers: full-width hunk header bands, distinct richer gutter
backgrounds (`` + `` / `` - `` / ``   ``), softer full-width line body tints
(including wrapped continuation rows), and similarity-matched intra-line
emphasis spans layered underneath full ARIA syntax foreground colors.
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from rich.style import Style
from rich.text import Text

from ._aria import INDENT_LINE_RE, render_aria_body
from ._palette import (
    S_CTX_DIM,
    S_DIFF_BULLET,
    S_DIFF_SUB_BULLET,
    S_EMPH_ADD_BG,
    S_EMPH_DEL_BG,
    S_GUTTER_ADD,
    S_GUTTER_CTX,
    S_GUTTER_DEL,
    S_HUNK_BG,
    S_HUNK_MARK,
    S_HUNK_NEW,
    S_HUNK_OLD,
    S_HUNK_TAIL,
    S_INLINE_TEXT,
    S_LINE_ADD_BG,
    S_LINE_DEL_BG,
    S_TREE_RAIL,
    push,
    push_text,
)

logger = logging.getLogger(__name__)

_HUNK_HEADER_RE = re.compile(
    r"^(?P<open>@@)\s+(?P<old>-\d+(?:,\d+)?)\s+(?P<new>\+\d+(?:,\d+)?)"
    + r"\s+(?P<close>@@)(?P<tail>.*)$"
)
_DIFF_TOKEN_RE = re.compile(r"\w+|[^\w\s]+|\s+")
_INTRA_LINE_SIMILARITY_THRESHOLD: float = 0.55


@dataclass(frozen=True)
class _DiffEntry:
    kind: Literal["hunk", "add", "del", "ctx", "other"]
    raw: str


@dataclass(frozen=True)
class _RenderedDiffContent:
    text: Text
    prefix_len: int


@dataclass(frozen=True)
class _CharSpan:
    start: int
    end: int


@dataclass(frozen=True)
class _IntralineDiff:
    ratio: float
    old_spans: list[_CharSpan]
    new_spans: list[_CharSpan]


@dataclass(frozen=True)
class _PairCandidate:
    del_idx: int
    add_idx: int
    diff: _IntralineDiff


# ---------------------------------------------------------------------------
# Public Snapshot Diff renderer (caller-first)
# ---------------------------------------------------------------------------


def render_snapshot_diff(diff: str, *, width: int) -> list[Text]:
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
        elif entry.kind == "ctx":
            rendered = _render_diff_aria_content(entry.raw)
            result.append(
                _assemble_diff_line(
                    gutter="   ",
                    gutter_style=S_GUTTER_CTX,
                    content=rendered.text,
                    width=width,
                    dim=True,
                )
            )
            i += 1
        elif entry.kind in ("del", "add"):
            i = _append_change_block(entries, i, width=width, out=result)
        else:
            result.append(Text(entry.raw, style=S_INLINE_TEXT))
            i += 1

    logger.debug("Rendered Snapshot Diff (%d lines, width=%d)", len(result), width)
    return result


# ---------------------------------------------------------------------------
# Change-block pairing & intra-line emphasis
# ---------------------------------------------------------------------------


def _append_change_block(
    entries: list[_DiffEntry], start: int, *, width: int, out: list[Text]
) -> int:
    """Consume a contiguous ``-`` and/or ``+`` block, pairing similar lines."""
    i = start
    n = len(entries)

    del_start = i
    while i < n and entries[i].kind == "del":
        i += 1
    del_rendered = [_render_diff_aria_content(e.raw) for e in entries[del_start:i]]

    add_start = i
    while i < n and entries[i].kind == "add":
        i += 1
    add_rendered = [_render_diff_aria_content(e.raw) for e in entries[add_start:i]]

    del_emph: list[list[_CharSpan]] = [[] for _ in del_rendered]
    add_emph: list[list[_CharSpan]] = [[] for _ in add_rendered]
    if del_rendered and add_rendered:
        _pair_intraline_emphasis(del_rendered, add_rendered, del_emph, add_emph)

    for rendered, spans in zip(del_rendered, del_emph, strict=True):
        out.append(
            _assemble_diff_line(
                gutter=" - ",
                gutter_style=S_GUTTER_DEL,
                content=rendered.text,
                width=width,
                line_bg=S_LINE_DEL_BG,
                emph_bg=S_EMPH_DEL_BG,
                emph_spans=spans,
            )
        )

    for rendered, spans in zip(add_rendered, add_emph, strict=True):
        out.append(
            _assemble_diff_line(
                gutter=" + ",
                gutter_style=S_GUTTER_ADD,
                content=rendered.text,
                width=width,
                line_bg=S_LINE_ADD_BG,
                emph_bg=S_EMPH_ADD_BG,
                emph_spans=spans,
            )
        )

    return i


def _pair_intraline_emphasis(
    del_rendered: list[_RenderedDiffContent],
    add_rendered: list[_RenderedDiffContent],
    del_emph: list[list[_CharSpan]],
    add_emph: list[list[_CharSpan]],
) -> None:
    """Greedily pair ``-`` and ``+`` lines by highest body similarity."""
    candidates: list[_PairCandidate] = []
    for d_idx, d_item in enumerate(del_rendered):
        for a_idx, a_item in enumerate(add_rendered):
            intra = _compute_intraline_diff(d_item, a_item)
            if intra is not None:
                candidates.append(
                    _PairCandidate(del_idx=d_idx, add_idx=a_idx, diff=intra)
                )

    candidates.sort(key=lambda c: c.diff.ratio, reverse=True)
    used_del: set[int] = set()
    used_add: set[int] = set()

    for cand in candidates:
        if cand.del_idx in used_del or cand.add_idx in used_add:
            continue
        used_del.add(cand.del_idx)
        used_add.add(cand.add_idx)
        del_emph[cand.del_idx] = cand.diff.old_spans
        add_emph[cand.add_idx] = cand.diff.new_spans


def _compute_intraline_diff(
    old_item: _RenderedDiffContent, new_item: _RenderedDiffContent
) -> _IntralineDiff | None:
    """Compute changed spans on the ARIA bodies of two diff lines."""
    old_matches = list(
        _DIFF_TOKEN_RE.finditer(old_item.text.plain[old_item.prefix_len :])
    )
    new_matches = list(
        _DIFF_TOKEN_RE.finditer(new_item.text.plain[new_item.prefix_len :])
    )

    matcher = difflib.SequenceMatcher(
        a=[m.group(0) for m in old_matches],
        b=[m.group(0) for m in new_matches],
        autojunk=False,
    )
    ratio = matcher.ratio()
    if ratio < _INTRA_LINE_SIMILARITY_THRESHOLD:
        return None

    old_spans: list[_CharSpan] = []
    new_spans: list[_CharSpan] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 < i2:
            old_spans.append(
                _CharSpan(
                    start=old_item.prefix_len + old_matches[i1].start(),
                    end=old_item.prefix_len + old_matches[i2 - 1].end(),
                )
            )
        if j1 < j2:
            new_spans.append(
                _CharSpan(
                    start=new_item.prefix_len + new_matches[j1].start(),
                    end=new_item.prefix_len + new_matches[j2 - 1].end(),
                )
            )

    return _IntralineDiff(ratio=ratio, old_spans=old_spans, new_spans=new_spans)


# ---------------------------------------------------------------------------
# Line & hunk assembly helpers
# ---------------------------------------------------------------------------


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


def _render_diff_aria_content(raw_after_prefix: str) -> _RenderedDiffContent:
    """Render the ARIA content of one diff line with indent rails and bullet."""
    m = INDENT_LINE_RE.match(raw_after_prefix)
    if not m:
        return _RenderedDiffContent(
            text=Text(raw_after_prefix, style=S_INLINE_TEXT), prefix_len=0
        )

    depth = len(m.group("indent")) // 2
    content = Text()
    if depth:
        push(content, "│ " * depth, S_TREE_RAIL)

    rendered = render_aria_body(m.group("body"), allow_pill_bg=False)
    push(
        content,
        "· " if rendered.is_meta else "• ",
        S_DIFF_SUB_BULLET if rendered.is_meta else S_DIFF_BULLET,
    )
    prefix_len = len(content.plain)
    push_text(content, rendered.text)
    return _RenderedDiffContent(text=content, prefix_len=prefix_len)


def _render_hunk_header(raw: str, width: int) -> Text:
    line = Text()
    m = _HUNK_HEADER_RE.match(raw)
    if m:
        push(line, " ", S_HUNK_BG)
        push(line, m.group("open"), S_HUNK_MARK + S_HUNK_BG)
        push(line, " ", S_HUNK_BG)
        push(line, m.group("old"), S_HUNK_OLD + S_HUNK_BG)
        push(line, " ", S_HUNK_BG)
        push(line, m.group("new"), S_HUNK_NEW + S_HUNK_BG)
        push(line, " ", S_HUNK_BG)
        push(line, m.group("close"), S_HUNK_MARK + S_HUNK_BG)
        if tail := m.group("tail"):
            push(line, tail, S_HUNK_TAIL + S_HUNK_BG)
    else:
        push(line, f" {raw}", S_HUNK_MARK + S_HUNK_BG)
    _pad_to_width(line, width, S_HUNK_BG)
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
        content.stylize(S_CTX_DIM)
    if line_bg is not None:
        content.stylize(line_bg)
    if emph_bg is not None:
        for span in emph_spans:
            content.stylize(emph_bg, span.start, span.end)

    line = Text()
    push(line, gutter, gutter_style)
    push(line, " ", line_bg if line_bg is not None else Style())
    push_text(line, content)

    if line_bg is not None:
        _pad_to_width(line, width, line_bg)
    return line


def _pad_to_width(line: Text, width: int, bg_style: Style) -> None:
    """Pad a diff line (including wrapped continuation rows) to terminal ``width``."""
    if width <= 0:
        return
    remainder = line.cell_len % width
    pad = width if line.cell_len == 0 else (width - remainder if remainder else 0)
    if pad > 0:
        push(line, " " * pad, bg_style)
