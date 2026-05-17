"""Post-turn benchmark hook: plan phase (driver gate) → coding → driver / step budget."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from kosong.message import Message

from kimi_cli.benchmark.config_merge import load_driver_config_from_env
from kimi_cli.benchmark.driver_client import (
    call_driver_verdict,
    driver_coding_gate_messages,
    driver_plan_gate_messages,
)
from kimi_cli.benchmark.metrics import get_benchmark_metrics
from kimi_cli.benchmark.progress import emit_benchmark_progress
from kimi_cli.benchmark.reporting import write_benchmark_reports
from kimi_cli.benchmark.runtime import (
    enqueue_user_text,
    is_benchmark_debug_env,
    is_benchmark_mode,
)
from kimi_cli.benchmark.state_machine import (
    default_continue_coding_user_message,
    plan_approved_user_message,
)
from kimi_cli.benchmark.types import BenchmarkRunMeta, DriverVerdict
from kimi_cli.soul import Soul
from kimi_cli.soul.kimisoul import KimiSoul
from kimi_cli.utils.logging import logger


def _orchestrator_disabled() -> bool:
    v = os.environ.get("KIMI_BENCHMARK_ORCHESTRATOR", "").strip().lower()
    return v in {"0", "false", "no", "off"}


def _state_path() -> Path:
    return Path.cwd() / ".kimi-benchmark" / "state.json"


def _conversation_excerpt(history: list[Message], *, max_chars: int = 14_000) -> str:
    lines: list[str] = []
    total = 0
    for msg in reversed(history[-40:]):
        role = getattr(msg, "role", "?")
        try:
            text = msg.extract_text(" ").strip()
        except Exception:
            text = ""
        if len(text) > 4000:
            text = text[:4000] + "\n…(truncated)"
        chunk = f"[{role}]\n{text}\n"
        if total + len(chunk) > max_chars:
            lines.insert(0, "…(earlier messages omitted)\n")
            break
        lines.insert(0, chunk)
        total += len(chunk)
    return "\n".join(lines).strip() or "(empty transcript)"


def _read_checklist_excerpt(meta: BenchmarkRunMeta, *, max_chars: int = 8000) -> str:
    p = meta.requirements_path
    if not p or not p.is_file():
        return ""
    try:
        body = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(body) > max_chars:
        return body[:max_chars] + "\n…(truncated)"
    return body


async def _persist_meta(path: Path, meta: BenchmarkRunMeta) -> None:
    path.write_text(meta.model_dump_json(indent=2), encoding="utf-8")


async def _write_reports_after_subject_step_cap(state_path: Path) -> None:
    """Run validate bundle + checklist once when subject HTTP steps hit ``max_subject_steps``."""
    try:
        meta = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("benchmark: step-cap reports skipped (invalid state.json): {e}", e=e)
        return
    if meta.step_limit_validate_done:
        logger.info(
            "benchmark: step-cap validate skipped (step_limit_validate_done=true); "
            "reports already written for this cap"
        )
        return
    driver_cfg = load_driver_config_from_env()
    metrics = get_benchmark_metrics().snapshot()
    sandbox = meta.sandbox_root.resolve()

    def _run_reports() -> None:
        write_benchmark_reports(
            sandbox=sandbox,
            metrics=metrics,
            driver_cfg_present=driver_cfg is not None,
            skip_validate_phases=False,
        )

    notice = (
        "Subject step cap — running validate + reports (blackbox may run npm for several minutes; "
        "Shell bullets may pause). Next lines show phase progress."
    )
    emit_benchmark_progress(notice)
    logger.warning(
        "benchmark: step-cap validate starting (blackbox can be npm-heavy); sandbox={s}",
        s=sandbox,
    )
    t0 = time.monotonic()
    try:
        await asyncio.to_thread(_run_reports)
    except Exception:
        logger.exception("benchmark: step-cap validate reports failed")
        return
    elapsed = time.monotonic() - t0
    logger.info(
        "benchmark: step-cap validate finished in {sec:.1f}s",
        sec=elapsed,
    )
    emit_benchmark_progress(
        f"Step-cap validate finished in {elapsed:.1f}s (see .kimi-benchmark/report.json)"
    )
    try:
        meta_reload = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
    except Exception:
        meta_reload = meta
    meta_reload.step_limit_validate_done = True
    await _persist_meta(state_path, meta_reload)
    logger.info("benchmark: wrote report.json after subject step cap (step_limit_validate_done)")


async def _transition_plan_to_coding(meta: BenchmarkRunMeta, state_path: Path) -> None:
    if meta.plan_handoff_sent:
        return
    meta.phase = "coding"
    meta.plan_handoff_sent = True
    await _persist_meta(state_path, meta)
    enqueue_user_text(plan_approved_user_message())
    logger.info("benchmark: phase plan → coding, injected plan approval message")


async def after_soul_turn_benchmark_hook(soul: Soul) -> None:
    """Plan gate (driver + ExitPlanMode), then coding gate (driver + step cap)."""
    if not is_benchmark_mode() or _orchestrator_disabled():
        return

    if not isinstance(soul, KimiSoul):
        return

    state_path = _state_path()
    if not state_path.is_file():
        return

    try:
        meta = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning("benchmark orchestrator: invalid state.json: {e}", e=e)
        return

    metrics = get_benchmark_metrics()
    http_steps = metrics.subject_http_steps
    llm_recorded = metrics.subject_llm_steps_recorded
    max_steps = max(1, meta.max_subject_steps)

    if is_benchmark_debug_env():
        logger.info(
            "benchmark-debug: after_soul_turn_hook phase={ph} subject_http_steps={http}/{mx} "
            "llm_recorded_steps={lr} step_limit_validate_done={done} cwd={cwd}",
            ph=meta.phase,
            http=http_steps,
            mx=max_steps,
            lr=llm_recorded,
            done=meta.step_limit_validate_done,
            cwd=str(Path.cwd()),
        )

    if http_steps >= max_steps:
        if meta.phase != "report":
            meta.phase = "report"
            await _persist_meta(state_path, meta)
            logger.info(
                "benchmark: max subject HTTP steps reached ({s}/{m}), phase → report; "
                "running step-cap reports if not done",
                s=http_steps,
                m=max_steps,
            )
        await _write_reports_after_subject_step_cap(state_path)
        return

    if meta.phase == "report":
        if is_benchmark_debug_env():
            logger.info(
                "benchmark-debug: hook early-out (phase=report) http_steps={http} "
                "llm_recorded_steps={lr}",
                http=http_steps,
                lr=llm_recorded,
            )
        return

    history = list(soul.context.history)
    excerpt = _conversation_excerpt(history)
    driver_cfg = load_driver_config_from_env()

    try:
        if meta.phase == "plan":
            await _run_plan_phase(soul, meta, state_path, excerpt, driver_cfg)
        elif meta.phase == "coding":
            await _run_coding_phase(meta, state_path, excerpt, driver_cfg)
    except Exception:
        logger.exception("benchmark orchestrator failed")


async def _run_plan_phase(
    soul: KimiSoul,
    meta: BenchmarkRunMeta,
    state_path: Path,
    excerpt: str,
    driver_cfg: object | None,
) -> None:
    # Model left plan mode (e.g. ExitPlanMode): hand off to coding without driver.
    if not soul.plan_mode and not meta.plan_handoff_sent:
        await _transition_plan_to_coding(meta, state_path)
        return

    if not soul.plan_mode:
        return

    if driver_cfg is None:
        logger.debug("benchmark plan phase: no driver env; waiting for ExitPlanMode")
        return

    from kimi_cli.benchmark.types import DriverLLMConfig

    assert isinstance(driver_cfg, DriverLLMConfig)
    sys_m, usr_m = driver_plan_gate_messages(conversation_excerpt=excerpt)
    payload = await call_driver_verdict(system=sys_m, user=usr_m, cfg=driver_cfg)
    v = payload.verdict
    if v == DriverVerdict.PLAN_READY:
        await soul.set_plan_mode_from_manual(False)
        await _transition_plan_to_coding(meta, state_path)
    elif v == DriverVerdict.CONTINUE_PLANNING:
        logger.debug("benchmark driver: continue_planning")
    else:
        logger.warning(
            "benchmark plan gate: unexpected verdict {v}, ignoring",
            v=v,
        )


async def _run_coding_phase(
    meta: BenchmarkRunMeta,
    state_path: Path,
    excerpt: str,
    driver_cfg: object | None,
) -> None:
    if driver_cfg is None:
        return

    from kimi_cli.benchmark.types import DriverLLMConfig

    assert isinstance(driver_cfg, DriverLLMConfig)
    checklist = _read_checklist_excerpt(meta)
    sys_m, usr_m = driver_coding_gate_messages(
        conversation_excerpt=excerpt,
        checklist_excerpt=checklist or "(none)",
    )
    payload = await call_driver_verdict(system=sys_m, user=usr_m, cfg=driver_cfg)
    if payload.verdict == DriverVerdict.CONTINUE_CODING:
        enqueue_user_text(default_continue_coding_user_message())
        logger.debug("benchmark driver: continue_coding → injected nudge")
    elif payload.verdict == DriverVerdict.CODING_COMPLETE_OR_UNCLEAR:
        meta.phase = "report"
        await _persist_meta(state_path, meta)
        logger.info("benchmark: driver coding_complete_or_unclear → phase report")
    else:
        logger.warning(
            "benchmark coding gate: unexpected verdict {v}, ignoring",
            v=payload.verdict,
        )
