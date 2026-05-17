"""Snapshot tests for OpenAI Legacy (Chat Completions API) chat provider."""

import json

import respx
from common import COMMON_CASES, Case, make_chat_completion_response, run_test_cases
from httpx import Response
from inline_snapshot import snapshot
from openai.types.chat import ChatCompletion, ChatCompletionChunk

from kosong.contrib.chat_provider.openai_legacy import OpenAILegacy, OpenAILegacyStreamedMessage
from kosong.message import Message, TextPart, ThinkPart

TEST_CASES: dict[str, Case] = {**COMMON_CASES}


async def test_openai_legacy_message_conversion():
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response("gpt-4.1"))
        )
        provider = OpenAILegacy(model="gpt-4.1", api_key="test-key", stream=False)
        results = await run_test_cases(mock, provider, TEST_CASES, ("messages", "tools"))

        assert results == snapshot(
            {
                "simple_user_message": {
                    "messages": [
                        {"role": "system", "content": "You are helpful."},
                        {"role": "user", "content": "Hello!"},
                    ],
                    "tools": [],
                },
                "multi_turn_conversation": {
                    "messages": [
                        {"role": "user", "content": "What is 2+2?"},
                        {"role": "assistant", "content": "2+2 equals 4."},
                        {"role": "user", "content": "And 3+3?"},
                    ],
                    "tools": [],
                },
                "multi_turn_with_system": {
                    "messages": [
                        {"role": "system", "content": "You are a math tutor."},
                        {"role": "user", "content": "What is 2+2?"},
                        {"role": "assistant", "content": "2+2 equals 4."},
                        {"role": "user", "content": "And 3+3?"},
                    ],
                    "tools": [],
                },
                "image_url": {
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "What's in this image?"},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": "https://example.com/image.png",
                                        "id": None,
                                    },
                                },
                            ],
                        }
                    ],
                    "tools": [],
                },
                "tool_definition": {
                    "messages": [{"role": "user", "content": "Add 2 and 3"}],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "add",
                                "description": "Add two integers.",
                                "parameters": {
                                    "type": "object",
                                    "properties": {
                                        "a": {
                                            "type": "integer",
                                            "description": "First number",
                                        },
                                        "b": {
                                            "type": "integer",
                                            "description": "Second number",
                                        },
                                    },
                                    "required": ["a", "b"],
                                },
                            },
                        },
                        {
                            "type": "function",
                            "function": {
                                "name": "multiply",
                                "description": "Multiply two integers.",
                                "parameters": {
                                    "type": "object",
                                    "properties": {
                                        "a": {"type": "integer", "description": "First number"},
                                        "b": {"type": "integer", "description": "Second number"},
                                    },
                                    "required": ["a", "b"],
                                },
                            },
                        },
                    ],
                },
                "tool_call_with_image": {
                    "messages": [
                        {"role": "user", "content": "Add 2 and 3"},
                        {
                            "role": "assistant",
                            "content": "I'll add those numbers for you.",
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "call_abc123",
                                    "function": {"name": "add", "arguments": '{"a": 2, "b": 3}'},
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "content": [
                                {"type": "text", "text": "5"},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": "https://example.com/image.png",
                                        "id": None,
                                    },
                                },
                            ],
                            "tool_call_id": "call_abc123",
                        },
                    ],
                    "tools": [],
                },
                "tool_call": {
                    "messages": [
                        {"role": "user", "content": "Add 2 and 3"},
                        {
                            "role": "assistant",
                            "content": "I'll add those numbers for you.",
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "call_abc123",
                                    "function": {"name": "add", "arguments": '{"a": 2, "b": 3}'},
                                }
                            ],
                        },
                        {"role": "tool", "content": "5", "tool_call_id": "call_abc123"},
                    ],
                    "tools": [],
                },
                "parallel_tool_calls": {
                    "messages": [
                        {"role": "user", "content": "Calculate 2+3 and 4*5"},
                        {
                            "role": "assistant",
                            "content": "I'll calculate both.",
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "id": "call_add",
                                    "function": {
                                        "name": "add",
                                        "arguments": '{"a": 2, "b": 3}',
                                    },
                                },
                                {
                                    "type": "function",
                                    "id": "call_mul",
                                    "function": {
                                        "name": "multiply",
                                        "arguments": '{"a": 4, "b": 5}',
                                    },
                                },
                            ],
                        },
                        {
                            "role": "tool",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "<system-reminder>This is a system reminder"
                                    "</system-reminder>",
                                },
                                {"type": "text", "text": "5"},
                            ],
                            "tool_call_id": "call_add",
                        },
                        {
                            "role": "tool",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "<system-reminder>This is a system reminder"
                                    "</system-reminder>",
                                },
                                {"type": "text", "text": "20"},
                            ],
                            "tool_call_id": "call_mul",
                        },
                    ],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "add",
                                "description": "Add two integers.",
                                "parameters": {
                                    "type": "object",
                                    "properties": {
                                        "a": {"type": "integer", "description": "First number"},
                                        "b": {"type": "integer", "description": "Second number"},
                                    },
                                    "required": ["a", "b"],
                                },
                            },
                        },
                        {
                            "type": "function",
                            "function": {
                                "name": "multiply",
                                "description": "Multiply two integers.",
                                "parameters": {
                                    "type": "object",
                                    "properties": {
                                        "a": {"type": "integer", "description": "First number"},
                                        "b": {"type": "integer", "description": "Second number"},
                                    },
                                    "required": ["a", "b"],
                                },
                            },
                        },
                    ],
                },
            }
        )


async def test_openai_legacy_reasoning_content():
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="deepseek-reasoner",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
        )
        history = [
            Message(role="user", content="What is 2+2?"),
            Message(
                role="assistant",
                content=[ThinkPart(think="Thinking..."), TextPart(text="4.")],
            ),
            Message(role="user", content="Thanks!"),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert body["messages"] == snapshot(
            [
                {"role": "user", "content": "What is 2+2?"},
                {
                    "role": "assistant",
                    "content": "4.",
                    "reasoning_content": "Thinking...",
                },
                {"role": "user", "content": "Thanks!"},
            ]
        )


async def test_openai_legacy_empty_think_without_preserve_omits_reasoning_field():
    """Default: empty ThinkPart must not emit ``reasoning_content`` (truthy-only behavior)."""
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="deepseek-reasoner",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
            preserve_empty_reasoning_content=False,
        )
        history = [
            Message(role="user", content="q"),
            Message(
                role="assistant",
                content=[ThinkPart(think=""), TextPart(text="a")],
            ),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assistant_msg = body["messages"][1]
        assert "reasoning_content" not in assistant_msg
        assert assistant_msg["content"] == "a"


async def test_openai_legacy_empty_think_with_preserve_writes_empty_string():
    """When ``preserve_empty_reasoning_content`` is on, serialize ``reasoning_content: ""``."""
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="deepseek-reasoner",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
            preserve_empty_reasoning_content=True,
        )
        history = [
            Message(role="user", content="q"),
            Message(
                role="assistant",
                content=[ThinkPart(think=""), TextPart(text="a")],
            ),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert body["messages"][1] == snapshot(
            {"role": "assistant", "content": "a", "reasoning_content": ""}
        )


async def test_openai_legacy_non_stream_empty_reasoning_response_yields_think_when_preserved():
    completion = ChatCompletion.model_validate(
        {
            **make_chat_completion_response("m"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "Hi",
                        "reasoning_content": "",
                    },
                    "finish_reason": "stop",
                }
            ],
        }
    )
    off = OpenAILegacyStreamedMessage(
        completion,
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts_off = [p async for p in off]
    assert len(parts_off) == 1
    assert isinstance(parts_off[0], TextPart)

    on = OpenAILegacyStreamedMessage(
        completion,
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=True,
    )
    parts_on = [p async for p in on]
    assert len(parts_on) == 2
    assert isinstance(parts_on[0], ThinkPart) and parts_on[0].think == ""
    assert isinstance(parts_on[1], TextPart) and parts_on[1].text == "Hi"


async def test_openai_legacy_stream_empty_reasoning_delta_yields_think_when_preserved():
    async def chunks():
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "reasoning_content": ""},
                    }
                ],
            }
        )
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "delta": {"content": "Hi"}}],
            }
        )

    off = OpenAILegacyStreamedMessage(
        chunks(),
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts_off = [p async for p in off]
    assert len(parts_off) == 1
    assert isinstance(parts_off[0], TextPart)

    async def chunks2():
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "reasoning_content": ""},
                    }
                ],
            }
        )
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "delta": {"content": "Hi"}}],
            }
        )

    on = OpenAILegacyStreamedMessage(
        chunks2(),
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=True,
    )
    parts_on = [p async for p in on]
    assert len(parts_on) == 2
    assert isinstance(parts_on[0], ThinkPart) and parts_on[0].think == ""
    assert isinstance(parts_on[1], TextPart) and parts_on[1].text == "Hi"


async def test_openai_legacy_stream_reads_reasoning_alias_when_key_is_reasoning_content():
    """Gateways may stream ``reasoning`` while history round-trip uses ``reasoning_content``."""

    async def chunks():
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "reasoning": "Alpha"},
                    }
                ],
            }
        )
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "delta": {"reasoning": "Beta"}}],
            }
        )
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "delta": {"content": "done"}}],
            }
        )

    stream = OpenAILegacyStreamedMessage(
        chunks(),
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts = [p async for p in stream]
    assert [type(p).__name__ for p in parts] == ["ThinkPart", "ThinkPart", "TextPart"]
    assert parts[0].think == "Alpha"  # type: ignore[union-attr]
    assert parts[1].think == "Beta"  # type: ignore[union-attr]
    assert parts[2].text == "done"  # type: ignore[union-attr]


async def test_openai_legacy_stream_reads_reasoning_content_alias_when_key_is_reasoning():
    async def chunks():
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "reasoning_content": "X"},
                    }
                ],
            }
        )
        yield ChatCompletionChunk.model_validate(
            {
                "id": "c1",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "delta": {"content": "y"}}],
            }
        )

    stream = OpenAILegacyStreamedMessage(
        chunks(),
        "reasoning",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts = [p async for p in stream]
    assert len(parts) == 2
    assert isinstance(parts[0], ThinkPart) and parts[0].think == "X"
    assert isinstance(parts[1], TextPart) and parts[1].text == "y"


async def test_openai_legacy_non_stream_reads_reasoning_alias_when_key_is_reasoning_content():
    completion = ChatCompletion.model_validate(
        {
            **make_chat_completion_response("m"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "Hi",
                        "reasoning": "thought",
                    },
                    "finish_reason": "stop",
                }
            ],
        }
    )
    stream = OpenAILegacyStreamedMessage(
        completion,
        "reasoning_content",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts = [p async for p in stream]
    assert isinstance(parts[0], ThinkPart) and parts[0].think == "thought"
    assert isinstance(parts[1], TextPart) and parts[1].text == "Hi"


async def test_openai_legacy_non_stream_reads_reasoning_content_alias_when_key_is_reasoning():
    completion = ChatCompletion.model_validate(
        {
            **make_chat_completion_response("m"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "Hi",
                        "reasoning_content": "thought",
                    },
                    "finish_reason": "stop",
                }
            ],
        }
    )
    stream = OpenAILegacyStreamedMessage(
        completion,
        "reasoning",
        "m",
        preserve_empty_reasoning_content=False,
    )
    parts = [p async for p in stream]
    assert isinstance(parts[0], ThinkPart) and parts[0].think == "thought"
    assert isinstance(parts[1], TextPart) and parts[1].text == "Hi"


async def test_openai_legacy_generation_kwargs():
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="gpt-4.1", api_key="test-key", stream=False
        ).with_generation_kwargs(temperature=0.7, max_tokens=2048)
        stream = await provider.generate("", [], [Message(role="user", content="Hi")])
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert (body["temperature"], body["max_tokens"]) == snapshot((0.7, 2048))


async def test_openai_legacy_with_thinking():
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(model="gpt-4.1", api_key="test-key", stream=False).with_thinking(
            "high"
        )
        stream = await provider.generate("", [], [Message(role="user", content="Think")])
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert body["reasoning_effort"] == snapshot("high")


async def test_openai_legacy_auto_reasoning_effort_when_history_has_think_part():
    """When reasoning_effort is not set but history contains ThinkPart and reasoning_key is
    configured, reasoning_effort should be auto-set to avoid server validation errors.

    Reproduces: https://github.com/MoonshotAI/kimi-cli/issues/1616
    """
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        # Provider with reasoning_key but NO explicit reasoning_effort
        provider = OpenAILegacy(
            model="kimi-k2.5",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
        )
        history = [
            Message(role="user", content="Hello"),
            Message(
                role="assistant",
                content=[ThinkPart(think="Let me think..."), TextPart(text="Hi!")],
            ),
            Message(role="user", content="How are you?"),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        # reasoning_effort should be auto-set because history contains ThinkPart
        assert body["reasoning_effort"] == "medium"
        # reasoning_content should still be present in the message
        assert body["messages"][1]["reasoning_content"] == "Let me think..."


async def test_openai_legacy_no_auto_reasoning_effort_without_think_part():
    """When history has no ThinkPart, reasoning_effort should remain unset."""
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="kimi-k2.5",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
        )
        history = [
            Message(role="user", content="Hello"),
            Message(role="assistant", content="Hi!"),
            Message(role="user", content="How are you?"),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert "reasoning_effort" not in body


async def test_openai_legacy_no_auto_reasoning_effort_without_reasoning_key():
    """When reasoning_key is not configured, reasoning_effort should not be auto-set
    even if history has ThinkPart (ThinkPart would be silently dropped)."""
    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        # No reasoning_key configured
        provider = OpenAILegacy(
            model="some-model",
            api_key="test-key",
            stream=False,
        )
        history = [
            Message(role="user", content="Hello"),
            Message(
                role="assistant",
                content=[ThinkPart(think="Thinking..."), TextPart(text="Hi!")],
            ),
            Message(role="user", content="How are you?"),
        ]
        stream = await provider.generate("", [], history)
        async for _ in stream:
            pass
        body = json.loads(mock.calls.last.request.content.decode())
        assert "reasoning_effort" not in body


async def test_openai_legacy_raw_request_logging(tmp_path, monkeypatch):
    request_log = tmp_path / "requests.jsonl"
    response_log = tmp_path / "responses.jsonl"
    monkeypatch.setenv("KIMI_BENCHMARK_RAW_REQUEST_JSONL", str(request_log))
    monkeypatch.setenv("KIMI_BENCHMARK_RAW_RESPONSE_JSONL", str(response_log))
    monkeypatch.setenv("KIMI_BENCHMARK_SUBJECT_HTTP_STEP", "7")

    with respx.mock(base_url="https://api.openai.com") as mock:
        mock.post("/v1/chat/completions").mock(
            return_value=Response(200, json=make_chat_completion_response())
        )
        provider = OpenAILegacy(
            model="deepseek-v4-pro",
            api_key="test-key",
            stream=False,
            reasoning_key="reasoning_content",
        ).with_thinking("high")
        stream = await provider.generate("", [], [Message(role="user", content="Hi")])
        async for _ in stream:
            pass

    request_row = json.loads(request_log.read_text(encoding="utf-8"))
    response_row = json.loads(response_log.read_text(encoding="utf-8"))
    assert request_row["event"] == "request"
    assert request_row["benchmark_subject_http_step"] == "7"
    assert request_row["payload"]["model"] == "deepseek-v4-pro"
    assert request_row["payload"]["messages"] == [{"role": "user", "content": "Hi"}]
    assert request_row["payload"]["reasoning_effort"] == "high"
    assert response_row["event"] == "response"
