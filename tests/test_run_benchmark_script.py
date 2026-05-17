"""Helpers in ``scripts/run_benchmark.py`` (loaded dynamically; not installed as a package)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest


def _load_run_benchmark_script():
    root = Path(__file__).resolve().parents[1]
    path = root / "scripts" / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location("_run_benchmark_script", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_benchmark_sandbox_prefix_matches_prepare_sandbox_shape() -> None:
    mod = _load_run_benchmark_script()
    p = mod.benchmark_sandbox_prefix(
        project_name="bench",
        model_slug="gpt-4.1",
        reasoning_effort="high",
    )
    assert p == "benchmark-bench-gpt-4.1-high"


def test_find_latest_benchmark_sandbox_picks_newest_state_mtime(tmp_path: Path) -> None:
    mod = _load_run_benchmark_script()
    parent = tmp_path / "runs"
    parent.mkdir()
    old = parent / "benchmark-bench-gpt-4.1-high-2099-01-01T00-00-00+00-00"
    new = parent / "benchmark-bench-gpt-4.1-high-2099-01-02T00-00-00+00-00"
    for p in (old, new):
        bench = p / ".kimi-benchmark"
        bench.mkdir(parents=True)
        (bench / "state.json").write_text('{"version": 1}', encoding="utf-8")
    os.utime(old / ".kimi-benchmark" / "state.json", (100, 100))
    os.utime(new / ".kimi-benchmark" / "state.json", (200, 200))
    got = mod.find_latest_benchmark_sandbox(
        parent,
        project_name="bench",
        model_slug="gpt-4.1",
        reasoning_effort="high",
    )
    assert got == new


def test_find_latest_benchmark_sandbox_returns_none_when_missing(tmp_path: Path) -> None:
    mod = _load_run_benchmark_script()
    parent = tmp_path / "empty"
    parent.mkdir()
    assert (
        mod.find_latest_benchmark_sandbox(
            parent,
            project_name="bench",
            model_slug="gpt-4.1",
            reasoning_effort="high",
        )
        is None
    )


def test_print_report_html_hint_points_to_viewer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_run_benchmark_script()
    sandbox = tmp_path / "benchmark-bench-model-high-run"
    bench = sandbox / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "report.html").write_text("<!doctype html>", encoding="utf-8")

    mod.print_report_html_hint(sandbox, dry_run=False)

    err = capsys.readouterr().err
    assert "Report HTML:" in err
    assert str(bench / "report.html") in err
