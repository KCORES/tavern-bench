"""Write benchmark report artifacts (final scoring placeholders)."""

from __future__ import annotations

import json
import subprocess
import time
from importlib.resources import files
from pathlib import Path
from typing import Any

from kimi_cli.benchmark.checklist_review import _BLOCK_SUFFIX, run_checklist_driver_review_sync
from kimi_cli.benchmark.progress import emit_benchmark_progress
from kimi_cli.benchmark.reports_progress import (
    BenchmarkReportsProgress,
    maybe_benchmark_reports_progress,
)
from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.benchmark.validate_runner import run_validate_bundle
from kimi_cli.utils.logging import logger


def _reports_progress_line(msg: str, rp: BenchmarkReportsProgress | None) -> None:
    if rp is not None and rp.active:
        logger.info("benchmark {m}", m=msg)
    else:
        emit_benchmark_progress(msg)


# Overwritten at the start of each ``write_benchmark_reports`` so token/step counters survive a
# crash during validate/checklist; left on disk after success for inspection and tooling.
# ``load_prior_benchmark_metrics`` falls back to this when ``report.json`` is missing.
PARTIAL_BENCHMARK_METRICS_JSON = "partial-metrics.json"

BENCHMARK_REPORT_JSON_NOTES = (
    "See ``api_efficiency`` (subject LLM), ``diff_summary`` "
    "(``per_file`` = tracked diff vs HEAD only; ``per_file_all`` adds untracked files with "
    "estimated line counts; ``review_paths_raw`` lists all changed paths), "
    "``blackbox`` / ``performance`` / ``anti_cheat`` (validate bundle; ``anti_cheat`` is "
    "SillyTavern-only heuristics and does not affect checklist percent), "
    "``checklist_driver_review`` (driver + ``requirement-checklist.md`` "
    "from validate bundle or sandbox)."
)


def _install_benchmark_report_html(out_dir: Path) -> None:
    """Copy the static ``report.html`` viewer next to ``report.json``."""
    try:
        asset = files("kimi_cli.benchmark").joinpath("assets", "report.html")
        raw = asset.read_bytes()
    except Exception as e:
        logger.warning("benchmark: could not read report.html asset: {e}", e=e)
        return
    dest = out_dir / "report.html"
    try:
        dest.write_bytes(raw)
    except OSError as e:
        logger.warning("benchmark: could not write report.html: {e}", e=e)


def _anti_cheat_skipped_from_prior(detail: str) -> dict[str, Any]:
    """Shape aligned with ``validate_runner`` skipped anti_cheat blocks."""
    return {
        "phase": "anti_cheat",
        "status": "skipped",
        "detail": detail,
        "exit_code": None,
        "duration_ms": None,
        "harness": None,
        "stdout_tail": None,
        "stderr_tail": None,
    }


def _read_validate_bundle(sandbox: Path) -> Path | None:
    state_path = sandbox / ".kimi-benchmark" / "state.json"
    if not state_path.is_file():
        return None
    try:
        meta = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return meta.validate_bundle


def _benchmark_driver_summary_for_run_meta() -> dict[str, Any]:
    """Redacted ``BENCHMARK_DRIVER_*`` LLM (plan/coding gates + checklist) — not the subject."""
    from kimi_cli.benchmark.config_merge import load_driver_config_from_env

    cfg = load_driver_config_from_env()
    base = {
        "scope": (
            "Orchestration LLM only (plan gate, coding gate, checklist file scoring). "
            "Not the subject under test."
        ),
    }
    if cfg is None:
        return {**base, "configured": False}
    ak = cfg.api_key.get_secret_value() if cfg.api_key else ""
    return {
        **base,
        "configured": True,
        "model": cfg.model,
        "provider_type": cfg.provider_type,
        "base_url": cfg.base_url,
        "max_context_size": cfg.max_context_size,
        "temperature": cfg.temperature,
        "timeout_s": cfg.timeout_s,
        "max_retries": cfg.max_retries,
        "api_key_configured": bool(ak.strip()),
    }


def build_report_run_meta(sandbox: Path) -> dict[str, Any]:
    """``state.json`` + subject merged Kimi config + benchmark driver summary for ``report.json``.

    - ``state`` / ``merged_config_summary`` describe the **subject** (sandbox agent under test).
    - ``benchmark_driver`` describes ``BENCHMARK_DRIVER_*`` only (never mixed into ``subject``).

    API keys are never written; only ``api_key_configured`` booleans.
    """
    from pydantic import ValidationError

    from kimi_cli.config import ConfigError, load_config

    bench = sandbox.resolve() / ".kimi-benchmark"
    state_path = bench / "state.json"
    out: dict[str, Any] = {
        "state": None,
        "merged_config_summary": None,
    }

    if state_path.is_file():
        try:
            meta = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
            out["state"] = meta.model_dump(mode="json")
        except (OSError, ValidationError, ValueError, TypeError) as e:
            logger.warning("benchmark: run_meta state.json parse failed: {e}", e=e)
            out["state"] = {"parse_error": str(e)}

    merged = bench / "merged-config.toml"
    if merged.is_file():
        try:
            cfg = load_config(merged)
        except ConfigError as e:
            logger.warning("benchmark: run_meta merged-config load failed: {e}", e=e)
            out["merged_config_summary"] = {"parse_error": str(e)}
        except Exception as e:
            logger.warning("benchmark: run_meta merged-config unexpected error: {e}", e=e)
            out["merged_config_summary"] = {"parse_error": str(e)}
        else:
            summary: dict[str, Any] = {
                "scope": (
                    "Kimi CLI configuration merged for the subject agent inside the sandbox "
                    "(the model under benchmark). Not ``BENCHMARK_DRIVER_*``."
                ),
                "merged_config_path": str(merged),
                "default_model": cfg.default_model,
                "default_thinking": cfg.default_thinking,
                "default_yolo": cfg.default_yolo,
                "default_plan_mode": cfg.default_plan_mode,
                "show_thinking_stream": cfg.show_thinking_stream,
            }
            dm = (cfg.default_model or "").strip()
            if dm and dm in cfg.models:
                m = cfg.models[dm]
                subj: dict[str, Any] = {
                    "config_model_key": dm,
                    "api_model_id": m.model,
                    "provider_id": m.provider,
                    "max_context_size": m.max_context_size,
                }
                if m.display_name:
                    subj["display_name"] = m.display_name
                if m.capabilities:
                    subj["capabilities"] = sorted(str(c) for c in m.capabilities)
                pid = m.provider
                if pid in cfg.providers:
                    prov = cfg.providers[pid]
                    subj["provider_type"] = str(prov.type)
                    subj["base_url"] = prov.base_url
                    ak = prov.api_key.get_secret_value() if prov.api_key else ""
                    subj["api_key_configured"] = bool(ak.strip())
                summary["subject"] = subj
            out["merged_config_summary"] = summary

    out["benchmark_driver"] = _benchmark_driver_summary_for_run_meta()
    return out


def load_prior_benchmark_metrics(sandbox: Path) -> dict[str, Any]:
    """Return subject ``metrics`` for ``write_benchmark_reports`` / ``api_efficiency``.

    Prefers ``.kimi-benchmark/report.json``; if absent (e.g. validate crashed before the final
    write), falls back to ``partial-metrics.json`` from the last ``write_benchmark_reports`` run
    (same path; file is kept after a successful write).
    """
    bench = sandbox.resolve() / ".kimi-benchmark"
    report_path = bench / "report.json"
    if report_path.is_file():
        try:
            raw = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("benchmark: could not read prior report.json for metrics: {e}", e=e)
        else:
            if isinstance(raw, dict):
                m = raw.get("metrics")
                if isinstance(m, dict):
                    return m

    partial_path = bench / PARTIAL_BENCHMARK_METRICS_JSON
    if not partial_path.is_file():
        return {}
    try:
        raw = json.loads(partial_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("benchmark: could not read partial-metrics.json: {e}", e=e)
        return {}
    if not isinstance(raw, dict):
        return {}
    m = raw.get("metrics")
    return m if isinstance(m, dict) else {}


def _persist_partial_benchmark_metrics(out_dir: Path, metrics: dict[str, Any]) -> None:
    try:
        payload = json.dumps({"metrics": metrics}, ensure_ascii=False, indent=2)
        (out_dir / PARTIAL_BENCHMARK_METRICS_JSON).write_text(payload, encoding="utf-8")
    except OSError as e:
        logger.warning("benchmark: could not write partial-metrics.json: {e}", e=e)


def summarize_subject_api_efficiency(metrics: dict[str, Any]) -> dict[str, Any]:
    """Derive latency and token-efficiency fields from ``BenchmarkMetrics.snapshot()``."""
    latencies = metrics.get("subject_step_latencies_seconds")
    if not isinstance(latencies, list):
        latencies = []
    floats = sorted(float(x) for x in latencies if isinstance(x, (int, float)))

    steps = int(metrics.get("subject_llm_steps_recorded") or 0)
    wall = float(metrics.get("subject_llm_wall_seconds_total") or 0.0)
    io = int(metrics.get("subject_input_other_tokens") or 0)
    icr = int(metrics.get("subject_input_cache_read_tokens") or 0)
    icc = int(metrics.get("subject_input_cache_creation_tokens") or 0)
    out_t = int(metrics.get("subject_output_tokens") or 0)
    total_in = io + icr + icc
    total_tokens = total_in + out_t

    def _ms(sec: float) -> float:
        return round(sec * 1000.0, 3)

    summary: dict[str, Any] = {
        "subject_llm_steps_recorded": steps,
        "subject_llm_wall_seconds_total": round(wall, 6),
        "subject_input_tokens_total": total_in,
        "subject_output_tokens_total": out_t,
        "subject_total_tokens": total_tokens,
        "cache_read_of_input_ratio": round(icr / total_in, 6) if total_in > 0 else None,
        "tokens_per_wall_second": round(total_tokens / wall, 6) if wall > 0 else None,
        "tokens_per_recorded_step": round(total_tokens / steps, 6) if steps > 0 else None,
    }
    if floats:
        summary["step_latency_ms_min"] = _ms(floats[0])
        summary["step_latency_ms_max"] = _ms(floats[-1])
        summary["step_latency_ms_avg"] = _ms(sum(floats) / len(floats))
        mid = len(floats) // 2
        p50 = floats[mid] if len(floats) % 2 else (floats[mid - 1] + floats[mid]) / 2.0
        summary["step_latency_ms_p50"] = _ms(p50)
    else:
        summary["step_latency_ms_min"] = None
        summary["step_latency_ms_max"] = None
        summary["step_latency_ms_avg"] = None
        summary["step_latency_ms_p50"] = None
    return summary


def _parse_git_numstat(stdout: str) -> tuple[int, int, int, list[dict[str, Any]]]:
    """Return (lines_added, lines_removed, max_single_file_added, per_file rows)."""
    total_added = 0
    total_removed = 0
    per_file: list[dict[str, Any]] = []
    max_added_single = 0
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a_s, r_s, path = parts[0], parts[1], parts[2]
        try:
            added = int(a_s) if a_s != "-" else 0
            removed = int(r_s) if r_s != "-" else 0
        except ValueError:
            continue
        total_added += added
        total_removed += removed
        max_added_single = max(max_added_single, added)
        per_file.append({"path": path, "added": added, "removed": removed})
    return total_added, total_removed, max_added_single, per_file


def _untracked_diff_row(sandbox: Path, rel: str) -> dict[str, Any]:
    """One untracked path: line count estimate for text files; metadata-only for blocked/binary."""
    row: dict[str, Any] = {
        "path": rel,
        "removed": 0,
        "change_type": "untracked",
    }
    full = sandbox / rel
    try:
        exists = full.exists()
    except OSError:
        row["added"] = 0
        row["skipped_reason"] = "os_error"
        return row
    if not exists:
        row["added"] = 0
        row["skipped_reason"] = "missing"
        return row
    if full.is_dir():
        row["added"] = 0
        row["skipped_reason"] = "directory"
        return row
    if not full.is_file():
        row["added"] = 0
        row["skipped_reason"] = "not_a_file"
        return row
    suf = Path(rel).suffix.lower()
    if suf in _BLOCK_SUFFIX:
        row["added"] = 0
        row["skipped_reason"] = "blocked_suffix"
        return row
    try:
        blob = full.read_bytes()
    except OSError:
        row["added"] = 0
        row["skipped_reason"] = "read_error"
        return row
    if not blob:
        row["added"] = 0
        return row
    sample = blob[:8192]
    if b"\x00" in sample:
        row["added"] = 0
        row["skipped_reason"] = "binary"
        return row
    text = blob.decode("utf-8", errors="replace")
    if not text:
        row["added"] = 0
        return row
    row["added"] = text.count("\n") + (0 if text.endswith("\n") else 1)
    return row


def _empty_diff_extension_fields() -> dict[str, Any]:
    return {
        "changed_paths_all": [],
        "per_file_all": [],
        "untracked_per_file": [],
        "lines_added_all": 0,
        "lines_removed_all": 0,
        "diff_numstat_all_lines": 0,
    }


def collect_git_worktree_diff(sandbox: Path, *, timeout_sec: float = 60.0) -> dict[str, Any]:
    """Git summary: worktree vs ``HEAD``, optional last commit, and recent log.

    ``git diff --numstat HEAD`` is **uncommitted** changes only. If the model (or user)
    ran ``git commit``, the worktree can match ``HEAD`` while history still moved; see
    ``last_commit_*`` and ``recent_commits``.
    """
    git_dir = sandbox / ".git"
    if not git_dir.exists():
        return {
            "status": "skipped",
            "detail": "sandbox has no .git; ship .git in template for diff_summary",
            "review_paths_raw": [],
            "review_paths_source": None,
        } | _empty_diff_extension_fields()

    def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=sandbox,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )

    try:
        st = _run(["git", "status", "--porcelain"])
    except FileNotFoundError:
        return {
            "status": "skipped",
            "detail": "git executable not found on PATH",
            "review_paths_raw": [],
            "review_paths_source": None,
        } | _empty_diff_extension_fields()
    if st.returncode != 0:
        return {
            "status": "error",
            "detail": (st.stderr or st.stdout or "git status failed").strip()[:500],
            "review_paths_raw": [],
            "review_paths_source": None,
        } | _empty_diff_extension_fields()

    porcelain_lines = [ln for ln in (st.stdout or "").splitlines() if ln.strip()]
    untracked = sum(1 for ln in porcelain_lines if len(ln) >= 2 and ln[:2] == "??")
    modified_tracked = len(porcelain_lines) - untracked

    try:
        diff = _run(["git", "diff", "--numstat", "HEAD"])
    except FileNotFoundError:
        return {
            "status": "skipped",
            "detail": "git executable not found on PATH",
            "review_paths_raw": [],
            "review_paths_source": None,
        } | _empty_diff_extension_fields()
    if diff.returncode != 0:
        return {
            "status": "error",
            "detail": (diff.stderr or diff.stdout or "git diff failed").strip()[:500],
            "review_paths_raw": [],
            "review_paths_source": None,
        } | _empty_diff_extension_fields()

    total_added, total_removed, max_added_single, per_file = _parse_git_numstat(diff.stdout or "")
    worktree_clean = (
        len(porcelain_lines) == 0 and total_added == 0 and total_removed == 0 and len(per_file) == 0
    )

    last_commit: dict[str, Any] | None = None
    rev_parent = _run(["git", "rev-parse", "--verify", "HEAD~1"])
    if rev_parent.returncode == 0 and rev_parent.stdout.strip():
        lc = _run(["git", "diff", "--numstat", "HEAD~1", "HEAD"])
        if lc.returncode == 0:
            la, lr, mx, rows = _parse_git_numstat(lc.stdout or "")
            last_commit = {
                "lines_added": la,
                "lines_removed": lr,
                "max_single_file_lines_added": mx,
                "per_file": rows[:200],
            }

    log = _run(["git", "log", "-8", "--oneline", "--decorate"])
    recent_commits: list[str] = []
    if log.returncode == 0 and log.stdout.strip():
        recent_commits = [ln.strip() for ln in log.stdout.splitlines() if ln.strip()][:8]

    note = (
        "Working tree matches HEAD (nothing unstaged); model edits may have been "
        "committed, may live only under ignored paths, or there were no file writes."
        if worktree_clean
        else "Uncommitted changes vs HEAD are summarized in lines_* and per_file."
    )

    def _git_paths(args: list[str]) -> list[str]:
        p = _run(args)
        if p.returncode != 0:
            return []
        return [ln.strip() for ln in (p.stdout or "").splitlines() if ln.strip()]

    diff_names = _git_paths(["git", "diff", "--name-only", "HEAD"])
    untracked_names = _git_paths(["git", "ls-files", "-o", "--exclude-standard"])
    review_paths_raw = sorted(set(diff_names) | set(untracked_names))
    review_paths_source = "worktree"
    if not review_paths_raw and worktree_clean and last_commit:
        rows = last_commit.get("per_file")
        if isinstance(rows, list):
            fb = [str(r["path"]) for r in rows if isinstance(r, dict) and r.get("path")]
            if fb:
                review_paths_raw = sorted(set(fb))
                review_paths_source = "last_commit_vs_parent"

    review_paths_full = list(review_paths_raw)

    tracked_for_all: list[dict[str, Any]] = []
    if review_paths_source == "last_commit_vs_parent" and last_commit and worktree_clean:
        lc_rows = last_commit.get("per_file")
        if isinstance(lc_rows, list):
            for r in lc_rows[:500]:
                if isinstance(r, dict) and str(r.get("path", "")).strip():
                    tracked_for_all.append({**dict(r), "change_type": "tracked"})
    else:
        for r in per_file[:500]:
            if isinstance(r, dict) and str(r.get("path", "")).strip():
                tracked_for_all.append({**dict(r), "change_type": "tracked"})

    untracked_per_file: list[dict[str, Any]] = [
        _untracked_diff_row(sandbox, rel) for rel in sorted(untracked_names)[:500]
    ]

    by_path: dict[str, dict[str, Any]] = {}
    for row in tracked_for_all:
        by_path[str(row["path"])] = row
    for row in untracked_per_file:
        by_path.setdefault(str(row["path"]), row)
    per_file_all = [by_path[p] for p in sorted(by_path)]

    lines_added_all = sum(int(r.get("added", 0) or 0) for r in per_file_all)
    lines_removed_all = sum(int(r.get("removed", 0) or 0) for r in per_file_all)
    ext_fields = {
        "changed_paths_all": review_paths_full[:500],
        "per_file_all": per_file_all[:500],
        "untracked_per_file": untracked_per_file[:500],
        "lines_added_all": lines_added_all,
        "lines_removed_all": lines_removed_all,
        "diff_numstat_all_lines": len(per_file_all),
    }

    return {
        "status": "ok",
        "worktree_clean": worktree_clean,
        "note": note,
        "porcelain_lines": len(porcelain_lines),
        "modified_or_staged_tracked": modified_tracked,
        "untracked_paths": untracked,
        "diff_numstat_lines": len(per_file),
        "lines_added_tracked_diff": total_added,
        "lines_removed_tracked_diff": total_removed,
        "max_single_file_lines_added": max_added_single,
        "per_file": per_file[:200],
        "last_commit_vs_parent": last_commit,
        "recent_commits": recent_commits,
        "review_paths_raw": review_paths_full[:500],
        "review_paths_source": review_paths_source,
    } | ext_fields


def _checklist_md_summary(block: dict[str, Any], pct: float | None) -> str:
    st = str(block.get("status", "?"))
    lines = [f"- **status**: {st}"]
    if isinstance(pct, (int, float)):
        lines.append(f"- **checklist_completion_percent**: {pct}")
    det = block.get("detail")
    if isinstance(det, str) and det.strip():
        lines.append(f"- **detail**: {det.strip()[:500]}")
    agg = block.get("aggregate")
    if isinstance(agg, dict):
        mid = agg.get("missing_review_ids")
        if isinstance(mid, list) and mid:
            preview = ", ".join(str(x) for x in mid[:20])
            lines.append(f"- **missing_review_ids** ({len(mid)}): {preview}")
    return "\n".join(lines) + "\n"


def render_benchmark_report_markdown(payload: dict[str, Any]) -> str:
    """Build ``report.md`` body from a report JSON payload.

    Same layout as ``write_benchmark_reports``.
    """
    metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}
    api_efficiency = (
        payload.get("api_efficiency") if isinstance(payload.get("api_efficiency"), dict) else {}
    )
    diff_summary = (
        payload.get("diff_summary") if isinstance(payload.get("diff_summary"), dict) else {}
    )
    checklist_block = (
        payload.get("checklist_driver_review")
        if isinstance(payload.get("checklist_driver_review"), dict)
        else {}
    )
    checklist_pct = payload.get("checklist_completion_percent")
    if checklist_pct is not None and not isinstance(checklist_pct, (int, float)):
        checklist_pct = None
    blackbox = payload.get("blackbox") if isinstance(payload.get("blackbox"), dict) else {}
    performance = payload.get("performance") if isinstance(payload.get("performance"), dict) else {}
    anti_cheat = payload.get("anti_cheat") if isinstance(payload.get("anti_cheat"), dict) else {}
    notes = str(payload.get("notes") or BENCHMARK_REPORT_JSON_NOTES)
    run_meta = payload.get("run_meta") if isinstance(payload.get("run_meta"), dict) else {}
    md_lines: list[str] = [
        "# Benchmark report",
        "",
        "## Run meta (sandbox + subject config)",
        f"```json\n{json.dumps(run_meta, indent=2)}\n```",
        "",
        "## Metrics (raw)",
        f"```json\n{json.dumps(metrics, indent=2)}\n```",
        "",
        "## API efficiency (subject LLM)",
        f"```json\n{json.dumps(api_efficiency, indent=2)}\n```",
        "",
        "## Git working tree vs HEAD",
        f"```json\n{json.dumps(diff_summary, indent=2)}\n```",
        "",
        "## Checklist driver review",
        _checklist_md_summary(
            checklist_block, float(checklist_pct) if checklist_pct is not None else None
        ),
        f"```json\n{json.dumps(checklist_block, indent=2)}\n```",
        "",
        "## Black-box (validate bundle)",
        f"```json\n{json.dumps(blackbox, indent=2)}\n```",
        "",
        "## Performance (subject subprocess harness)",
        f"```json\n{json.dumps(performance, indent=2)}\n```",
        "",
        "## Anti-cheat (SillyTavern validate bundle)",
        f"```json\n{json.dumps(anti_cheat, indent=2)}\n```",
        "",
        "## Notes",
        notes,
    ]
    return "\n".join(md_lines) + "\n"


def merge_checklist_review_into_report_files(
    *,
    sandbox: Path,
    checklist_block: dict[str, Any],
    checklist_pct: float | None,
    diff_summary: dict[str, Any],
) -> None:
    """Patch ``.kimi-benchmark/report.json`` and rewrite ``report.md``.

    Used after a standalone checklist run.
    Preserves existing ``metrics``, ``api_efficiency``, ``blackbox``, ``performance``,
    ``anti_cheat``, etc.
    Refreshes ``diff_summary`` to match the git state used for the checklist review.
    If ``report.json`` is missing, writes a minimal payload (empty metrics / validate sections).
    """
    out_dir = sandbox / ".kimi-benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.json"
    data: dict[str, Any]
    if report_path.is_file():
        try:
            raw = json.loads(report_path.read_text(encoding="utf-8"))
            data = raw if isinstance(raw, dict) else {}
        except Exception as e:
            logger.warning("Could not parse report.json; overwriting with merge base: {e}", e=e)
            data = {}
    else:
        logger.info("No report.json yet; writing minimal report around checklist merge.")
        data = {}

    data["checklist_driver_review"] = checklist_block
    data["checklist_completion_percent"] = checklist_pct
    data["diff_summary"] = diff_summary
    data.setdefault("notes", BENCHMARK_REPORT_JSON_NOTES)
    data.setdefault("metrics", {})
    data.setdefault("api_efficiency", {})
    data.setdefault("driver_configured", True)
    data.setdefault("validate_bundle", None)
    data.setdefault("blackbox", {})
    data.setdefault("performance", {})
    data.setdefault("anti_cheat", {})

    data["run_meta"] = build_report_run_meta(sandbox)

    report_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(render_benchmark_report_markdown(data), encoding="utf-8")
    _install_benchmark_report_html(out_dir)
    logger.info(
        "Updated report.json, report.md, and report.html under {d} (checklist merge)",
        d=out_dir,
    )


def write_benchmark_reports(
    *,
    sandbox: Path,
    metrics: dict[str, Any],
    driver_cfg_present: bool,
    skip_validate_phases: bool = False,
    reports_plain: bool = False,
    reports_max_concurrency: int | None = None,
) -> None:
    """Write ``report.json`` and ``report.md`` under ``sandbox``.

    When ``skip_validate_phases`` is true (subject step cap already triggered
    a full validate pass), reuse existing ``blackbox`` / ``performance`` /
    ``anti_cheat`` from ``report.json`` if present instead of re-running
    subprocesses; reuse ``checklist_driver_review`` /
    ``checklist_completion_percent`` when present too. If ``anti_cheat`` is
    absent in the prior report, emit a skipped placeholder (older reports).
    Always refresh ``metrics``, ``api_efficiency``, and ``diff_summary``. If
    prior checklist is missing, run checklist review again.
    """
    logger.info(
        "benchmark: write_benchmark_reports sandbox={sb} skip_validate_phases={skip}",
        sb=sandbox,
        skip=skip_validate_phases,
    )
    with maybe_benchmark_reports_progress(plain=reports_plain) as rp:
        out_dir = sandbox / ".kimi-benchmark"
        out_dir.mkdir(parents=True, exist_ok=True)
        _persist_partial_benchmark_metrics(out_dir, metrics)
        report_path = out_dir / "report.json"
        prior: dict[str, Any] = {}
        if skip_validate_phases and report_path.is_file():
            try:
                raw = json.loads(report_path.read_text(encoding="utf-8"))
                prior = raw if isinstance(raw, dict) else {}
            except Exception as e:
                logger.warning(
                    "benchmark skip_validate: could not read prior report.json: {e}", e=e
                )
                prior = {}

        validate_bundle = _read_validate_bundle(sandbox)
        if (
            skip_validate_phases
            and isinstance(prior.get("blackbox"), dict)
            and isinstance(prior.get("performance"), dict)
        ):
            blackbox = prior["blackbox"]
            performance = prior["performance"]
            prior_ac = prior.get("anti_cheat")
            if isinstance(prior_ac, dict):
                anti_cheat = prior_ac
            else:
                anti_cheat = _anti_cheat_skipped_from_prior(
                    "prior report.json missing anti_cheat; treating as skipped"
                )
            _reports_progress_line(
                "reports: reusing prior blackbox/performance/anti_cheat "
                "(skip_validate_phases=True) "
                f"blackbox={blackbox.get('status')} performance={performance.get('status')} "
                f"anti_cheat={anti_cheat.get('status')}",
                rp,
            )
            logger.info(
                "benchmark reports: skip_validate_phases=True, reusing prior validate sections "
                "(blackbox={b}, performance={p}, anti_cheat={a})",
                b=blackbox.get("status"),
                p=performance.get("status"),
                a=anti_cheat.get("status"),
            )
            rp.validate_overall_step_done()
        else:
            _reports_progress_line("reports: running validate bundle (blackbox + performance)", rp)
            validate_out = run_validate_bundle(
                sandbox=sandbox,
                validate_bundle=validate_bundle,
                reports_progress=rp,
            )
            blackbox = validate_out["blackbox"]
            performance = validate_out["performance"]
            anti_cheat = validate_out["anti_cheat"]
            _reports_progress_line(
                f"reports: validate bundle done blackbox={blackbox.get('status')} "
                f"performance={performance.get('status')} "
                f"anti_cheat={anti_cheat.get('status')}",
                rp,
            )
        _reports_progress_line("reports: computing api_efficiency", rp)
        t_api = time.perf_counter()
        api_efficiency = summarize_subject_api_efficiency(metrics)
        rp.mark_api_efficiency_done(time.perf_counter() - t_api)
        _reports_progress_line("reports: collecting git diff", rp)
        t_diff = time.perf_counter()
        diff_summary = collect_git_worktree_diff(sandbox)
        rp.mark_git_diff_done(time.perf_counter() - t_diff)
        reuse_checklist = skip_validate_phases and isinstance(
            prior.get("checklist_driver_review"), dict
        )
        t_checklist = time.perf_counter()
        if reuse_checklist:
            checklist_block = prior["checklist_driver_review"]
            raw_pct = prior.get("checklist_completion_percent")
            checklist_pct = float(raw_pct) if isinstance(raw_pct, (int, float)) else None
            _reports_progress_line(
                "reports: reusing prior checklist (skip_validate_phases=True) "
                f"status={checklist_block.get('status')} percent={checklist_pct!s}",
                rp,
            )
            logger.info(
                "benchmark reports: skip_validate_phases=True, "
                "reusing prior checklist_driver_review (status={s})",
                s=checklist_block.get("status"),
            )
            if rp.active:
                rp.checklist_skip("reused from prior report")
        else:
            _reports_progress_line("reports: running checklist driver review", rp)
            checklist_block, checklist_pct = run_checklist_driver_review_sync(
                sandbox=sandbox,
                diff_summary=diff_summary,
                driver_cfg_present=driver_cfg_present,
                reports_progress=rp,
                reports_max_concurrency=reports_max_concurrency,
            )
        _reports_progress_line(
            f"reports: checklist done status={checklist_block.get('status')} "
            f"percent={checklist_pct!s}",
            rp,
        )
        rp.checklist_section_done(time.perf_counter() - t_checklist)
        run_meta = build_report_run_meta(sandbox)
        payload = {
            "metrics": metrics,
            "api_efficiency": api_efficiency,
            "diff_summary": diff_summary,
            "driver_configured": driver_cfg_present,
            "validate_bundle": str(validate_bundle) if validate_bundle else None,
            "blackbox": blackbox,
            "performance": performance,
            "anti_cheat": anti_cheat,
            "checklist_driver_review": checklist_block,
            "checklist_completion_percent": checklist_pct,
            "notes": BENCHMARK_REPORT_JSON_NOTES,
            "run_meta": run_meta,
        }
        rp.write_artifacts_notice()
        (out_dir / "report.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (out_dir / "report.md").write_text(
            render_benchmark_report_markdown(payload), encoding="utf-8"
        )
        _install_benchmark_report_html(out_dir)
        _reports_progress_line(
            f"reports: wrote report.json, report.md, and report.html under {out_dir}",
            rp,
        )
        logger.info("Wrote benchmark reports under {d}", d=out_dir)
