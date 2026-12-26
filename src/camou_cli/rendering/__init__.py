"""Terminal 24-bit Rich rendering for Snapshots and Snapshot Diffs.

This package owns the client-side presentation of Playwright ARIA Snapshots,
Snapshot Diffs, and their status/footer lines on color-capable terminals. It
decides when color should activate (respecting ``--color``, ``NO_COLOR``,
``FORCE_COLOR``, and TTY detection) and renders each syntactic element with
explicit 24-bit RGB styling while leaving non-TTY and ``--json`` output
untouched.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping

from rich.console import Console

from ..protocol import ResponseData
from ..types import ColorMode
from ._aria import (
    render_snapshot,
    render_snapshot_footer,
    render_snapshot_unchanged,
)
from ._diff import render_snapshot_diff

logger = logging.getLogger(__name__)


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


def print_colored_snapshot(
    resp_data: ResponseData,
    *,
    console: Console | None = None,
) -> None:
    """Render a Snapshot, Snapshot Diff, or unchanged status to a 24-bit Console."""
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

    if resp_data.snapshot is not None:
        lines = render_snapshot(resp_data.snapshot)
        logger.debug("Printing colored Snapshot (%d lines)", len(lines))
        for line in lines:
            out.print(line)
        if resp_data.snapshot_path is not None:
            out.print(render_snapshot_footer(resp_data.snapshot_path))
    elif resp_data.snapshot_diff is not None:
        lines = render_snapshot_diff(resp_data.snapshot_diff, width=out.width)
        logger.debug("Printing colored Snapshot Diff (%d lines)", len(lines))
        for line in lines:
            out.print(line)
        if resp_data.snapshot_path is not None:
            out.print(render_snapshot_footer(resp_data.snapshot_path))
    elif resp_data.snapshot_unchanged:
        logger.debug("Printing colored unchanged Snapshot status")
        out.print(render_snapshot_unchanged(resp_data.snapshot_path))


__all__ = [
    "print_colored_snapshot",
    "render_snapshot",
    "render_snapshot_diff",
    "render_snapshot_footer",
    "render_snapshot_unchanged",
    "should_use_color",
]
