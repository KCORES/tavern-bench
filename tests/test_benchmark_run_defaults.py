"""Defaults for ``kimi benchmark run`` directory naming from env."""

from __future__ import annotations

import pytest

from kimi_cli.benchmark.config_merge import (
    align_loop_control_with_benchmark_subject_steps,
    benchmark_run_model_slug,
    benchmark_run_project_name,
    benchmark_run_reasoning_effort,
    benchmark_run_thinking_mode,
    max_subject_steps_from_env,
    subject_max_retries_from_env,
    subject_retry_interval_s_from_env,
)
from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.config import load_config_from_string

_KEYS = (
    "BENCHMARK_RUN_PROJECT_NAME",
    "BENCHMARK_SUBJECT_MODEL",
    "BENCHMARK_RUN_MODEL_SLUG",
    "BENCHMARK_RUN_REASONING_EFFORT",
    "BENCHMARK_THINKING_MODE",
    "BENCHMARK_MAX_SUBJECT_STEPS",
    "KIMI_BENCHMARK_MAX_SUBJECT_STEPS",
    "KIMI_BENCHMARK_SUBJECT_MAX_RETRIES",
    "BENCHMARK_SUBJECT_MAX_RETRIES",
    "KIMI_BENCHMARK_SUBJECT_RETRY_INTERVAL_S",
    "BENCHMARK_SUBJECT_RETRY_INTERVAL_S",
)


@pytest.fixture(autouse=True)
def clear_benchmark_run_env(monkeypatch: pytest.MonkeyPatch):
    for k in _KEYS:
        monkeypatch.delenv(k, raising=False)


def test_project_name_cli_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_RUN_PROJECT_NAME", "fromenv")
    assert benchmark_run_project_name("cli") == "cli"


def test_project_name_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_RUN_PROJECT_NAME", "myproj")
    assert benchmark_run_project_name(None) == "myproj"


def test_project_name_default() -> None:
    assert benchmark_run_project_name(None) == "bench"


def test_model_slug_subject_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_SUBJECT_MODEL", "moonshot-v1-8k")
    monkeypatch.setenv("BENCHMARK_RUN_MODEL_SLUG", "ignored")
    assert benchmark_run_model_slug(None) == "moonshot-v1-8k"


def test_model_slug_run_slug_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_RUN_MODEL_SLUG", "gpt-4o")
    assert benchmark_run_model_slug(None) == "gpt-4o"


def test_model_slug_cli_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_SUBJECT_MODEL", "a")
    assert benchmark_run_model_slug("b") == "b"


def test_reasoning_effort_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_RUN_REASONING_EFFORT", "low")
    assert benchmark_run_reasoning_effort(None) == "low"


def test_thinking_mode_default() -> None:
    assert benchmark_run_thinking_mode(None) == "openai"


def test_thinking_mode_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_THINKING_MODE", "deepseek")
    assert benchmark_run_thinking_mode(None) == "deepseek"


def test_thinking_mode_glm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_THINKING_MODE", "glm")
    assert benchmark_run_thinking_mode(None) == "glm"


def test_benchmark_run_meta_accepts_glm(tmp_path) -> None:
    meta = BenchmarkRunMeta(
        sandbox_root=tmp_path,
        template_name="template",
        model_slug="glm-5.1",
        reasoning_effort="high",
        thinking_mode="glm",
    )
    assert meta.thinking_mode == "glm"


def test_thinking_mode_cli_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_THINKING_MODE", "deepseek")
    assert benchmark_run_thinking_mode("openai") == "openai"


def test_subject_retry_defaults() -> None:
    assert subject_max_retries_from_env() == 3
    assert subject_retry_interval_s_from_env() == 60.0


def test_subject_retry_env_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_SUBJECT_MAX_RETRIES", "5")
    monkeypatch.setenv("BENCHMARK_SUBJECT_RETRY_INTERVAL_S", "12.5")
    assert subject_max_retries_from_env() == 5
    assert subject_retry_interval_s_from_env() == 12.5


def test_subject_retry_kimi_env_alias_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIMI_BENCHMARK_SUBJECT_MAX_RETRIES", "2")
    monkeypatch.setenv("BENCHMARK_SUBJECT_MAX_RETRIES", "5")
    monkeypatch.setenv("KIMI_BENCHMARK_SUBJECT_RETRY_INTERVAL_S", "30")
    monkeypatch.setenv("BENCHMARK_SUBJECT_RETRY_INTERVAL_S", "12.5")
    assert subject_max_retries_from_env() == 2
    assert subject_retry_interval_s_from_env() == 30.0


def test_max_subject_steps_benchmark_env_over_kimi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_MAX_SUBJECT_STEPS", "200")
    monkeypatch.setenv("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "50")
    assert max_subject_steps_from_env(None) == 200


def test_max_subject_steps_kimi_when_no_benchmark(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BENCHMARK_MAX_SUBJECT_STEPS", raising=False)
    monkeypatch.setenv("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "77")
    assert max_subject_steps_from_env(None) == 77


def test_max_subject_steps_benchmark_env_over_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_MAX_SUBJECT_STEPS", "200")
    assert max_subject_steps_from_env(10) == 200


def test_max_subject_steps_cli_when_no_benchmark_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BENCHMARK_MAX_SUBJECT_STEPS", raising=False)
    monkeypatch.delenv("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", raising=False)
    assert max_subject_steps_from_env(15) == 15


def test_max_subject_steps_default() -> None:
    assert max_subject_steps_from_env(None) == 100


def test_align_loop_control_raises_per_subject_cap() -> None:
    cfg = load_config_from_string(
        'default_model = "m"\n'
        "[models.m]\n"
        'provider = "p"\n'
        "model = \"x\"\n"
        "max_context_size = 1000\n"
        "[providers.p]\n"
        'type = "openai_legacy"\n'
        "base_url = \"http://localhost\"\n"
        'api_key = "sk-test"\n'
        "[loop_control]\n"
        "max_steps_per_turn = 100\n"
    )
    align_loop_control_with_benchmark_subject_steps(cfg, 200)
    assert cfg.loop_control.max_steps_per_turn == 200


def test_align_loop_control_keeps_higher_existing() -> None:
    cfg = load_config_from_string(
        'default_model = "m"\n'
        "[models.m]\n"
        'provider = "p"\n'
        "model = \"x\"\n"
        "max_context_size = 1000\n"
        "[providers.p]\n"
        'type = "openai_legacy"\n'
        "base_url = \"http://localhost\"\n"
        'api_key = "sk-test"\n'
        "[loop_control]\n"
        "max_steps_per_turn = 500\n"
    )
    align_loop_control_with_benchmark_subject_steps(cfg, 200)
    assert cfg.loop_control.max_steps_per_turn == 500
