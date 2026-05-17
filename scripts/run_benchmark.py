#!/usr/bin/env python3
"""Build with uv, then run ``kimi benchmark run`` or resume ``kimi`` in an existing sandbox.

**New run:** ``-t`` and ``-d``. ``kimi benchmark run`` already runs validate + writes
``report.json`` in the same process after the subject finishes; pass ``--post-reports`` to
also run ``kimi benchmark reports <sandbox>`` from this script (extra full validate; use as a
safety net if the inner step failed before writing reports).

**Resume:** ``-r <session-id>``; sandbox = cwd if it has ``.kimi-benchmark/merged-config.toml``,
else ``--sandbox``.

Run from repo root with ``uv run python`` so ``kimi_cli`` imports resolve::

    uv run python scripts/run_benchmark.py -t hello-world -d D:/benchmark-runs
    cd benchmarks/benchmark-bench-gpt-4.1-high
    uv run python scripts/run_benchmark.py -r fd462f99-80c8-4d1a-97d0-a58f708c1a5d
    uv run python scripts/run_benchmark.py -r <uuid> --sandbox path/to/sandbox --max-steps 100
    uv run python scripts/run_benchmark.py -r <uuid> --sandbox path/to/sandbox \\
        --continue-prompt "请继续完成任务"
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from kimi_cli.benchmark.config_merge import (
    benchmark_run_model_slug,
    benchmark_run_project_name,
    benchmark_run_reasoning_effort,
    benchmark_run_thinking_mode,
)
from kimi_cli.benchmark.dotenv_loader import load_benchmark_dotenv
from kimi_cli.benchmark.sandbox import sanitize_segment


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parent.parent


def resolve_template(repo: Path, template: str) -> Path:
    """Absolute path, repo-relative path, or short name under benchmark-project-template."""
    raw = Path(template).expanduser()
    if raw.is_absolute():
        p = raw.resolve()
        if p.is_dir():
            return p
        raise SystemExit(f"Template path is not a directory: {p}")

    rel = (repo / raw).resolve()
    if rel.is_dir():
        return rel

    under = (repo / "benchmark-project-template" / template).resolve()
    if under.is_dir():
        return under

    raise SystemExit(
        f"Template not found: {template!r}\n"
        f"Tried: {rel}\n"
        f"      {under}\n"
        "Use a path to a template directory or a name like ``hello-world``."
    )


def default_requirements(template_dir: Path) -> Path:
    p = template_dir / "DOCUMENTS" / "requirement-document.md"
    if p.is_file():
        return p
    raise SystemExit(f"Default requirements file missing: {p}\nPass --requirements explicitly.")


def run_uv_sync(repo: Path, *, frozen: bool) -> None:
    cmd = ["uv", "sync", "--all-extras", "--all-packages"]
    if frozen:
        cmd.append("--frozen")
    print("+", " ".join(cmd), file=sys.stderr)
    subprocess.run(cmd, cwd=repo, check=True)


def benchmark_sandbox_prefix(
    *,
    project_name: str,
    model_slug: str,
    reasoning_effort: str,
) -> str:
    """Directory name prefix under dest_parent (matches ``prepare_sandbox`` naming)."""
    return "-".join(
        [
            "benchmark",
            sanitize_segment(project_name),
            sanitize_segment(model_slug),
            sanitize_segment(reasoning_effort),
        ]
    )


def find_latest_benchmark_sandbox(
    dest_parent: Path,
    *,
    project_name: str,
    model_slug: str,
    reasoning_effort: str,
) -> Path | None:
    """Pick the newest ``benchmark-{p}-{m}-{e}-*/`` that has ``.kimi-benchmark/state.json``."""
    prefix = benchmark_sandbox_prefix(
        project_name=project_name,
        model_slug=model_slug,
        reasoning_effort=reasoning_effort,
    )
    prefix_dash = prefix + "-"
    if not dest_parent.is_dir():
        return None
    best: tuple[float, Path] | None = None
    for p in dest_parent.iterdir():
        if not p.is_dir() or not p.name.startswith(prefix_dash):
            continue
        state = p / ".kimi-benchmark" / "state.json"
        if not state.is_file():
            continue
        try:
            mt = state.stat().st_mtime
        except OSError:
            continue
        if best is None or mt > best[0]:
            best = (mt, p)
    return best[1] if best else None


def run_kimi_benchmark_reports(repo: Path, sandbox: Path, *, dry_run: bool) -> int:
    cmd = ["uv", "run", "kimi", "benchmark", "reports", str(sandbox)]
    print("+", " ".join(cmd), file=sys.stderr)
    if dry_run:
        return 0
    proc = subprocess.run(cmd, cwd=repo)
    return int(proc.returncode)


def print_report_html_hint(sandbox: Path, *, dry_run: bool) -> None:
    report_html = sandbox / ".kimi-benchmark" / "report.html"
    if dry_run:
        print(f"[run_benchmark] Report HTML would be written to: {report_html}", file=sys.stderr)
        return
    if report_html.is_file():
        print(f"[run_benchmark] Report HTML: {report_html}", file=sys.stderr)
    else:
        print(
            f"[run_benchmark] Report HTML not found after reports step: {report_html}",
            file=sys.stderr,
        )


def run_kimi_benchmark(
    repo: Path,
    *,
    template: Path,
    dest_parent: Path,
    project_name: str,
    model_slug: str,
    reasoning_effort: str,
    thinking_mode: str,
    requirements: Path,
    max_steps: int | None,
    config_file: Path | None,
    dry_run: bool,
) -> int:
    dest_parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "uv",
        "run",
        "kimi",
        "benchmark",
        "run",
        "--template",
        str(template),
        "--dest-parent",
        str(dest_parent),
        "--project-name",
        project_name,
        "--model-slug",
        model_slug,
        "--reasoning-effort",
        reasoning_effort,
        "--thinking-mode",
        thinking_mode,
        "--requirements",
        str(requirements),
    ]
    if max_steps is not None:
        cmd.extend(["--max-steps", str(max_steps)])
    if config_file is not None:
        cmd.extend(["--config-file", str(config_file)])

    print("+", " ".join(cmd), file=sys.stderr)
    if dry_run:
        return 0
    proc = subprocess.run(cmd, cwd=repo)
    return int(proc.returncode)


def _validate_resume_sandbox(sandbox: Path) -> Path:
    bench = sandbox / ".kimi-benchmark"
    merged = bench / "merged-config.toml"
    if not merged.is_file():
        raise SystemExit(
            f"Not a benchmark sandbox (missing {merged}). "
            f"Use ``--sandbox`` or ``cd`` into the sandbox root."
        )
    return sandbox.resolve()


def _ensure_mcp_empty(sandbox: Path) -> Path:
    p = sandbox / ".kimi-benchmark" / "mcp-empty.json"
    if not p.is_file():
        p.write_text('{"mcpServers": {}}\n', encoding="utf-8")
    return p


RESUME_DEFAULT_CONTINUE_PROMPT = "请继续完成任务"


def _resume_continue_prompt(raw: str | None) -> str:
    """Resume mode: default message when ``--continue-prompt`` is omitted or whitespace-only."""
    if raw is None:
        return RESUME_DEFAULT_CONTINUE_PROMPT
    stripped = raw.strip()
    return stripped if stripped else RESUME_DEFAULT_CONTINUE_PROMPT


def _max_steps_for_resume(sandbox: Path, cli_max: int | None) -> int:
    if cli_max is not None:
        return max(1, cli_max)
    state = sandbox / ".kimi-benchmark" / "state.json"
    if state.is_file():
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
            n = int(data.get("max_subject_steps", 0))
            if n >= 1:
                return n
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
    return 100


def run_kimi_resume(
    repo: Path,
    *,
    sandbox: Path,
    session_id: str,
    max_steps: int,
    continue_prompt: str,
    dry_run: bool,
) -> int:
    sandbox = _validate_resume_sandbox(sandbox)
    mcp_empty = _ensure_mcp_empty(sandbox)
    jsonl = sandbox / ".kimi-benchmark" / "subject-context.jsonl"
    cmd = [
        "uv",
        "run",
        "kimi",
        "--work-dir",
        str(sandbox),
        "--config-file",
        str(sandbox / ".kimi-benchmark" / "merged-config.toml"),
        "--mcp-config-file",
        str(mcp_empty),
        "--yolo",
        "--benchmark",
        "--benchmark-max-subject-steps",
        str(max_steps),
        "--benchmark-context-jsonl",
        str(jsonl),
        "-r",
        session_id,
        "--prompt",
        continue_prompt,
    ]
    print("+", " ".join(cmd), file=sys.stderr)
    if dry_run:
        return 0
    proc = subprocess.run(cmd, cwd=repo)
    return int(proc.returncode)


def resolve_optional_path(repo: Path, p: Path | None) -> Path | None:
    if p is None:
        return None
    q = p.expanduser()
    return q.resolve() if q.is_absolute() else (repo / q).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Kimi CLI repo root (default: parent of scripts/).",
    )
    parser.add_argument(
        "--resume",
        "-r",
        metavar="SESSION_ID",
        default=None,
        help=(
            "Resume Kimi in an existing sandbox (does not run ``benchmark run``). "
            "Sandbox: ``--sandbox`` or cwd if it contains ``.kimi-benchmark/merged-config.toml``."
        ),
    )
    parser.add_argument(
        "--sandbox",
        "-s",
        type=Path,
        default=None,
        help="Sandbox root for ``--resume`` (default: current directory).",
    )
    parser.add_argument(
        "--template",
        "-t",
        default=None,
        help=(
            "Template directory (new run only): absolute, repo-relative, or short name under "
            "benchmark-project-template/."
        ),
    )
    parser.add_argument(
        "--dest-parent",
        "-d",
        type=Path,
        default=None,
        help="Sandbox parent directory (new run only).",
    )
    parser.add_argument(
        "--project-name",
        "-p",
        default=None,
        help="Sandbox ``-p`` (default: env BENCHMARK_RUN_PROJECT_NAME, else bench).",
    )
    parser.add_argument(
        "--model-slug",
        "-m",
        default=None,
        help=(
            "Sandbox ``-m`` (default: env BENCHMARK_SUBJECT_MODEL, "
            "else BENCHMARK_RUN_MODEL_SLUG, else gpt-4.1)."
        ),
    )
    parser.add_argument(
        "--reasoning-effort",
        "-e",
        default=None,
        help="Sandbox ``-e`` (default: env BENCHMARK_RUN_REASONING_EFFORT, else high).",
    )
    parser.add_argument(
        "--thinking-mode",
        default=None,
        help=(
            "Sandbox ``--thinking-mode`` (default: env BENCHMARK_THINKING_MODE, else openai). "
            "Use ``deepseek`` for DeepSeek thinking-mode extra_body."
        ),
    )
    parser.add_argument(
        "--requirements",
        type=Path,
        default=None,
        help="Requirements markdown path for new runs (default: template DOCUMENTS/…).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="New run: benchmark ``--max-steps``. Resume: benchmark max subject steps cap.",
    )
    parser.add_argument(
        "--config-file",
        type=Path,
        default=None,
        help="Optional base Kimi config TOML (new run only).",
    )
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Skip ``uv sync`` before launching Kimi.",
    )
    parser.add_argument(
        "--frozen",
        action="store_true",
        help="Use ``uv sync --frozen`` when building.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print commands only; do not run uv sync or kimi.",
    )
    parser.add_argument(
        "--post-reports",
        action="store_true",
        help=(
            "New run only: after ``kimi benchmark run``, run ``kimi benchmark reports`` on the "
            "newest matching sandbox under ``-d`` (re-runs validate; optional safety net)."
        ),
    )
    parser.add_argument(
        "--continue-prompt",
        default=None,
        metavar="TEXT",
        help=(
            "Resume only: forwarded as ``kimi --prompt`` "
            "(one user turn then Shell exits that path). "
            f"Default when omitted: ``{RESUME_DEFAULT_CONTINUE_PROMPT}``."
        ),
    )
    args = parser.parse_args()

    repo = (args.repo_root or repo_root_from_script()).resolve()
    if not (repo / "pyproject.toml").is_file():
        raise SystemExit(f"Not a repo root (missing pyproject.toml): {repo}")

    load_benchmark_dotenv(repo)
    load_benchmark_dotenv(Path.cwd().resolve())

    if args.resume:
        sandbox = (args.sandbox or Path.cwd()).expanduser().resolve()
        if args.dest_parent is not None or args.template is not None:
            print(
                "Note: ``--template`` / ``--dest-parent`` are ignored when ``--resume`` is set.",
                file=sys.stderr,
            )
        load_benchmark_dotenv(sandbox)
        steps = _max_steps_for_resume(sandbox, args.max_steps)
        if not args.skip_build and not args.dry_run:
            run_uv_sync(repo, frozen=args.frozen)
        return run_kimi_resume(
            repo,
            sandbox=sandbox,
            session_id=args.resume.strip(),
            max_steps=steps,
            continue_prompt=_resume_continue_prompt(args.continue_prompt),
            dry_run=args.dry_run,
        )

    if not args.template or not args.dest_parent:
        raise SystemExit(
            "New run requires ``--template`` / ``-t`` and ``--dest-parent`` / ``-d``. "
            "To resume: ``--resume`` / ``-r <session-id>`` (optional ``--sandbox``; default cwd)."
        )

    template_dir = resolve_template(repo, args.template)
    req = args.requirements
    if req is None:
        req_path = default_requirements(template_dir)
    else:
        req_path = req.expanduser()
        if not req_path.is_absolute():
            req_path = (repo / req_path).resolve()
        if not req_path.is_file():
            raise SystemExit(f"Requirements file not found: {req_path}")

    dest_parent = args.dest_parent.expanduser().resolve()
    load_benchmark_dotenv(dest_parent)

    project_name = benchmark_run_project_name(args.project_name)
    model_slug = benchmark_run_model_slug(args.model_slug)
    reasoning_effort = benchmark_run_reasoning_effort(args.reasoning_effort)
    thinking_mode = benchmark_run_thinking_mode(args.thinking_mode)

    if not args.skip_build and not args.dry_run:
        run_uv_sync(repo, frozen=args.frozen)

    cfg = resolve_optional_path(repo, args.config_file)
    if cfg is not None and not cfg.is_file():
        raise SystemExit(f"Config file not found: {cfg}")

    ret = run_kimi_benchmark(
        repo,
        template=template_dir,
        dest_parent=dest_parent,
        project_name=project_name,
        model_slug=model_slug,
        reasoning_effort=reasoning_effort,
        thinking_mode=thinking_mode,
        requirements=req_path,
        max_steps=args.max_steps,
        config_file=cfg,
        dry_run=args.dry_run,
    )
    if not args.post_reports:
        return ret

    sandbox = find_latest_benchmark_sandbox(
        dest_parent,
        project_name=project_name,
        model_slug=model_slug,
        reasoning_effort=reasoning_effort,
    )
    if sandbox is None:
        print(
            "[run_benchmark] No benchmark sandbox matched under "
            f"{dest_parent} (expected benchmark-<project>-<model>-<effort>-<time>/); "
            "skip ``kimi benchmark reports``.",
            file=sys.stderr,
        )
        return ret

    print(f"[run_benchmark] Post-run reports: {sandbox}", file=sys.stderr)
    ret_reports = run_kimi_benchmark_reports(repo, sandbox, dry_run=args.dry_run)
    if ret_reports == 0:
        print_report_html_hint(sandbox, dry_run=args.dry_run)
    if ret != 0:
        return ret
    return ret_reports


if __name__ == "__main__":
    raise SystemExit(main())
