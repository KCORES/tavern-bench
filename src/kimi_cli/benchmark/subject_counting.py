"""Wrap the subject ``ChatProvider`` to count HTTP generations and enforce max steps."""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import TYPE_CHECKING, Self

from kosong.chat_provider import (
    ChatProvider,
    RetryableChatProvider,
    StreamedMessage,
    ThinkingEffort,
)
from kosong.message import Message
from kosong.tooling import Tool

from kimi_cli.benchmark.metrics import get_benchmark_metrics
from kimi_cli.benchmark.step_limit import BenchmarkStepLimitExceeded
from kimi_cli.utils.logging import logger

if TYPE_CHECKING:
    from kimi_cli.llm import LLM


class BenchmarkCountingChatProvider:
    """Delegates to inner provider; increments subject HTTP counter before each ``generate``."""

    def __init__(self, inner: ChatProvider, max_subject_steps: int) -> None:
        self._inner = inner
        self._max_subject_steps = max_subject_steps
        self.name = getattr(inner, "name", "benchmark_counting")

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    @property
    def thinking_effort(self) -> ThinkingEffort | None:
        return self._inner.thinking_effort

    def with_thinking(self, effort: ThinkingEffort) -> Self:
        inner = self._inner.with_thinking(effort)
        return type(self)(inner, self._max_subject_steps)

    def on_retryable_error(self, error: BaseException) -> bool:
        inner = self._inner
        if isinstance(inner, RetryableChatProvider):
            return inner.on_retryable_error(error)
        return False

    async def generate(
        self,
        system_prompt: str,
        tools: Sequence[Tool],
        history: Sequence[Message],
    ) -> StreamedMessage:
        m = get_benchmark_metrics()
        if m.subject_http_steps >= self._max_subject_steps:
            logger.warning(
                "benchmark: subject HTTP cap — blocking generate() "
                "(subject_http_steps={h} max={mx}); BenchmarkStepLimitExceeded next",
                h=m.subject_http_steps,
                mx=self._max_subject_steps,
            )
            raise BenchmarkStepLimitExceeded(self._max_subject_steps)
        m.record_subject_http()
        os.environ["KIMI_BENCHMARK_SUBJECT_HTTP_STEP"] = str(m.subject_http_steps)
        return await self._inner.generate(system_prompt, tools, history)


def wrap_llm_for_benchmark_steps(llm: LLM | None, max_subject_steps: int) -> LLM | None:
    """Return a copy of ``llm`` whose chat provider is wrapped for benchmark counting."""
    if llm is None:
        return None
    import dataclasses

    wrapped = BenchmarkCountingChatProvider(llm.chat_provider, max_subject_steps)
    return dataclasses.replace(llm, chat_provider=wrapped)  # type: ignore[arg-type]
