#!/usr/bin/env python3
"""Measure checklist driver prompt sizes for a benchmark sandbox (no API calls)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Measure per-file system+user character counts for checklist driver calls."
    )
    parser.add_argument(
        "sandbox",
        type=Path,
        help="Path to benchmark run sandbox directory (contains DOCUMENTS/, src/, etc.)",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON only")
    args = parser.parse_args()
    sandbox = args.sandbox.resolve()
    if not sandbox.is_dir():
        print(f"not a directory: {sandbox}", file=sys.stderr)
        return 2

    from kimi_cli.benchmark.checklist_review import measure_checklist_driver_prompt_sizes

    out = measure_checklist_driver_prompt_sizes(sandbox=sandbox)
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    print(f"status: {out.get('status')}")
    if out.get("status") != "ok":
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 1 if out.get("status") == "missing_checklist" else 0

    print(f"sandbox: {out['sandbox']}")
    print(f"diff_status: {out.get('diff_status')}  review_paths_source: {out.get('review_paths_source')}")
    print(
        f"checklist_raw_chars: {out['checklist_raw_chars']}  "
        f"truncated: {out['checklist_truncated']}  max_cl_chars: {out['max_cl_chars']}"
    )
    print(
        f"candidates: {out['candidates_count']}  reviewable: {out['reviewable_files']}  "
        f"expected_ids: {out['expected_ids_count']}"
    )
    print(
        f"max_user_chars (single request): {out['max_user_chars']}  "
        f"max_total_chars (single request): {out['max_total_chars_per_request']}"
    )
    print(f"sum_total_chars (all requests): {out['sum_total_chars_all_requests']}")
    print("--- per file (sorted by total_chars desc) ---")
    rows = [r for r in out["rows"] if not r.get("skipped")]
    rows.sort(key=lambda r: int(r["total_chars"]), reverse=True)
    for r in rows:
        print(
            f"{r['path']}: total={r['total_chars']} user={r['user_chars']} "
            f"system={r['system_chars']} excerpt_after_cap={r['excerpt_chars_after_cap']} "
            f"~tok/4={r['approx_tokens_chars_div_4']}"
        )
    skipped = [r for r in out["rows"] if r.get("skipped")]
    for r in skipped:
        print(f"{r['path']}: SKIPPED {r.get('reason')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
