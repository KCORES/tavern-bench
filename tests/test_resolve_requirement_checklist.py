"""Resolve canonical requirement-checklist.md (validate bundle vs sandbox)."""

from __future__ import annotations

import json
from pathlib import Path

from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.benchmark.validate_runner import resolve_requirement_checklist_path


def test_resolve_prefers_validate_bundle_when_state_present(tmp_path: Path) -> None:
    bundle = tmp_path / "hello-world-validate"
    (bundle / "DOCUMENTS").mkdir(parents=True)
    canonical = bundle / "DOCUMENTS" / "requirement-checklist.md"
    canonical.write_text("**HW-BF-01**\n", encoding="utf-8")

    (tmp_path / "DOCUMENTS").mkdir()
    (tmp_path / "DOCUMENTS" / "requirement-checklist.md").write_text("stub no ids", encoding="utf-8")

    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir()
    meta = BenchmarkRunMeta(
        sandbox_root=tmp_path,
        template_name="hello-world",
        model_slug="m",
        reasoning_effort="high",
        validate_bundle=bundle,
    )
    (bench / "state.json").write_text(meta.model_dump_json(), encoding="utf-8")

    got = resolve_requirement_checklist_path(tmp_path)
    assert got == canonical


def test_resolve_falls_back_to_sandbox_without_state(tmp_path: Path) -> None:
    (tmp_path / "DOCUMENTS").mkdir()
    p = tmp_path / "DOCUMENTS" / "requirement-checklist.md"
    p.write_text("**HW-BF-02**\n", encoding="utf-8")
    assert resolve_requirement_checklist_path(tmp_path) == p


def test_resolve_none_when_missing(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir()
    (bench / "state.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert resolve_requirement_checklist_path(tmp_path) is None
