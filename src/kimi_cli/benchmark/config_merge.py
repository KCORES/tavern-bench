"""Merge benchmark subject config from env; CLI flags applied last by caller."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import SecretStr

from kimi_cli.benchmark.types import DriverLLMConfig
from kimi_cli.config import Config, LLMModel, LLMProvider
from kimi_cli.utils.logging import logger

_BENCH_PROVIDER_ID = "benchmark_subject"
_BENCH_MODEL_KEY = "benchmark_subject"


def _env_str(name: str) -> str | None:
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else None


def benchmark_run_project_name(cli_value: str | None) -> str:
    """Sandbox ``-p``: CLI, else env ``BENCHMARK_RUN_PROJECT_NAME``, else ``bench``."""
    v = (cli_value or "").strip()
    if v:
        return v
    return _env_str("BENCHMARK_RUN_PROJECT_NAME") or "bench"


def benchmark_run_model_slug(cli_value: str | None) -> str:
    """Sandbox ``-m``: CLI, else subject model env, run slug env, then default slug."""
    v = (cli_value or "").strip()
    if v:
        return v
    return (
        _env_str("BENCHMARK_SUBJECT_MODEL")
        or _env_str("BENCHMARK_RUN_MODEL_SLUG")
        or "gpt-4.1"
    )


def benchmark_run_reasoning_effort(cli_value: str | None) -> str:
    """Sandbox ``-e``: CLI, else env ``BENCHMARK_RUN_REASONING_EFFORT``, else ``high``."""
    v = (cli_value or "").strip()
    if v:
        return v
    return _env_str("BENCHMARK_RUN_REASONING_EFFORT") or "high"


def benchmark_run_thinking_mode(cli_value: str | None) -> Literal["openai", "deepseek", "glm"]:
    """Sandbox ``--thinking-mode``: CLI, else env ``BENCHMARK_THINKING_MODE``, else ``openai``.

    ``openai``: map effort via kosong ``with_thinking`` only (standard ``reasoning_effort``).

    ``deepseek``: same effort mapping plus OpenAI-format ``extra_body["thinking"]["type"]``
    (enabled/disabled) for DeepSeek ``/chat/completions`` thinking mode.

    ``glm``: send only OpenAI-compatible ``extra_body["thinking"]["type"]`` for GLM APIs.
    """
    v = (cli_value or "").strip().lower()
    if not v:
        v = (_env_str("BENCHMARK_THINKING_MODE") or "openai").strip().lower()
    if v in ("openai", "deepseek", "glm"):
        return v  # type: ignore[return-value]
    logger.warning("Invalid BENCHMARK_THINKING_MODE={t!r}, using openai", t=v)
    return "openai"


def apply_benchmark_subject_from_env(config: Config) -> bool:
    """If ``BENCHMARK_SUBJECT_API_KEY`` is set, inject provider+model and set default model.

    Returns:
        True if benchmark subject overlay was applied.
    """
    api_key = _env_str("BENCHMARK_SUBJECT_API_KEY")
    if not api_key:
        return False
    model_name = _env_str("BENCHMARK_SUBJECT_MODEL") or "gpt-4.1"
    base_url = _env_str("BENCHMARK_SUBJECT_BASE_URL") or "https://api.openai.com/v1"
    ptype = _env_str("BENCHMARK_SUBJECT_PROVIDER_TYPE") or "openai_legacy"
    if ptype not in {
        "kimi",
        "openai_legacy",
        "openai_responses",
        "anthropic",
        "google_genai",
        "gemini",
        "vertexai",
    }:
        logger.warning("Invalid BENCHMARK_SUBJECT_PROVIDER_TYPE={t}, using openai_legacy", t=ptype)
        ptype = "openai_legacy"
    max_ctx_s = _env_str("BENCHMARK_SUBJECT_MAX_CONTEXT_SIZE")
    max_ctx = int(max_ctx_s) if max_ctx_s and max_ctx_s.isdigit() else 128_000
    model_key = _env_str("BENCHMARK_SUBJECT_MODEL_ID") or _BENCH_MODEL_KEY

    provider = LLMProvider(
        type=ptype,  # type: ignore[arg-type]
        base_url=base_url,
        api_key=SecretStr(api_key),
    )
    model = LLMModel(
        provider=_BENCH_PROVIDER_ID,
        model=model_name,
        max_context_size=max_ctx,
    )
    config.providers[_BENCH_PROVIDER_ID] = provider
    config.models[model_key] = model
    config.default_model = model_key
    logger.info(
        "Benchmark subject model from .env: key={key} provider={pid} model={m}",
        key=model_key,
        pid=_BENCH_PROVIDER_ID,
        m=model_name,
    )
    return True


def driver_temperature_from_env(*, base_url: str, provider_type: str) -> float:
    """Resolve driver ``temperature`` for ``/chat/completions``.

    Moonshot's API rejects ``temperature: 0`` for some models (``only 1 is allowed``).
    When ``BENCHMARK_DRIVER_TEMPERATURE`` is unset, use ``1.0`` for Moonshot hosts or
    ``kimi`` provider type; otherwise ``0.0`` for deterministic JSON with OpenAI-style APIs.
    """
    override = _env_str("BENCHMARK_DRIVER_TEMPERATURE")
    if override is not None:
        try:
            return float(override)
        except ValueError:
            logger.warning(
                "Invalid BENCHMARK_DRIVER_TEMPERATURE={v!r}, using default for this base_url",
                v=override,
            )
    u = (base_url or "").lower()
    if "moonshot" in u or provider_type == "kimi":
        return 1.0
    return 0.0


def load_driver_config_from_env() -> DriverLLMConfig | None:
    """Return driver LLM config if ``BENCHMARK_DRIVER_API_KEY`` is set."""
    api_key = _env_str("BENCHMARK_DRIVER_API_KEY")
    if not api_key:
        return None
    model = _env_str("BENCHMARK_DRIVER_MODEL") or "gpt-4.1-mini"
    base_url = _env_str("BENCHMARK_DRIVER_BASE_URL") or "https://api.openai.com/v1"
    ptype = _env_str("BENCHMARK_DRIVER_PROVIDER_TYPE") or "openai_legacy"
    if ptype not in {
        "kimi",
        "openai_legacy",
        "openai_responses",
        "anthropic",
        "google_genai",
        "gemini",
        "vertexai",
    }:
        ptype = "openai_legacy"
    timeout_s = float(_env_str("BENCHMARK_DRIVER_TIMEOUT_S") or "120")
    max_retries = int(_env_str("BENCHMARK_DRIVER_MAX_RETRIES") or "3")
    backoff = int(_env_str("BENCHMARK_DRIVER_RETRY_BACKOFF_MS") or "500")
    max_ctx = int(_env_str("BENCHMARK_DRIVER_MAX_CONTEXT_SIZE") or "32000")
    user_agent = _env_str("BENCHMARK_DRIVER_USER_AGENT")
    temperature = driver_temperature_from_env(base_url=base_url, provider_type=ptype)
    return DriverLLMConfig(
        provider_type=ptype,  # type: ignore[arg-type]
        base_url=base_url,
        api_key=SecretStr(api_key),
        model=model,
        max_context_size=max_ctx,
        timeout_s=timeout_s,
        max_retries=max_retries,
        retry_backoff_ms=backoff,
        temperature=temperature,
        user_agent=user_agent,
    )


def max_subject_steps_from_env(cli_override: int | None = None) -> int:
    """Resolve max subject HTTP steps for benchmark mode.

    Priority (highest first):

    1. ``BENCHMARK_MAX_SUBJECT_STEPS`` — user-facing ``.env`` value.
    2. ``KIMI_BENCHMARK_MAX_SUBJECT_STEPS`` — harness / manual injection.
    3. ``cli_override`` (e.g. ``--max-steps`` on ``kimi benchmark run``).
    4. Default ``100``.
    """
    for key in ("BENCHMARK_MAX_SUBJECT_STEPS", "KIMI_BENCHMARK_MAX_SUBJECT_STEPS"):
        v = _env_str(key)
        if v and v.isdigit():
            return max(1, int(v))
    if cli_override is not None:
        return max(1, cli_override)
    return 100


def align_loop_control_with_benchmark_subject_steps(config: Config, max_subject_steps: int) -> None:
    """Raise ``loop_control.max_steps_per_turn`` so the inner loop cap is not below the HTTP cap."""
    cap = max(1, max_subject_steps)
    if config.loop_control.max_steps_per_turn < cap:
        config.loop_control.max_steps_per_turn = cap


def subject_max_retries_from_env() -> int:
    """Subject LLM runtime retries in benchmark mode.

    ``BENCHMARK_SUBJECT_MAX_RETRIES`` mirrors the driver setting's semantics: it counts
    retries after the initial attempt. Default is 3 retries.
    """
    for key in ("KIMI_BENCHMARK_SUBJECT_MAX_RETRIES", "BENCHMARK_SUBJECT_MAX_RETRIES"):
        v = _env_str(key)
        if v is None:
            continue
        try:
            return max(0, int(v))
        except ValueError:
            logger.warning("Invalid {key}={value!r}, using 3", key=key, value=v)
            return 3
    return 3


def subject_retry_interval_s_from_env() -> float:
    """Subject LLM fixed retry interval in benchmark mode. Default is 60 seconds."""
    for key in (
        "KIMI_BENCHMARK_SUBJECT_RETRY_INTERVAL_S",
        "BENCHMARK_SUBJECT_RETRY_INTERVAL_S",
    ):
        v = _env_str(key)
        if v is None:
            continue
        try:
            return max(0.0, float(v))
        except ValueError:
            logger.warning("Invalid {key}={value!r}, using 60", key=key, value=v)
            return 60.0
    return 60.0
