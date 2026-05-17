"""Driver LLM temperature defaults for Moonshot vs OpenAI-compatible APIs."""

from __future__ import annotations

import pytest

from kimi_cli.benchmark.config_merge import driver_temperature_from_env, load_driver_config_from_env


def test_driver_temperature_moonshot_host() -> None:
    assert driver_temperature_from_env(
        base_url="https://api.moonshot.cn/v1", provider_type="openai_legacy"
    ) == pytest.approx(1.0)


def test_driver_temperature_kimi_provider() -> None:
    assert driver_temperature_from_env(
        base_url="https://api.openai.com/v1", provider_type="kimi"
    ) == pytest.approx(1.0)


def test_driver_temperature_openai_default() -> None:
    assert driver_temperature_from_env(
        base_url="https://api.openai.com/v1", provider_type="openai_legacy"
    ) == pytest.approx(0.0)


def test_driver_temperature_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_DRIVER_TEMPERATURE", "0.2")
    assert driver_temperature_from_env(
        base_url="https://api.moonshot.cn/v1", provider_type="openai_legacy"
    ) == pytest.approx(0.2)


def test_load_driver_config_moonshot_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BENCHMARK_DRIVER_API_KEY", "sk-test")
    monkeypatch.setenv("BENCHMARK_DRIVER_BASE_URL", "https://api.moonshot.cn/v1")
    monkeypatch.setenv("BENCHMARK_DRIVER_PROVIDER_TYPE", "openai_legacy")
    cfg = load_driver_config_from_env()
    assert cfg is not None
    assert cfg.temperature == pytest.approx(1.0)
