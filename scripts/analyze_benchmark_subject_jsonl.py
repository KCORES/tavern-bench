#!/usr/bin/env python3
"""Summarize ``.kimi-benchmark/subject-context.jsonl`` for benchmark post-mortem.

Reads line-by-line (handles large snapshots), prints role counts per snapshot and
whether the run likely hit ``BenchmarkStepLimitExceeded`` vs a normal turn end.

Usage::

    python scripts/analyze_benchmark_subject_jsonl.py path/to/.kimi-benchmark/subject-context.jsonl
    python scripts/analyze_benchmark_subject_jsonl.py path/to/sandbox-dir
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path


def resolve_jsonl(path: Path) -> Path:
    p = path.resolve()
    if p.is_dir():
        cand = p / ".kimi-benchmark" / "subject-context.jsonl"
        if cand.is_file():
            return cand
        raise SystemExit(f"No subject-context.jsonl under: {p}")
    if p.is_file():
        return p
    raise SystemExit(f"Not a file or directory: {p}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        type=Path,
        help="Path to subject-context.jsonl or sandbox root containing .kimi-benchmark/",
    )
    parser.add_argument(
        "--max-preview-chars",
        type=int,
        default=120,
        help="Max chars of last assistant text snippet per line (default: 120).",
    )
    args = parser.parse_args()

    jsonl = resolve_jsonl(args.path)
    print(f"File: {jsonl}", file=sys.stderr)
    print(f"Size_bytes: {jsonl.stat().st_size}", file=sys.stderr)

    rows: list[tuple[int, str, int, Counter[str], str]] = []
    with jsonl.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                print(f"LINE {line_no}: JSON decode error: {e}", file=sys.stderr)
                return 1
            typ = obj.get("type", "?")
            messages = obj.get("messages") or []
            if not isinstance(messages, list):
                messages = []
            roles = Counter()
            last_assistant_text = ""
            for m in messages:
                if not isinstance(m, dict):
                    continue
                r = m.get("role")
                if isinstance(r, str):
                    roles[r] += 1
                if r == "assistant":
                    parts = m.get("content")
                    if isinstance(parts, list):
                        texts: list[str] = []
                        for p in parts:
                            if isinstance(p, dict) and p.get("type") == "text":
                                t = p.get("text")
                                if isinstance(t, str):
                                    texts.append(t)
                        last_assistant_text = "".join(texts)
                    elif isinstance(parts, str):
                        last_assistant_text = parts
            snippet = last_assistant_text.replace("\n", "\\n")[: args.max_preview_chars]
            rows.append((line_no, typ, len(messages), roles, snippet))

    print("line_no\ttype\tn_msgs\troles\tlast_assistant_snippet")
    for line_no, typ, n_msgs, roles, snip in rows:
        roles_s = ",".join(f"{k}:{v}" for k, v in sorted(roles.items()))
        print(f"{line_no}\t{typ}\t{n_msgs}\t{roles_s}\t{snip!r}")

    # Heuristic conclusion
    print("\n--- interpretation ---", file=sys.stderr)
    if not rows:
        print("No JSONL records.", file=sys.stderr)
        return 0

    last_roles = rows[-1][3]
    n_assistant = last_roles.get("assistant", 0)
    state_path = jsonl.parent / "state.json"
    report_path = jsonl.parent / "report.json"
    max_steps: int | None = None
    reported_http: int | None = None
    if state_path.is_file():
        try:
            st = json.loads(state_path.read_text(encoding="utf-8"))
            max_steps = int(st.get("max_subject_steps", 0)) or None
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    if report_path.is_file():
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            m = rep.get("metrics") or {}
            reported_http = int(m.get("subject_http_steps", 0))
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    print(f"Snapshots/lines parsed: {len(rows)}", file=sys.stderr)
    print(f"Final snapshot assistant messages: {n_assistant}", file=sys.stderr)
    if max_steps is not None:
        print(f"state.json max_subject_steps: {max_steps}", file=sys.stderr)
    if reported_http is not None:
        print(f"report.json subject_http_steps: {reported_http}", file=sys.stderr)

    if max_steps is not None and reported_http is not None and reported_http >= max_steps:
        print(
            "\nConclusion: subject_http_steps >= max_subject_steps → the counting "
            "wrapper hit the cap on the *next* LLM.generate (BenchmarkStepLimitExceeded). "
            "This is the benchmark HTTP budget, not the driver model deciding stop.",
            file=sys.stderr,
        )
    else:
        print(
            "\nConclusion: step-cap heuristic inconclusive from report/state; "
            "check report.json manually.",
            file=sys.stderr,
        )

    print(
        "\nNote: Kimi benchmark v1 ``after_soul_turn_benchmark_hook`` is a no-op; "
        "driver verdict / tool-call termination is not wired yet.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
