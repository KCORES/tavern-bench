"""JSONL context snapshots for benchmark resume (line-level flush + corrupt-line recovery)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from kimi_cli.utils.logging import logger


def append_context_snapshot(path: Path, messages: list[dict[str, Any]]) -> None:
    """Append one JSON line and fsync (``messages`` should be JSON-serializable dicts)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"type": "context_snapshot", "messages": messages}, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def read_valid_jsonl_prefix(path: Path) -> tuple[list[dict[str, Any]], int]:
    """Return parsed records for all lines until the first invalid JSON line (exclusive).

    Returns:
        (records, last_good_line_index) where ``last_good_line_index`` is 0-based line index
        of the last successfully parsed line, or ``-1`` if no valid line.
    """
    if not path.is_file():
        return [], -1
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    out: list[dict[str, Any]] = []
    last_good = -1
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
            last_good = i
        except json.JSONDecodeError:
            logger.warning(
                "Benchmark JSONL corrupt at line {line}; recovering through previous line",
                line=i + 1,
            )
            break
    return out, last_good


def truncate_after_last_good_line(path: Path, last_good_line_index: int) -> None:
    """Rewrite file keeping lines ``0..last_good_line_index`` inclusive."""
    if last_good_line_index < 0:
        path.write_text("", encoding="utf-8")
        return
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = lines[: last_good_line_index + 1]
    path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
