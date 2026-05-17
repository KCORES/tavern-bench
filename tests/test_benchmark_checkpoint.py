from __future__ import annotations

from pathlib import Path

from kimi_cli.benchmark.checkpoint import append_context_snapshot, read_valid_jsonl_prefix


def test_jsonl_corrupt_line_recovery(tmp_path: Path) -> None:
    p = tmp_path / "ctx.jsonl"
    append_context_snapshot(p, [{"role": "user", "content": [{"type": "text", "text": "a"}]}])
    append_context_snapshot(p, [{"role": "assistant", "content": [{"type": "text", "text": "b"}]}])
    p.write_text(
        p.read_text(encoding="utf-8") + "NOT JSON\n{\"ok\": true}\n",
        encoding="utf-8",
    )
    records, last_good = read_valid_jsonl_prefix(p)
    assert len(records) == 2
    assert last_good == 1
