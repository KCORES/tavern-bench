"""Benchmark report.html asset is bundled and readable."""

from __future__ import annotations

from importlib.resources import files


def test_benchmark_report_html_asset_exists() -> None:
    path = files("kimi_cli.benchmark").joinpath("assets", "report.html")
    raw = path.read_bytes().decode("utf-8")
    assert "fetch" in raw and "report.json" in raw
    assert "KCORES" in raw
    assert "Sarasa Fixed SC" in raw
    assert "missing_review_ids" in raw or "buildAggregateIncompleteTiles" in raw
    assert "per_file_all" in raw
    assert "按文件（全部改动）" in raw
    assert "changed_paths_all" in raw
