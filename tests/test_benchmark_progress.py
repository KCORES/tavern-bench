"""Progress lines for benchmark validate / reports (stderr visibility)."""

from __future__ import annotations

from kimi_cli.benchmark.progress import emit_benchmark_progress


def test_emit_benchmark_progress_writes_to_stderr_without_redirector(capsys) -> None:
    emit_benchmark_progress("unit-test progress ping")
    err = capsys.readouterr().err
    assert "[benchmark]" in err
    assert "unit-test progress ping" in err
