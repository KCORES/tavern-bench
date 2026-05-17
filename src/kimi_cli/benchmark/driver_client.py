"""Call the benchmark driver LLM with retries and Pydantic JSON parsing."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, cast

import httpx
from pydantic import ValidationError

from kimi_cli.benchmark.types import (
    ChecklistFileReviewPayload,
    DriverLLMConfig,
    DriverVerdictPayload,
)
from kimi_cli.utils.logging import logger

_JSON_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE | re.MULTILINE)


def _strip_json_fences(text: str) -> str:
    t = text.strip()
    t = _JSON_FENCE.sub("", t).strip()
    return t


async def call_driver_verdict(
    *,
    system: str,
    user: str,
    cfg: DriverLLMConfig,
) -> DriverVerdictPayload:
    """One driver call returning validated ``DriverVerdictPayload`` (retries on transport/parse)."""
    last_err: Exception | None = None
    attempts = cfg.max_retries + 1
    for attempt in range(attempts):
        try:
            raw = await _driver_chat_completion(
                cfg=cfg,
                system=system,
                user=user,
            )
            body = _strip_json_fences(raw)
            data = json.loads(body)
            return DriverVerdictPayload.model_validate(data)
        except (
            json.JSONDecodeError,
            httpx.HTTPError,
            TimeoutError,
            ValueError,
            ValidationError,
        ) as e:
            last_err = e
            logger.warning(
                "Driver call attempt {a}/{t} failed: {e}",
                a=attempt + 1,
                t=attempts,
                e=e,
            )
            if attempt + 1 >= attempts:
                break
            await asyncio.sleep(cfg.retry_backoff_ms / 1000.0)
    assert last_err is not None
    raise last_err


async def call_driver_checklist_file_review(
    *,
    system: str,
    user: str,
    cfg: DriverLLMConfig,
) -> ChecklistFileReviewPayload:
    """One driver call returning validated ``ChecklistFileReviewPayload`` (retries on errors)."""
    last_err: Exception | None = None
    attempts = cfg.max_retries + 1
    for attempt in range(attempts):
        try:
            raw = await _driver_chat_completion(
                cfg=cfg,
                system=system,
                user=user,
            )
            body = _strip_json_fences(raw)
            data = json.loads(body)
            return ChecklistFileReviewPayload.model_validate(data)
        except (
            json.JSONDecodeError,
            httpx.HTTPError,
            TimeoutError,
            ValueError,
            ValidationError,
        ) as e:
            last_err = e
            logger.warning(
                "Driver checklist attempt {a}/{t} failed: {e}",
                a=attempt + 1,
                t=attempts,
                e=e,
            )
            if attempt + 1 >= attempts:
                break
            await asyncio.sleep(cfg.retry_backoff_ms / 1000.0)
    assert last_err is not None
    raise last_err


def driver_checklist_file_messages(
    *,
    checklist_md: str,
    expected_ids: list[str],
    rel_path: str,
    file_excerpt: str,
    allowed_checklist_ids: list[str] | None = None,
) -> tuple[str, str]:
    """System/user for per-file checklist review (single JSON object only).

    ``expected_ids`` are IDs used for scoring aggregation (may exclude review-only rows).
    ``allowed_checklist_ids`` defaults to ``expected_ids``; when set, lists every ID the
    model may emit (e.g. scoring plus constraint-only checklist rows).
    """
    allowed = allowed_checklist_ids if allowed_checklist_ids is not None else expected_ids
    ids_csv = ", ".join(allowed)
    system = (
        "You are the benchmark driver reviewing one file against a fixed checklist. "
        "Output a single JSON object only, no markdown fences, no extra text. "
        "Schema: path (string, must match the given relative path), "
        "items (array of objects with id, satisfied boolean, "
        "optional confidence 0..1, optional evidence string). "
        "Only include checklist IDs for which this file provides real evidence; omit others. "
        "Do not invent code not shown in the excerpt. Do not output engineering instructions."
    )
    user = (
        f"Allowed checklist IDs: {ids_csv}\n\n"
        "Checklist document (excerpt):\n"
        f"{checklist_md}\n\n"
        f"Relative file path: {rel_path}\n\n"
        "File content (UTF-8 excerpt):\n"
        f"{file_excerpt}\n"
    )
    return system, user


async def _driver_chat_completion(*, cfg: DriverLLMConfig, system: str, user: str) -> str:
    """Minimal OpenAI-compatible chat completions (driver defaults to openai_legacy style)."""
    url = cfg.base_url.rstrip("/") + "/chat/completions"
    headers: dict[str, str] = {
        "Authorization": f"Bearer {cfg.api_key.get_secret_value()}",
        "Content-Type": "application/json",
    }
    ua = (cfg.user_agent or "").strip()
    if ua:
        headers["User-Agent"] = ua
    payload: dict[str, object] = {
        "model": cfg.model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": cfg.temperature,
    }
    timeout = httpx.Timeout(cfg.timeout_s)
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.is_error:
            preview = (r.text or "").replace("\r", " ").replace("\n", " ")[:1500]
            logger.error(
                "Driver chat_completions HTTP {code} model={model} POST {endpoint}; "
                "response_body_preview={preview}",
                code=r.status_code,
                model=cfg.model,
                endpoint=url,
                preview=preview,
            )
        r.raise_for_status()
        raw_json: Any = r.json()
    data = cast("dict[str, Any]", raw_json)
    choices: list[Any] = list(data.get("choices") or [])
    if not choices:
        raise ValueError("driver response missing choices")
    first_choice_raw = choices[0]
    if not isinstance(first_choice_raw, dict):
        raise ValueError("driver response invalid choice shape")
    first_choice = cast("dict[str, Any]", first_choice_raw)
    message_raw = first_choice.get("message")
    message_obj = cast("dict[str, Any]", message_raw) if isinstance(message_raw, dict) else {}
    content = message_obj.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("driver response empty content")
    return content


def driver_probe_messages(
    *,
    assistant_summary: str,
    checklist_excerpt: str,
) -> tuple[str, str]:
    """System and user strings for the idle probe (structured JSON only)."""
    system = (
        "You are the benchmark driver. Output a single JSON object only, no markdown fences, "
        "no extra text. Schema: verdict (string) one of "
        '"continue_coding" | "coding_complete_or_unclear", '
        "optional confidence 0..1, optional reason (short). "
        "You must NOT give engineering or coding directions—only classify whether the "
        "subject should continue coding."
    )
    user = (
        "The assistant was asked if it finished coding. Its reply (excerpt):\n"
        f"{assistant_summary}\n\n"
        "Checklist excerpt (for context only, do not echo):\n"
        f"{checklist_excerpt}\n"
    )
    return system, user


def driver_plan_gate_messages(*, conversation_excerpt: str) -> tuple[str, str]:
    """System/user for deciding whether planning is sufficient (structured JSON only)."""
    system = (
        "You are the benchmark driver. Output a single JSON object only, no markdown fences, "
        "no extra text. Schema: verdict (string) one of "
        '"continue_planning" | "plan_ready", '
        "optional confidence 0..1, optional reason (short). "
        "continue_planning: the subject should keep refining the plan or research. "
        "plan_ready: the plan is adequate to start implementation in the repo. "
        "Do not give engineering instructions—only classify."
    )
    user = (
        "The subject is in plan mode (read-only / plan edits only). "
        "Recent conversation excerpt:\n"
        f"{conversation_excerpt}\n"
    )
    return system, user


def driver_coding_gate_messages(
    *,
    conversation_excerpt: str,
    checklist_excerpt: str,
) -> tuple[str, str]:
    """System/user for classifying post-turn coding progress from a transcript excerpt."""
    system = (
        "You are the benchmark driver. Output a single JSON object only, no markdown fences, "
        "no extra text. Schema: verdict (string) one of "
        '"continue_coding" | "coding_complete_or_unclear", '
        "optional confidence 0..1, optional reason (short). "
        "continue_coding: more implementation work is likely needed. "
        "coding_complete_or_unclear: requirements appear satisfied, or blocked/unclear—"
        "stop nudging. "
        "Do not give engineering instructions—only classify."
    )
    user = (
        "Recent conversation excerpt:\n"
        f"{conversation_excerpt}\n\n"
        "Requirements checklist excerpt (context only):\n"
        f"{checklist_excerpt}\n"
    )
    return system, user
