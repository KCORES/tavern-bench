#!/usr/bin/env python3
"""Analyze benchmark raw LLM responses against persisted subject context.

This script is diagnostic only. It reconstructs streamed OpenAI-compatible responses from
``.kimi-benchmark/subject-raw-responses.jsonl`` and compares them with the final
``subject-context.jsonl`` snapshot to find cases where provider reasoning was present but
the persisted assistant message lost its ``think`` part.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DSML_INVOKE_RE = re.compile(r"<[^>]*DSML[^>]*invoke\s+name=\"([^\"]+)\"", re.IGNORECASE)


@dataclass
class RawToolCall:
    index: int
    id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass
class RawStep:
    step: str
    response_ids: set[str] = field(default_factory=set)
    chunks: int = 0
    reasoning: str = ""
    content: str = ""
    finish_reasons: list[str] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    structured_tools: dict[int, RawToolCall] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def structured_tool_names(self) -> list[str]:
        return [tc.name for _, tc in sorted(self.structured_tools.items()) if tc.name]

    @property
    def dsml_tool_names(self) -> list[str]:
        return DSML_INVOKE_RE.findall(self.content)

    @property
    def tool_names(self) -> list[str]:
        return self.structured_tool_names or self.dsml_tool_names

    @property
    def has_dsml(self) -> bool:
        return "DSML" in self.content


@dataclass
class ContextAssistant:
    ordinal: int
    index: int
    think: str
    text: str
    tool_names: list[str]


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                rows.append({"_decode_error": str(e), "_line_no": line_no})
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _step_sort_key(step: str) -> tuple[int, str]:
    try:
        return int(step), step
    except ValueError:
        return 10**9, step


def _append_tool_delta(raw: RawStep, tool_delta: dict[str, Any]) -> None:
    idx = int(tool_delta.get("index") or 0)
    tc = raw.structured_tools.setdefault(idx, RawToolCall(index=idx))
    if tool_delta.get("id"):
        tc.id = str(tool_delta["id"])
    fn = tool_delta.get("function")
    if isinstance(fn, dict):
        if fn.get("name"):
            tc.name = str(fn["name"])
        if fn.get("arguments"):
            tc.arguments += str(fn["arguments"])


def load_raw_steps(path: Path) -> list[RawStep]:
    grouped: dict[str, RawStep] = {}
    fallback_step = 0
    for row in _load_jsonl(path):
        step = str(row.get("benchmark_subject_http_step") or "")
        if not step:
            fallback_step += 1
            step = f"unknown-{fallback_step}"
        raw = grouped.setdefault(step, RawStep(step=step))
        raw.chunks += 1

        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        if payload.get("id"):
            raw.response_ids.add(str(payload["id"]))
        if isinstance(payload.get("usage"), dict):
            raw.usage = payload["usage"]
        if row.get("event") == "error":
            raw.errors.append(payload)
            continue

        for choice in payload.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            if choice.get("finish_reason"):
                raw.finish_reasons.append(str(choice["finish_reason"]))
            delta = choice.get("delta")
            message = choice.get("message")
            if isinstance(delta, dict):
                part = delta
            elif isinstance(message, dict):
                part = message
            else:
                part = {}

            reasoning = part.get("reasoning_content")
            if isinstance(reasoning, str):
                raw.reasoning += reasoning
            content = part.get("content")
            if isinstance(content, str):
                raw.content += content
            for tool_delta in part.get("tool_calls") or []:
                if isinstance(tool_delta, dict):
                    _append_tool_delta(raw, tool_delta)

    return [grouped[k] for k in sorted(grouped, key=_step_sort_key)]


def _latest_context_snapshot(path: Path) -> tuple[int, list[dict[str, Any]]]:
    latest_line = 0
    latest_messages: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, 1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict) or row.get("type") != "context_snapshot":
                continue
            messages = row.get("messages")
            if isinstance(messages, list):
                latest_line = line_no
                latest_messages = [m for m in messages if isinstance(m, dict)]
    return latest_line, latest_messages


def load_context_assistants(path: Path) -> tuple[int, int, list[ContextAssistant]]:
    line_no, messages = _latest_context_snapshot(path)
    assistants: list[ContextAssistant] = []
    for idx, msg in enumerate(messages):
        if msg.get("role") != "assistant":
            continue
        think = ""
        text = ""
        content = msg.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "think":
                    think += str(part.get("think") or "")
                elif part.get("type") == "text":
                    text += str(part.get("text") or "")
        tool_names: list[str] = []
        for tool_call in msg.get("tool_calls") or []:
            if not isinstance(tool_call, dict):
                continue
            fn = tool_call.get("function")
            if isinstance(fn, dict) and fn.get("name"):
                tool_names.append(str(fn["name"]))
        assistants.append(
            ContextAssistant(
                ordinal=len(assistants) + 1,
                index=idx,
                think=think,
                text=text,
                tool_names=tool_names,
            )
        )
    return line_no, len(messages), assistants


def _names_match(raw_names: list[str], ctx_names: list[str]) -> bool:
    return bool(raw_names) and raw_names == ctx_names


def _find_candidates(raw_steps: list[RawStep], ctx: ContextAssistant) -> list[RawStep]:
    if not ctx.tool_names:
        return []
    exact = [raw for raw in raw_steps if _names_match(raw.tool_names, ctx.tool_names)]
    if exact:
        return exact
    # Fallback for partial stream/tool schemas: same first tool name is still useful context.
    return [raw for raw in raw_steps if raw.tool_names[:1] == ctx.tool_names[:1]]


def align_context_to_raw(
    raw_steps: list[RawStep],
    assistants: list[ContextAssistant],
) -> dict[int, RawStep]:
    """Greedily align persisted context assistants to raw steps by exact tool-name sequence."""
    mapping: dict[int, RawStep] = {}
    raw_pos = 0
    for ctx in assistants:
        if not ctx.tool_names:
            continue
        for i in range(raw_pos, len(raw_steps)):
            if raw_steps[i].tool_names == ctx.tool_names:
                mapping[ctx.ordinal] = raw_steps[i]
                raw_pos = i + 1
                break
    return mapping


def print_summary(raw_steps: list[RawStep], assistants: list[ContextAssistant]) -> None:
    dsml_steps = [raw for raw in raw_steps if raw.has_dsml]
    structured_steps = [raw for raw in raw_steps if raw.structured_tool_names]
    bad_context = [ctx for ctx in assistants if ctx.tool_names and not ctx.think]

    print("== Summary ==")
    print(f"raw_steps: {len(raw_steps)}")
    print(f"raw_steps_with_reasoning: {sum(bool(raw.reasoning.strip()) for raw in raw_steps)}")
    print(f"raw_steps_with_structured_tool_calls: {len(structured_steps)}")
    print(f"raw_steps_with_dsml_content: {len(dsml_steps)}")
    print(f"context_assistants: {len(assistants)}")
    print(f"context_assistants_with_tool_calls_without_think: {len(bad_context)}")
    print()


def print_raw_table(raw_steps: list[RawStep]) -> None:
    print("== Raw Response Steps ==")
    for raw in raw_steps:
        finish = ",".join(dict.fromkeys(raw.finish_reasons)) or "-"
        names = raw.tool_names
        print(
            f"step={raw.step:>3} chunks={raw.chunks:>4} "
            f"reasoning_chars={len(raw.reasoning):>5} content_chars={len(raw.content):>5} "
            f"structured_tools={bool(raw.structured_tool_names)!s:<5} "
            f"dsml={raw.has_dsml!s:<5} finish={finish:<10} tools={names}"
        )
    print()


def print_context_findings(raw_steps: list[RawStep], assistants: list[ContextAssistant]) -> None:
    print("== Context Findings ==")
    aligned = align_context_to_raw(raw_steps, assistants)
    for ctx in assistants:
        if not ctx.tool_names:
            continue
        aligned_raw = aligned.get(ctx.ordinal)
        aligned_txt = f" aligned_raw_step={aligned_raw.step}" if aligned_raw else ""
        status = "ok" if ctx.think else "BAD_NO_THINK"
        print(
            f"ctx_ordinal={ctx.ordinal:>3} messages[{ctx.index:<3}] {status:<12} "
            f"think_chars={len(ctx.think):>5} text_chars={len(ctx.text):>5} "
            f"tools={ctx.tool_names}{aligned_txt}"
        )
        if ctx.think:
            continue

        if aligned_raw:
            if aligned_raw.reasoning.strip():
                verdict = "context lost reasoning that raw response contained"
            else:
                verdict = "raw response itself has no reasoning_content"
            print(
                f"  aligned_verdict: {verdict}; "
                f"raw_reasoning_chars={len(aligned_raw.reasoning)} "
                f"raw_content_chars={len(aligned_raw.content)} "
                f"raw_finish={','.join(aligned_raw.finish_reasons) or '-'}"
            )

        candidates = _find_candidates(raw_steps, ctx)
        if not candidates:
            print("  raw_match: none by tool names")
            continue
        for raw in candidates[-5:]:
            marker = "LOST_REASONING?" if raw.reasoning.strip() else "raw_has_no_reasoning"
            source = "structured_tool_calls" if raw.structured_tool_names else "dsml_content"
            print(
                f"  candidate step={raw.step} {marker} source={source} "
                f"raw_reasoning_chars={len(raw.reasoning)} raw_content_chars={len(raw.content)} "
                f"raw_tools={raw.tool_names}"
            )
            if raw.reasoning.strip():
                preview = " ".join(raw.reasoning.split())[:220]
                print(f"    reasoning_preview: {preview}")
    print()


def print_dsml_findings(raw_steps: list[RawStep]) -> None:
    dsml_steps = [raw for raw in raw_steps if raw.has_dsml]
    print("== DSML Findings ==")
    if not dsml_steps:
        print("No raw response step contains DSML content.")
        print()
        return
    for raw in dsml_steps:
        preview = raw.content.replace("\n", "\\n")[:240]
        print(
            f"step={raw.step} reasoning_chars={len(raw.reasoning)} "
            f"dsml_tools={raw.dsml_tool_names} content_preview={preview}"
        )
    print()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "benchmark",
        type=Path,
        help="Benchmark sandbox root or .kimi-benchmark directory.",
    )
    parser.add_argument("--raw", type=Path, default=None, help="Override raw responses JSONL path.")
    parser.add_argument("--context", type=Path, default=None, help="Override context JSONL path.")
    args = parser.parse_args()

    bench = args.benchmark
    meta_dir = bench if bench.name == ".kimi-benchmark" else bench / ".kimi-benchmark"
    raw_path = args.raw or meta_dir / "subject-raw-responses.jsonl"
    context_path = args.context or meta_dir / "subject-context.jsonl"

    if not raw_path.is_file():
        raise SystemExit(f"raw response log not found: {raw_path}")
    if not context_path.is_file():
        raise SystemExit(f"context log not found: {context_path}")

    raw_steps = load_raw_steps(raw_path)
    snapshot_line, message_count, assistants = load_context_assistants(context_path)

    print(f"raw_path: {raw_path}")
    print(f"context_path: {context_path}")
    print(f"latest_context_snapshot_line: {snapshot_line}")
    print(f"latest_context_message_count: {message_count}")
    print()

    print_summary(raw_steps, assistants)
    print_dsml_findings(raw_steps)
    print_raw_table(raw_steps)
    print_context_findings(raw_steps, assistants)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
