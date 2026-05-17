"""Benchmark driver checklist review over changed files (post-run report)."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from kimi_cli.benchmark.config_merge import load_driver_config_from_env
from kimi_cli.benchmark.driver_client import (
    call_driver_checklist_file_review,
    driver_checklist_file_messages,
)
from kimi_cli.benchmark.progress import emit_benchmark_progress
from kimi_cli.benchmark.reports_progress import BenchmarkReportsProgress
from kimi_cli.benchmark.types import ChecklistFileReviewPayload, DriverLLMConfig
from kimi_cli.benchmark.validate_runner import resolve_requirement_checklist_path
from kimi_cli.utils.logging import logger


def _checklist_progress_line(msg: str, rp: BenchmarkReportsProgress | None) -> None:
    if rp is not None and rp.active:
        logger.info("benchmark {m}", m=msg)
    else:
        emit_benchmark_progress(msg)


def _checklist_skip_rich(rp: BenchmarkReportsProgress | None, reason: str) -> None:
    if rp is not None and rp.active:
        rp.checklist_skip(reason)


# Hello-world: HW-BF-NN; SillyTavern validate: ST-BB-NN (extend tuple for new bundles).
_CHECKLIST_ID_RE = re.compile(r"\*\*((?:HW-BF|ST-BB)-\d{2})\*\*")
_CHECKLIST_ID_FALLBACK_RE = re.compile(r"\b((?:HW-BF|ST-BB)-\d{2})\b")

# When present as an exact ### line, content at/after this heading is excluded from percent.
CHECKLIST_SCORING_BOUNDARY_HEADING = "### 评审约束（不计入 checklist 完成度）"


def _checklist_source_label(*, sandbox: Path, checklist_path: Path) -> str:
    try:
        checklist_path.resolve().relative_to(sandbox.resolve())
    except ValueError:
        return "validate_bundle"
    else:
        return "sandbox"


def driver_base_url_for_log(base_url: str) -> str:
    """Safe log label for driver base URL (no secrets)."""
    u = (base_url or "").strip()
    if not u:
        return "(empty)"
    if "://" not in u:
        u = "https://" + u
    p = urlparse(u)
    tail = (p.path or "").rstrip("/")
    return f"{p.scheme}://{p.netloc}{tail}" if tail else f"{p.scheme}://{p.netloc}"


_BLOCK_SUFFIX = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".pyc",
    ".pyo",
    ".so",
    ".dll",
    ".exe",
    ".bin",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
}

# Hard cap on file excerpt characters sent to the driver (per file, after read_file_excerpt).
CHECKLIST_EXCERPT_CHAR_HARD_CAP = 48_000

# Suffixes excluded from per-file checklist driver review (diff paths only; rubric MD is separate).
# Markdown docs are not used for completion aggregation — judge from code/config/scripts.
CHECKLIST_DRIVER_SKIP_REVIEW_SUFFIXES: frozenset[str] = frozenset({".md"})


def _env_int(name: str, default: int) -> int:
    v = os.environ.get(name, "").strip()
    if v.isdigit():
        return max(1, int(v))
    return default


def apply_excerpt_char_cap(excerpt: str) -> str:
    """Match production: cap very long UTF-8 excerpts before building the driver user message."""
    if len(excerpt) <= CHECKLIST_EXCERPT_CHAR_HARD_CAP:
        return excerpt
    return excerpt[:CHECKLIST_EXCERPT_CHAR_HARD_CAP] + "\n…(truncated for driver context)"


def checklist_limits_from_env() -> tuple[int, int, int]:
    """Return (max_files, max_bytes_per_file, max_checklist_chars)."""
    return (
        _env_int("KIMI_BENCHMARK_CHECKLIST_MAX_FILES", 20),
        _env_int("KIMI_BENCHMARK_CHECKLIST_MAX_BYTES", 100_000),
        _env_int("KIMI_BENCHMARK_CHECKLIST_MAX_CHARS", 12_000),
    )


_REPORTS_CHECKLIST_CONCURRENCY_CAP = 32


def reports_max_concurrency_from_env() -> int:
    """Max concurrent checklist driver HTTP when CLI does not override (default 1)."""
    raw = os.environ.get("KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY", "").strip()
    if not raw:
        return 1
    try:
        n = int(raw)
    except ValueError:
        return 1
    if n < 1:
        return 1
    return min(n, _REPORTS_CHECKLIST_CONCURRENCY_CAP)


def resolve_reports_max_concurrency(explicit: int | None) -> int:
    """CLI wins over env; both clamped to [1, cap]."""
    if explicit is not None:
        return max(1, min(_REPORTS_CHECKLIST_CONCURRENCY_CAP, explicit))
    return reports_max_concurrency_from_env()


def split_checklist_for_scoring(full_md: str) -> tuple[str, str]:
    """Return (scoring_section, from_boundary_heading_inclusive).

    If the boundary heading is absent, the whole file is scoring and the suffix is empty.
    """
    lines = full_md.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == CHECKLIST_SCORING_BOUNDARY_HEADING:
            before = "\n".join(lines[:i])
            after = "\n".join(lines[i:])
            return (before, after)
    return (full_md, "")


def extract_expected_checklist_ids(checklist_md: str) -> list[str]:
    """Stable IDs from the full ``requirement-checklist.md`` (scoring + constraint rows)."""
    return _extract_checklist_ids_ordered(checklist_md)


def extract_scoring_checklist_ids(full_md: str) -> list[str]:
    """IDs that contribute to ``checklist_completion_percent`` / aggregate missing list."""
    scoring, _ = split_checklist_for_scoring(full_md)
    return _extract_checklist_ids_ordered(scoring)


def _extract_checklist_ids_ordered(checklist_md: str) -> list[str]:
    found = _CHECKLIST_ID_RE.findall(checklist_md)
    if not found:
        found = _CHECKLIST_ID_FALLBACK_RE.findall(checklist_md)
    seen: set[str] = set()
    out: list[str] = []
    for i in found:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _norm_rel(p: str) -> str:
    return p.replace("\\", "/")


def collect_review_candidates(sandbox: Path, diff_summary: dict[str, Any]) -> list[str]:
    """Paths relative to sandbox: union of diff paths and per-file rows, blacklist-filtered.

    Uses ``review_paths_raw`` plus paths from ``per_file_all`` (preferred) and ``per_file``.
    Skips ``.md`` diff paths, binary-ish suffixes (``_BLOCK_SUFFIX``), ``.kimi-benchmark/``,
    and ``__pycache__`` so checklist completion is judged from implementation files;
    ``requirement-checklist.md`` is still loaded as rubric elsewhere.
    """
    raw = diff_summary.get("review_paths_raw")
    if not isinstance(raw, list):
        raw = []
    also: list[str] = []
    for key in ("per_file_all", "per_file"):
        for row in diff_summary.get(key) or []:
            if isinstance(row, dict) and row.get("path"):
                also.append(str(row["path"]))
    merged = sorted(set(str(p) for p in raw if p) | set(also))
    max_files, _, _ = checklist_limits_from_env()
    out: list[str] = []
    for rel in merged:
        n = _norm_rel(rel)
        if n.startswith(".kimi-benchmark/") or "/.kimi-benchmark/" in n:
            continue
        low = n.lower()
        if "__pycache__" in low or low.endswith(".pyc"):
            continue
        suf = Path(n).suffix.lower()
        if suf in _BLOCK_SUFFIX:
            continue
        if suf in CHECKLIST_DRIVER_SKIP_REVIEW_SUFFIXES:
            continue
        p = sandbox / rel
        try:
            if not p.is_file():
                continue
        except OSError:
            continue
        out.append(rel)
        if len(out) >= max_files:
            break
    return out


def read_file_excerpt(
    sandbox: Path,
    rel: str,
    *,
    max_bytes: int,
) -> tuple[str | None, str | None]:
    """Return (utf8_excerpt_or_none, skip_reason_or_none)."""
    try:
        sandbox_r = sandbox.resolve()
        path = (sandbox_r / rel).resolve()
        path.relative_to(sandbox_r)
    except (OSError, ValueError):
        return None, "not_a_file_or_escape"
    if not path.is_file():
        return None, "not_a_file_or_escape"
    try:
        size = path.stat().st_size
    except OSError:
        return None, "stat_error"
    if size > max_bytes:
        return None, f"too_large_bytes={size}"
    try:
        raw = path.read_bytes()
    except OSError:
        return None, "read_error"
    if b"\x00" in raw[:4096]:
        return None, "binary_null"
    text = raw.decode("utf-8", errors="replace")
    return text, None


def aggregate_checklist_results(
    *,
    expected_ids: list[str],
    per_file: list[dict[str, Any]],
) -> dict[str, Any]:
    """Merge per-file driver items into per-ID status."""
    by_id: dict[str, dict[str, Any]] = {
        i: {"satisfied": None, "evidence": [], "files": []} for i in expected_ids
    }
    errors: list[str] = []

    for entry in per_file:
        path = str(entry.get("path", ""))
        st = entry.get("status")
        if st == "error":
            err = entry.get("error")
            if err:
                errors.append(f"{path}: {err}")
            continue
        payload = entry.get("harness")
        if not isinstance(payload, dict):
            continue
        items = payload.get("items")
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            cid = str(it.get("id", "")).strip()
            if cid not in by_id:
                continue
            sat = it.get("satisfied")
            ev = it.get("evidence")
            if isinstance(sat, bool):
                prev = by_id[cid]["satisfied"]
                if prev is None:
                    by_id[cid]["satisfied"] = sat
                else:
                    by_id[cid]["satisfied"] = prev and sat
            if isinstance(ev, str) and ev.strip():
                by_id[cid]["evidence"].append(f"{path}: {ev.strip()[:300]}")
            by_id[cid]["files"].append(path)

    missing: list[str] = []
    satisfied_n = 0
    false_n = 0
    for cid in expected_ids:
        s = by_id[cid]["satisfied"]
        if s is None:
            missing.append(cid)
        elif s:
            satisfied_n += 1
        else:
            false_n += 1

    total = len(expected_ids)
    pct = round(100.0 * satisfied_n / total, 2) if total > 0 else None
    return {
        "expected_ids": expected_ids,
        "per_id": by_id,
        "satisfied_count": satisfied_n,
        "false_count": false_n,
        "missing_review_ids": missing,
        "percent": pct,
        "errors": errors,
    }


async def run_checklist_driver_review(
    *,
    sandbox: Path,
    diff_summary: dict[str, Any],
    cfg: DriverLLMConfig,
    reports_progress: BenchmarkReportsProgress | None = None,
    reports_max_concurrency: int | None = None,
) -> dict[str, Any]:
    """Run per-file driver reviews; returns JSON-serializable block."""
    checklist_path = resolve_requirement_checklist_path(sandbox)
    raws = diff_summary.get("review_paths_raw") or []
    n_raw = len(raws) if isinstance(raws, list) else 0
    logger.info(
        "checklist driver review: sandbox={s} diff_status={ds} review_paths_source={src} "
        "review_paths_raw_count={n}",
        s=sandbox.resolve(),
        ds=diff_summary.get("status"),
        src=diff_summary.get("review_paths_source"),
        n=n_raw,
    )
    if diff_summary.get("status") != "ok":
        logger.warning(
            "checklist driver review skipped: diff_summary not ok detail={d}",
            d=diff_summary.get("detail"),
        )
        _checklist_progress_line(
            f"checklist: skipped — git diff not ok detail={diff_summary.get('detail')!s}"[:200],
            reports_progress,
        )
        _checklist_skip_rich(reports_progress, "git diff not ok")
        return {
            "status": "skipped",
            "detail": "git diff_summary not ok; cannot list review paths",
            "driver_model": cfg.model,
        }
    if checklist_path is None or not checklist_path.is_file():
        logger.warning(
            "checklist driver review skipped: no requirement-checklist.md "
            "(validate_bundle/DOCUMENTS or sandbox/DOCUMENTS)",
        )
        _checklist_progress_line(
            "checklist: skipped — no requirement-checklist.md", reports_progress
        )
        _checklist_skip_rich(reports_progress, "no requirement-checklist.md")
        return {
            "status": "skipped",
            "detail": (
                "missing requirement-checklist.md "
                "(expected validate_bundle/DOCUMENTS or sandbox/DOCUMENTS)"
            ),
            "driver_model": cfg.model,
        }

    checklist_src = _checklist_source_label(sandbox=sandbox, checklist_path=checklist_path)
    logger.info(
        "checklist driver: resolved checklist_path={p} source={src}",
        p=checklist_path.resolve(),
        src=checklist_src,
    )

    _, max_bytes, max_cl_chars = checklist_limits_from_env()
    logger.info(
        "checklist driver limits: max_bytes_per_file={b} max_checklist_chars={c}",
        b=max_bytes,
        c=max_cl_chars,
    )
    checklist_raw = checklist_path.read_text(encoding="utf-8", errors="replace")
    scoring_full, _constraint = split_checklist_for_scoring(checklist_raw)
    scoring_ids = _extract_checklist_ids_ordered(scoring_full)
    allowed_ids = extract_expected_checklist_ids(checklist_raw)
    checklist_md = checklist_raw
    checklist_truncated = len(checklist_md) > max_cl_chars
    if checklist_truncated:
        checklist_md = checklist_md[:max_cl_chars] + "\n…(truncated)"

    if not scoring_ids:
        logger.warning(
            "checklist driver review skipped: no scoring checklist IDs in requirement-checklist.md"
        )
        _checklist_progress_line(
            "checklist: skipped — no scoring checklist IDs in requirement-checklist.md",
            reports_progress,
        )
        _checklist_skip_rich(reports_progress, "no checklist IDs")
        return {
            "status": "skipped",
            "detail": "no recognized scoring checklist IDs (before review-constraint heading)",
            "driver_model": cfg.model,
        }

    candidates = collect_review_candidates(sandbox, diff_summary)
    logger.info(
        "checklist driver candidates: count={n} scoring_ids={ids} paths={paths}",
        n=len(candidates),
        ids=scoring_ids,
        paths=candidates[:80],
    )
    if not candidates:
        logger.warning("checklist driver review skipped: no eligible files after filters")
        _checklist_progress_line(
            "checklist: skipped — no eligible files after filters",
            reports_progress,
        )
        _checklist_skip_rich(reports_progress, "no eligible files")
        return {
            "status": "skipped",
            "detail": "no eligible files to review (after filters)",
            "driver_model": cfg.model,
            "checklist_scoring_ids": scoring_ids,
            "checklist_allowed_ids": allowed_ids,
        }

    total = len(candidates)
    concurrency = resolve_reports_max_concurrency(reports_max_concurrency)
    if reports_progress is not None and reports_progress.active:
        reports_progress.checklist_init(total, slots=concurrency)
    else:
        emit_benchmark_progress(f"checklist: driver review starting for {total} file(s)")

    logger.info(
        "checklist driver max concurrency={n} (checklist HTTP only; validate stays serial)",
        n=concurrency,
    )

    slot_queue: asyncio.Queue[int] = asyncio.Queue()
    for slot_i in range(concurrency):
        slot_queue.put_nowait(slot_i)

    stderr_guard: asyncio.Lock | None = asyncio.Lock() if concurrency > 1 else None

    async def _stderr_notify(proc: Callable[[], None]) -> None:
        if stderr_guard is None:
            proc()
            return
        async with stderr_guard:
            proc()

    sem = asyncio.Semaphore(concurrency)

    async def _review_one(idx: int, rel: str) -> tuple[int, dict[str, Any]]:
        async with sem:
            excerpt, skip = await asyncio.to_thread(
                read_file_excerpt,
                sandbox,
                rel,
                max_bytes=max_bytes,
            )
            if excerpt is not None:
                excerpt = apply_excerpt_char_cap(excerpt)
            if excerpt is None:

                def _skip_msg() -> None:
                    if reports_progress is not None and reports_progress.active:
                        reports_progress.checklist_file_skipped_no_http(idx, total, rel)
                    else:
                        emit_benchmark_progress(
                            f"checklist: [{idx}/{total}] skipped (no excerpt) path={rel}"
                        )

                await _stderr_notify(_skip_msg)
                return (
                    idx,
                    {
                        "path": rel,
                        "status": "skipped",
                        "error": skip or "skipped",
                        "harness": None,
                    },
                )

            slot = await slot_queue.get()
            try:

                def _start_msg() -> None:
                    if reports_progress is not None and reports_progress.active:
                        reports_progress.checklist_slot_start(slot, idx, total, rel)
                    else:
                        emit_benchmark_progress(
                            f"checklist: [{idx}/{total}] driver HTTP starting path={rel}"
                        )

                await _stderr_notify(_start_msg)

                sys_m, usr_m = driver_checklist_file_messages(
                    checklist_md=checklist_md,
                    expected_ids=scoring_ids,
                    rel_path=rel,
                    file_excerpt=excerpt,
                    allowed_checklist_ids=allowed_ids,
                )
                logger.info(
                    "checklist driver HTTP request: path={p} system_chars={sc} "
                    "user_chars={uc} excerpt_chars={ec}",
                    p=rel,
                    sc=len(sys_m),
                    uc=len(usr_m),
                    ec=len(excerpt),
                )
                ok_flag: bool
                etype_name = "Exception"
                try:
                    payload: ChecklistFileReviewPayload = await call_driver_checklist_file_review(
                        system=sys_m,
                        user=usr_m,
                        cfg=cfg,
                    )
                    logger.info(
                        "checklist driver HTTP ok: path={p} items_returned={n}",
                        p=rel,
                        n=len(payload.items),
                    )
                    row = {
                        "path": rel,
                        "status": "ok",
                        "harness": payload.model_dump(mode="json"),
                        "error": None,
                    }
                    ok_flag = True
                except Exception as e:
                    err_msg = str(e)
                    etype_name = type(e).__name__
                    if isinstance(e, httpx.HTTPStatusError):
                        try:
                            resp = e.response
                            if resp is not None:
                                prev = (resp.text or "")[:2000]
                                if prev.strip():
                                    err_msg = (
                                        f"{err_msg}\n--- response body (truncated) ---\n{prev}"
                                    )
                        except Exception:
                            pass
                    logger.warning(
                        "checklist driver failed for {p}: {etype}: {e}",
                        p=rel,
                        etype=etype_name,
                        e=e,
                    )
                    row = {
                        "path": rel,
                        "status": "error",
                        "harness": None,
                        "error": err_msg[:4000],
                    }
                    ok_flag = False

                def _end_msg() -> None:
                    if reports_progress is not None and reports_progress.active:
                        reports_progress.checklist_slot_end(slot, idx, total, rel, ok=ok_flag)
                    elif ok_flag:
                        emit_benchmark_progress(
                            f"checklist: [{idx}/{total}] driver HTTP ok path={rel}"
                        )
                    else:
                        emit_benchmark_progress(
                            f"checklist: [{idx}/{total}] driver HTTP error path={rel} "
                            f"etype={etype_name}"
                        )

                await _stderr_notify(_end_msg)
                return (idx, row)
            finally:
                slot_queue.put_nowait(slot)

    indexed = await asyncio.gather(
        *(_review_one(i, rel) for i, rel in enumerate(candidates, start=1))
    )
    per_file = [row for _, row in sorted(indexed, key=lambda p: p[0])]

    agg = aggregate_checklist_results(expected_ids=scoring_ids, per_file=per_file)
    return {
        "status": "ok",
        "driver_model": cfg.model,
        "checklist_path": str(checklist_path.resolve()),
        "checklist_source": checklist_src,
        "review_paths_source": diff_summary.get("review_paths_source"),
        "files_requested": len(candidates),
        "per_file": per_file,
        "aggregate": agg,
        "checklist_scoring_ids": scoring_ids,
        "checklist_allowed_ids": allowed_ids,
    }


def measure_checklist_driver_prompt_sizes(*, sandbox: Path) -> dict[str, Any]:
    """Compute per-file driver prompt sizes (no API).

    Mirrors ``run_checklist_driver_review`` prep.
    """
    from kimi_cli.benchmark.reporting import collect_git_worktree_diff

    checklist_path = resolve_requirement_checklist_path(sandbox)
    if checklist_path is None or not checklist_path.is_file():
        return {"status": "missing_checklist", "sandbox": str(sandbox.resolve())}

    _, max_bytes, max_cl_chars = checklist_limits_from_env()
    checklist_raw = checklist_path.read_text(encoding="utf-8", errors="replace")
    checklist_raw_chars = len(checklist_raw)
    scoring_full, _constraint = split_checklist_for_scoring(checklist_raw)
    scoring_ids = _extract_checklist_ids_ordered(scoring_full)
    allowed_ids = extract_expected_checklist_ids(checklist_raw)
    checklist_md = checklist_raw
    checklist_truncated = len(checklist_md) > max_cl_chars
    if checklist_truncated:
        checklist_md = checklist_md[:max_cl_chars] + "\n…(truncated)"

    diff_summary = collect_git_worktree_diff(sandbox)
    candidates = collect_review_candidates(sandbox, diff_summary)
    checklist_src = _checklist_source_label(sandbox=sandbox, checklist_path=checklist_path)

    rows: list[dict[str, Any]] = []
    for rel in candidates:
        excerpt, skip = read_file_excerpt(sandbox, rel, max_bytes=max_bytes)
        if excerpt is None:
            rows.append({"path": rel, "skipped": True, "reason": skip})
            continue
        excerpt = apply_excerpt_char_cap(excerpt)
        excerpt_chars_after_cap = len(excerpt)
        sys_m, usr_m = driver_checklist_file_messages(
            checklist_md=checklist_md,
            expected_ids=scoring_ids,
            rel_path=rel,
            file_excerpt=excerpt,
            allowed_checklist_ids=allowed_ids,
        )
        s_len, u_len = len(sys_m), len(usr_m)
        total = s_len + u_len
        rows.append(
            {
                "path": rel,
                "skipped": False,
                "excerpt_chars_after_cap": excerpt_chars_after_cap,
                "system_chars": s_len,
                "user_chars": u_len,
                "total_chars": total,
                "total_bytes_utf8": len(sys_m.encode("utf-8")) + len(usr_m.encode("utf-8")),
                "approx_tokens_chars_div_4": total // 4,
            }
        )

    reviews = [r for r in rows if not r.get("skipped")]
    max_u = max((int(r["user_chars"]) for r in reviews), default=0)
    max_t = max((int(r["total_chars"]) for r in reviews), default=0)
    sum_t = sum(int(r["total_chars"]) for r in reviews)
    return {
        "status": "ok",
        "sandbox": str(sandbox.resolve()),
        "checklist_path": str(checklist_path.resolve()),
        "checklist_source": checklist_src,
        "diff_status": diff_summary.get("status"),
        "review_paths_source": diff_summary.get("review_paths_source"),
        "checklist_raw_chars": checklist_raw_chars,
        "checklist_truncated": checklist_truncated,
        "max_cl_chars": max_cl_chars,
        "max_bytes_per_file": max_bytes,
        "excerpt_char_cap": CHECKLIST_EXCERPT_CHAR_HARD_CAP,
        "expected_ids_count": len(scoring_ids),
        "allowed_ids_count": len(allowed_ids),
        "candidates_count": len(candidates),
        "reviewable_files": len(reviews),
        "max_user_chars": max_u,
        "max_total_chars_per_request": max_t,
        "sum_total_chars_all_requests": sum_t,
        "rows": rows,
    }


def run_checklist_driver_review_sync(
    *,
    sandbox: Path,
    diff_summary: dict[str, Any],
    driver_cfg_present: bool,
    reports_progress: BenchmarkReportsProgress | None = None,
    reports_max_concurrency: int | None = None,
) -> tuple[dict[str, Any], float | None]:
    """Sync entry for ``write_benchmark_reports``; returns (block, percent_or_none)."""
    if not driver_cfg_present:
        _checklist_skip_rich(reports_progress, "no driver key")
        _checklist_progress_line(
            "checklist: skipped — BENCHMARK_DRIVER_API_KEY not set (sync)",
            reports_progress,
        )
        return (
            {
                "status": "skipped",
                "detail": "BENCHMARK_DRIVER_API_KEY not set",
            },
            None,
        )
    cfg = load_driver_config_from_env()
    if cfg is None:
        _checklist_skip_rich(reports_progress, "driver config unavailable")
        _checklist_progress_line(
            "checklist: skipped — driver config unavailable (sync)",
            reports_progress,
        )
        return (
            {
                "status": "skipped",
                "detail": "driver config unavailable",
            },
            None,
        )

    logger.info(
        "checklist driver config: model={m} base_url={b} provider={p} temperature={temp} "
        "timeout_s={t} max_retries={r}",
        m=cfg.model,
        b=driver_base_url_for_log(cfg.base_url),
        p=cfg.provider_type,
        temp=cfg.temperature,
        t=cfg.timeout_s,
        r=cfg.max_retries,
    )

    _checklist_progress_line(
        f"checklist: sync entry running asyncio driver model={cfg.model} "
        f"base_url={driver_base_url_for_log(cfg.base_url)}",
        reports_progress,
    )
    block = asyncio.run(
        run_checklist_driver_review(
            sandbox=sandbox,
            diff_summary=diff_summary,
            cfg=cfg,
            reports_progress=reports_progress,
            reports_max_concurrency=reports_max_concurrency,
        )
    )
    pct = None
    agg = block.get("aggregate")
    if isinstance(agg, dict) and isinstance(agg.get("percent"), (int, float)):
        pct = float(agg["percent"])
    n_err = sum(
        1
        for row in (block.get("per_file") or [])
        if isinstance(row, dict) and row.get("status") == "error"
    )
    logger.info(
        "checklist driver review finished: block_status={st} percent={pct} "
        "per_file_rows={n} errors={e}",
        st=block.get("status"),
        pct=pct,
        n=len(block.get("per_file") or []),
        e=n_err,
    )
    _checklist_progress_line(
        f"checklist: sync finished status={block.get('status')} percent={pct} "
        f"per_file_rows={len(block.get('per_file') or [])} errors={n_err}",
        reports_progress,
    )
    return block, pct
