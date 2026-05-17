#!/usr/bin/env python3
"""Analyze KIMI_BENCHMARK_CONTEXT_JSONL (subject-context.jsonl) for thinking / reasoning gaps.

Moonshot-style error:
  ``reasoning_content`` in thinking mode must be passed back to the API
often means the next request has ``thinking`` / ``reasoning_effort`` enabled but an
``assistant`` message in ``messages`` is missing the paired ``reasoning_content`` field
when serialized (e.g. ``ThinkPart`` dropped, or ``reasoning_key`` disabled in config).

Usage:
  uv run python scripts/analyze_benchmark_reasoning_snapshots.py \\
    benchmarks/some-run/.kimi-benchmark/subject-context.jsonl

  uv run python scripts/analyze_benchmark_reasoning_snapshots.py \\
    benchmarks/some-run   # resolves .../.kimi-benchmark/subject-context.jsonl if present
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _resolve_path(p: Path) -> Path | None:
    if p.is_file():
        return p
    candidate = p / ".kimi-benchmark" / "subject-context.jsonl"
    if candidate.is_file():
        return candidate
    return None


def _content_parts(msg: dict[str, Any]) -> list[dict[str, Any]]:
    raw = msg.get("content")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [{"type": "text", "text": raw}]
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    return []


def _assistant_flags(msg: dict[str, Any]) -> dict[str, Any]:
    parts = _content_parts(msg)
    types = [p.get("type") for p in parts]
    has_think = any(t == "think" for t in types)
    tool_calls = msg.get("tool_calls")
    n_tools = len(tool_calls) if isinstance(tool_calls, list) else 0
    return {
        "has_think_part": has_think,
        "content_types": types,
        "n_tool_calls": n_tools,
        "has_reasoning_content_key": "reasoning_content" in msg,
        "reasoning_content_len": len(str(msg.get("reasoning_content") or "")),
    }


def analyze_messages(messages: list[dict[str, Any]], *, label: str) -> int:
    issues = 0
    print(f"\n=== {label} ({len(messages)} messages) ===")
    for i, m in enumerate(messages):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role != "assistant":
            continue
        fl = _assistant_flags(m)
        # Serialized kosong Message uses content parts, not top-level reasoning_content.
        if (fl["n_tool_calls"] or fl["content_types"]) and (
            not fl["has_think_part"] and not fl["has_reasoning_content_key"]
        ):
            # Assistant with visible payload but no think — may still be OK if thinking off.
            print(
                f"  [i={i}] assistant: tool_calls={fl['n_tool_calls']} "
                f"content_types={fl['content_types']} NO think part / reasoning_content"
            )
            issues += 1
    return issues


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "path",
        type=Path,
        help="subject-context.jsonl or benchmark sandbox root",
    )
    ap.add_argument(
        "--last-n",
        type=int,
        default=3,
        help="Analyze last N context_snapshot records (default: 3)",
    )
    args = ap.parse_args()
    path = _resolve_path(args.path.expanduser().resolve())
    if path is None:
        print(f"No file found: {args.path} (or missing .kimi-benchmark/subject-context.jsonl)")
        return 2
    print(f"Reading: {path}")
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    snapshots: list[tuple[int, list[dict[str, Any]]]] = []
    for lineno, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get("type") != "context_snapshot":
            continue
        msgs = rec.get("messages")
        if isinstance(msgs, list):
            snapshots.append((lineno, msgs))
    if not snapshots:
        print("No context_snapshot records found (KIMI_BENCHMARK_CONTEXT_JSONL may be empty).")
        return 1
    tail = snapshots[-args.last_n :]
    total_issues = 0
    for lineno, msgs in tail:
        total_issues += analyze_messages(msgs, label=f"snapshot line {lineno}")
    print(
        "\nNote: assistants without ``think`` parts are not always wrong "
        "(thinking may be off). With benchmark default BENCHMARK_RUN_REASONING_EFFORT=high "
        "and BENCHMARK_THINKING_MODE=deepseek, the live API request still sends "
        "thinking enabled; then missing reasoning_content / ThinkPart causes 400."
    )
    print(f"\nDone. Flagged assistant rows (heuristic): {total_issues}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
