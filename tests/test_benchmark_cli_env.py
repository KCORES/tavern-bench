"""CLI → os.environ benchmark overrides."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kimi_cli.benchmark.cli_env import apply_benchmark_cli_flags_to_environ


@pytest.fixture
def clean_kimi_benchmark_env(monkeypatch: pytest.MonkeyPatch):
    for k in ("KIMI_BENCHMARK_MODE", "KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "KIMI_BENCHMARK_CONTEXT_JSONL"):
        monkeypatch.delenv(k, raising=False)


def test_flags_set_env(clean_kimi_benchmark_env: None, tmp_path: Path) -> None:
    p = tmp_path / "ctx.jsonl"
    apply_benchmark_cli_flags_to_environ(
        enable_benchmark=True,
        max_subject_steps=42,
        context_jsonl=p,
    )
    assert os.environ["KIMI_BENCHMARK_MODE"] == "1"
    assert os.environ["KIMI_BENCHMARK_MAX_SUBJECT_STEPS"] == "42"
    assert os.environ["KIMI_BENCHMARK_CONTEXT_JSONL"] == str(p.resolve())


def test_partial_only_steps(clean_kimi_benchmark_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIMI_BENCHMARK_MODE", "1")
    apply_benchmark_cli_flags_to_environ(
        enable_benchmark=False,
        max_subject_steps=7,
        context_jsonl=None,
    )
    assert os.environ["KIMI_BENCHMARK_MODE"] == "1"
    assert os.environ["KIMI_BENCHMARK_MAX_SUBJECT_STEPS"] == "7"
