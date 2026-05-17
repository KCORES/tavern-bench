"""Shell status-bar fragment for benchmark mode (print mode logs via logger)."""

from __future__ import annotations

import os

from prompt_toolkit.formatted_text import FormattedText

from kimi_cli.benchmark.metrics import get_benchmark_metrics
from kimi_cli.benchmark.runtime import is_benchmark_mode
from kimi_cli.soul import format_context_status


def format_benchmark_bottom_right_context_line(
    *,
    model_display_name: str,
    context_usage: float,
    context_tokens: int,
    max_context_tokens: int,
) -> str | None:
    """Shell bottom-right: ``{model} | {step}/{max} | {context}`` when benchmark mode is on."""
    if not is_benchmark_mode():
        return None
    max_s = os.environ.get("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "?").strip() or "?"
    m = get_benchmark_metrics().snapshot()
    steps = int(m.get("subject_http_steps", 0))
    round_part = f"{steps}/{max_s}"
    ctx = format_context_status(context_usage, context_tokens, max_context_tokens)
    model = (model_display_name or "").strip() or "?"
    return f"{model} | {round_part} | {ctx}"


def format_benchmark_status_block(columns: int) -> FormattedText | None:
    """Return a dim status line for prompt_toolkit, or None if not in benchmark mode."""
    if os.environ.get("KIMI_BENCHMARK_MODE", "").strip().lower() not in {"1", "true", "yes"}:
        return None
    max_s = os.environ.get("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "?")
    m = get_benchmark_metrics().snapshot()
    rec = int(m.get("subject_llm_steps_recorded") or 0)
    tt = int(m.get("subject_output_tokens", 0) or 0) + sum(
        int(m.get(k, 0) or 0)
        for k in (
            "subject_input_other_tokens",
            "subject_input_cache_read_tokens",
            "subject_input_cache_creation_tokens",
        )
    )
    line = (
        f"[benchmark] steps={m['subject_http_steps']}/{max_s} "
        f"llm_steps={rec} tokens≈{tt} tools={m['tool_calls_total']} width={columns}"
    )
    return FormattedText([("", line + "\n")])


def log_benchmark_status_degraded() -> None:
    """Print mode: one-line structured log after each soul command (caller invokes)."""
    if os.environ.get("KIMI_BENCHMARK_MODE", "").strip().lower() not in {"1", "true", "yes"}:
        return
    from kimi_cli.utils.logging import logger

    max_s = os.environ.get("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "?")
    m = get_benchmark_metrics().snapshot()
    logger.info(
        "benchmark status steps={steps}/{max_s} llm_steps={rec} "
        "tokens~={tok} tools={tools} tool_names={names}",
        steps=m["subject_http_steps"],
        max_s=max_s,
        rec=int(m.get("subject_llm_steps_recorded") or 0),
        tok=int(m.get("subject_output_tokens", 0) or 0)
        + int(m.get("subject_input_other_tokens", 0) or 0)
        + int(m.get("subject_input_cache_read_tokens", 0) or 0)
        + int(m.get("subject_input_cache_creation_tokens", 0) or 0),
        tools=m["tool_calls_total"],
        names=m["tool_name_counts"],
    )
