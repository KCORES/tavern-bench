from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class DriverVerdict(StrEnum):
    """Driver output verdict (plan gate + coding gate)."""

    CONTINUE_PLANNING = "continue_planning"
    PLAN_READY = "plan_ready"
    CONTINUE_CODING = "continue_coding"
    CODING_COMPLETE_OR_UNCLEAR = "coding_complete_or_unclear"


class DriverVerdictPayload(BaseModel):
    """Structured JSON the benchmark driver model must return (single-line JSON body)."""

    verdict: DriverVerdict
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str | None = Field(default=None, max_length=2000)


class ChecklistItemResult(BaseModel):
    """One checklist ID verdict for a single file review."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(..., max_length=32)
    satisfied: bool
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    evidence: str | None = Field(default=None, max_length=2000)


class ChecklistFileReviewPayload(BaseModel):
    """Driver JSON for one file vs requirement-checklist.md."""

    model_config = ConfigDict(extra="ignore")

    path: str = Field(..., max_length=2048)
    items: list[ChecklistItemResult] = Field(default_factory=list)


class DriverLLMConfig(BaseModel):
    """Second LLM used only for benchmark orchestration (not counted as subject steps)."""

    provider_type: Literal[
        "kimi",
        "openai_legacy",
        "openai_responses",
        "anthropic",
        "google_genai",
        "gemini",
        "vertexai",
    ] = "openai_legacy"
    base_url: str = ""
    api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    model: str = ""
    max_context_size: int = 100_000
    timeout_s: float = Field(default=120.0, ge=1.0)
    max_retries: int = Field(default=3, ge=0)
    retry_backoff_ms: int = Field(default=500, ge=0)
    #: Chat ``temperature`` for OpenAI-compatible ``/chat/completions``
    #: (Moonshot often requires ``1``).
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    #: Non-empty → HTTP ``User-Agent`` on driver requests; env ``BENCHMARK_DRIVER_USER_AGENT``.
    user_agent: str | None = None


class BenchmarkRunMeta(BaseModel):
    """Persisted under ``.kimi-benchmark/state.json`` for a sandbox run."""

    version: int = 1
    sandbox_root: Path
    template_name: str
    model_slug: str
    reasoning_effort: str
    #: Subject thinking style: ``openai``, ``deepseek``, or ``glm`` (``BENCHMARK_THINKING_MODE``).
    thinking_mode: Literal["openai", "deepseek", "glm"] = "openai"
    requirements_path: Path | None = None
    max_subject_steps: int = 100
    context_jsonl_path: Path | None = None
    merged_config_path: Path | None = None
    #: Sibling ``{template}-validate`` with ``manifest.toml``, if present at run start.
    validate_bundle: Path | None = None
    session_id: str | None = None
    phase: Literal["init", "plan", "coding", "report"] = "init"
    #: After ``plan_approved`` was injected once (guards duplicate enqueue).
    plan_handoff_sent: bool = False
    #: Set after ``write_benchmark_reports`` when the subject HTTP cap triggered validate
    #: (avoids duplicate blackbox on child exit).
    step_limit_validate_done: bool = False
