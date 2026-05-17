from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def append_raw_chat_log(
    *,
    provider: str,
    model: str,
    event: str,
    payload: Any,
    stream: bool | None = None,
    env_var: str = "KIMI_BENCHMARK_RAW_RESPONSE_JSONL",
) -> None:
    """Append raw provider request/response data when benchmark raw logging is enabled."""
    raw_path = os.environ.get(env_var)
    if not raw_path:
        return

    try:
        path = Path(raw_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        record: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "provider": provider,
            "model": model,
            "event": event,
            "benchmark_subject_http_step": os.environ.get("KIMI_BENCHMARK_SUBJECT_HTTP_STEP"),
            "payload": _jsonable(payload),
        }
        if stream is not None:
            record["stream"] = stream
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (OSError, TypeError, ValueError):
        # Raw logging is diagnostic only; never break generation.
        return
