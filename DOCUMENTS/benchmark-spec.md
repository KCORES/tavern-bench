# Kimi CLI benchmark harness

## Config merge order

1. Base: `~/.kimi/config.toml` (or `--config-file` passed to `kimi benchmark run` before merge).
2. Overlay: `.env` / `.env.local` from the sandbox working tree (via `python-dotenv`).
3. Subject overlay: `BENCHMARK_SUBJECT_*` keys applied into the merged TOML written to `.kimi-benchmark/merged-config.toml`.
4. Highest: CLI flags on `kimi benchmark run` (e.g. `--max-steps` → `KIMI_BENCHMARK_MAX_SUBJECT_STEPS` for the child process).

Sandbox folder name `benchmark-<p>-<m>-<e>-<utc-time>` (trailing segment: UTC `isoformat` with spaces and colons replaced by `-`): **`--project-name` / `--model-slug` / `--reasoning-effort` override env.** If a flag is omitted, defaults are read **after** loading `.env` from cwd and `--dest-parent`: `-m` uses `BENCHMARK_SUBJECT_MODEL`, then `BENCHMARK_RUN_MODEL_SLUG`, then `gpt-4.1`. (`.env.example` is documentation only—not loaded by dotenv.)

## Child process environment

After `kimi benchmark run` re-execs Kimi:

- `KIMI_BENCHMARK_MODE=1` — enables counting wrapper, JSONL snapshots, inject queue, status line.
- `KIMI_BENCHMARK_MAX_SUBJECT_STEPS` — max subject **HTTP** `generate` calls.
- `KIMI_BENCHMARK_CONTEXT_JSONL` — append-only JSONL of `context_snapshot` lines (one JSON object per line).
- `KIMI_BENCHMARK_USE_GLOBAL_MCP` — if `1` / `true` / `yes`, the re-exec’d Kimi process **does** auto-load `~/.kimi/mcp.json` like normal `kimi`. Default benchmark behavior passes an empty MCP config file so **global MCP is skipped** (avoids broken optional servers such as `windows-camera`).
- `KIMI_BENCHMARK_DEBUG` — if `1` / `true` / `yes`, logs extra **benchmark-debug:** lines (orchestrator hook counters each turn). Default off.
- `KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY` — max parallel **checklist driver HTTP** requests during `write_benchmark_reports` (integer **1–32**, default **1**). Validate blackbox/performance stay serial. `kimi benchmark reports --max-concurrency` overrides when you run that CLI; the benchmark child’s final reports pass uses this env only.
- During validate/report, the process prints **`[benchmark] …`** lines to the **original stderr** (phase: `validate:*`, `reports:*`, `checklist:*`) so long `npm` or driver runs show progress even when agent bullets pause.

In interactive Shell, the bottom-right context line becomes **`{model} | {subject_http_steps}/{max} | {context…}`** (same `subject_http_steps` / max as the dim `[benchmark]` line above the input).

On the root `kimi` command (manual resume, etc.), the same three values can be set with **`--benchmark`**, **`--benchmark-max-subject-steps`**, **`--benchmark-context-jsonl`** instead of exporting env vars (CLI sets `os.environ` before startup).

## Driver JSON (v1)

Single-line JSON object:

| Field | Required | Values |
|-------|----------|--------|
| `verdict` | yes | `continue_coding` or `coding_complete_or_unclear` |
| `confidence` | no | number 0..1 |
| `reason` | no | short string (logs/reports only) |

Retries (timeouts, HTTP errors, invalid JSON, schema validation) use `BENCHMARK_DRIVER_*` in `.env.example`.

Driver HTTP calls use optional `BENCHMARK_DRIVER_USER_AGENT`: when set (non-empty after trim), it is sent as the `User-Agent` header on driver `chat/completions` requests.

## Resume / JSONL recovery

If a line fails `json.loads`, trust only lines **before** the bad line (see `kimi_cli.benchmark.checkpoint.read_valid_jsonl_prefix`).

## CLI

```bash
kimi benchmark run --template path/to/template --project-name MyProj --model-slug gpt-4.1 --reasoning-effort high -r path/to/requirements.md
```

See `kimi benchmark run --help` for `--dest-parent`, `--config-file`, `--max-steps`.

## Report artifacts (`report.json` / `report.md`)

Written under `.kimi-benchmark/` via `kimi_cli.benchmark.reporting.write_benchmark_reports`.

- **Normal exit:** the parent `kimi benchmark run` process calls `write_benchmark_reports` once after the re-exec’d child returns.
- **Manual re-evaluation:** `kimi benchmark reports <sandbox>` runs `write_benchmark_reports` again (validate bundle, diff, checklist, `api_efficiency`) without invoking the subject agent; prior `metrics` are read from existing `report.json` when present (`load_prior_benchmark_metrics`). Optional **`--max-concurrency N`** (1–32) or **`KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY`** limits parallel **checklist driver HTTP** per changed file; validate blackbox/performance stay serial. Default concurrency is **1**. The re-exec’d child’s final `write_benchmark_reports` uses env only (no CLI). For checklist + `diff_summary` only (no validate subprocesses), use `kimi benchmark checklist-review <sandbox>`.
- **Subject HTTP step cap:** while the child is still running, the post-turn orchestrator may call `write_benchmark_reports` once when `subject_http_steps` reaches `KIMI_BENCHMARK_MAX_SUBJECT_STEPS` (full validate bundle including blackbox/performance, then checklist and diff). It sets `state.json` → `step_limit_validate_done: true`. When the child eventually exits, the final `write_benchmark_reports` run **reuses** prior `blackbox` / `performance` **and** prior `checklist_driver_review` / `checklist_completion_percent` from `report.json` when present; it still refreshes `metrics`, `api_efficiency`, and `diff_summary`. If the first pass left no checklist block, the final pass runs checklist again. During long validate, Shell bullets may pause; **`[benchmark]`** lines on original stderr and `kimi.log` show progress.

| Key | Meaning |
|-----|---------|
| `metrics` | Raw `BenchmarkMetrics.snapshot()`: HTTP step count, tool tallies, per-step latencies, token sums from each completed subject `kosong.step` (wall time includes retries). |
| `api_efficiency` | Derived latency stats (min/max/avg/p50 in ms) and token rates (`tokens_per_wall_second`, `tokens_per_recorded_step`, cache-read ratio). |
| `diff_summary` | If `.git` exists: `git diff --numstat HEAD` (uncommitted only) + `git status --porcelain`, plus when `HEAD~1` exists `last_commit_vs_parent` (`git diff --numstat HEAD~1 HEAD`) and `recent_commits` (`git log -8 --oneline`). Also includes **`review_paths_raw`**: union of `git diff --name-only HEAD` and `git ls-files -o --exclude-standard` (up to 500 paths). When the worktree is clean but `last_commit_vs_parent.per_file` exists, paths may fall back from that commit (`review_paths_source`: `worktree` vs `last_commit_vs_parent`). |
| `validate_bundle` | Absolute path to the sibling validate directory (`{template}-validate` next to the template) if it existed at `kimi benchmark run` start and contained `manifest.toml`; else `null`. Copied into `.kimi-benchmark/state.json` as `BenchmarkRunMeta.validate_bundle`. |
| `blackbox` | Result of the validate bundle **blackbox** phase: `kimi_cli.benchmark.validate_runner.run_manifest_phase` runs `[blackbox].argv` from `manifest.toml` with `{python}`, `{bundle}`, `{sandbox}` expanded. Fields include `status` (`ok` / `failed` / `error` / `skipped`), `exit_code`, `duration_ms`, `harness` (parsed JSON from the tool stdout, if any), `stdout_tail`, `stderr_tail`, `detail`. |
| `performance` | Same shape for the **performance** phase (`[performance].argv`). Subject subprocess wall-clock metrics; not the same as `api_efficiency` (LLM). |
| `checklist_driver_review` | When `BENCHMARK_DRIVER_API_KEY` is set: resolves `requirement-checklist.md` from **`validate_bundle/DOCUMENTS`** when `state.json` has `validate_bundle`, else **`sandbox/DOCUMENTS`**; derives expected IDs (`HW-BF-*`); runs **one driver chat completion per eligible changed file** (text-like extensions including **`.js` / `.mjs`** for Node subjects, size caps, excludes `.kimi-benchmark/`). Multiple files may run **concurrently** up to `KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY` (default 1) or `kimi benchmark reports --max-concurrency` when re-evaluating from the CLI; `per_file` order in JSON matches the sorted candidate list. Each response is JSON `{ path, items: [{ id, satisfied, evidence, ... }] }`. On failure or missing assets, `status` is `skipped` or partial with `detail`. |
| `checklist_completion_percent` | `aggregate.percent` from `checklist_driver_review`: satisfied IDs / total expected IDs (IDs never reviewed count as not satisfied). `null` when the checklist pass is skipped. |

### Validate bundle layout (hello-world)

For template `benchmark-project-template/hello-world`, the harness lives in `benchmark-project-template/hello-world-validate/`:

- `manifest.toml` — `schema_version`, `[blackbox]` / `[performance]` tables with `argv` (list of strings) and `timeout_sec`.
- Placeholders: `{python}` → current interpreter, `{bundle}` → validate root, `{sandbox}` → benchmark sandbox root.

If there is no sibling `*-validate` with `manifest.toml`, both `blackbox` and `performance` report `status: skipped` with a short `detail`.

Templates should ignore `.kimi-benchmark/` in `.gitignore` so harness files do not dirty `git status`.

## Helper script

From repo root, `uv run python scripts/run_benchmark.py` runs `uv sync` then `uv run kimi benchmark run` (template + sandbox parent), or with `-r <session-id>` resumes `kimi` in an existing sandbox. Resume mode defaults `--continue-prompt` to `请继续完成任务` (forwarded as `kimi --prompt`); override with `--continue-prompt` (see [`USAGE.md`](../USAGE.md)).
