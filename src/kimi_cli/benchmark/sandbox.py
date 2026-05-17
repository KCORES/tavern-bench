"""Copy benchmark template into a sandbox directory."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path


def benchmark_dir_time_suffix() -> str:
    """UTC ISO-8601 with spaces and colons replaced by hyphens (filesystem-friendly)."""
    raw = datetime.now(UTC).isoformat(timespec="seconds")
    return raw.replace(" ", "-").replace(":", "-")


def sanitize_segment(raw: str) -> str:
    """Filesystem-safe single path segment."""
    s = raw.strip()
    out: list[str] = []
    for ch in s:
        if ch.isascii() and (ch.isalnum() or ch in "-._"):
            out.append(ch)
        else:
            out.append("-")
    seg = "".join(out).strip("-")[:120]
    return seg or "unknown"


def prepare_sandbox(
    *,
    template_dir: Path,
    dest_parent: Path,
    project_name: str,
    model_slug: str,
    reasoning_effort: str,
) -> Path:
    """Copy ``template_dir`` to ``dest_parent / benchmark-{p}-{m}-{e}-{utc-time}``.

    The trailing segment is UTC ISO time with spaces and colons replaced by hyphens.
    ``shutil.copytree`` has no ignore filter; template ``.git/`` (if present) is preserved.
    """
    ts = benchmark_dir_time_suffix()
    name = "-".join(
        [
            "benchmark",
            sanitize_segment(project_name),
            sanitize_segment(model_slug),
            sanitize_segment(reasoning_effort),
            ts,
        ]
    )
    dest = dest_parent / name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(template_dir, dest, symlinks=False)
    return dest
