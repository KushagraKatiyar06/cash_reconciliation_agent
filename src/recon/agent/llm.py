"""The LLM client abstraction the agent loop depends on, so unit tests never
call a real model -- see docs/agent.md "LLM client abstraction".

`AnthropicClient` wraps the real Anthropic API. `OpenAICompatibleClient`
talks to any OpenAI-chat-completions-compatible gateway instead (e.g. UF's
NaviGator AI Toolkit, which also serves Claude models through that wire
format) -- it translates to/from the same Anthropic-shaped message
transcript `loop.py` builds, so nothing above this module needs to know
which provider is in use. `ScriptedClient` replays a fixed list of
responses and never imports either SDK; every unit test and the fully
offline demo path use it instead.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import openai

from recon import config


@dataclass
class TextBlock:
    text: str


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict


ContentBlock = TextBlock | ToolUseBlock


@dataclass
class LLMResponse:
    content: list[ContentBlock] = field(default_factory=list)
    stop_reason: str = "end_turn"
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def tool_uses(self) -> list[ToolUseBlock]:
        return [block for block in self.content if isinstance(block, ToolUseBlock)]

    @property
    def text(self) -> str:
        return "".join(block.text for block in self.content if isinstance(block, TextBlock))


class LLMClient(Protocol):
    model: str

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> LLMResponse: ...


class AnthropicClient:
    """Thin wrapper over the real Anthropic Messages API. Never used in
    unit tests -- see docs/conventions.md "Testing".
    """

    def __init__(self, model: str | None = None, max_tokens: int = 4096):
        self.model = model or config.MODEL
        self._max_tokens = max_tokens
        self._client = anthropic.Anthropic()

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> LLMResponse:
        response = self._client.messages.create(
            model=self.model,
            max_tokens=self._max_tokens,
            system=system,
            tools=tools,
            messages=messages,
        )
        content: list[ContentBlock] = []
        for block in response.content:
            if block.type == "text":
                content.append(TextBlock(text=block.text))
            elif block.type == "tool_use":
                content.append(ToolUseBlock(id=block.id, name=block.name, input=block.input))
        return LLMResponse(
            content=content,
            stop_reason=response.stop_reason,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )


def _tools_to_openai(tools: list[dict]) -> list[dict]:
    """Anthropic-style {name, description, input_schema} -> OpenAI-style
    {"type": "function", "function": {name, description, parameters}}.
    """
    return [
        {
            "type": "function",
            "function": {
                "name": tool["name"],
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
            },
        }
        for tool in tools
    ]


def _messages_to_openai(system: str, messages: list[dict]) -> list[dict]:
    """Translate the Anthropic-shaped running transcript (how `loop.py`
    builds it) into OpenAI chat-completions messages. One Anthropic
    "tool_result" user message can expand into several OpenAI "tool"
    messages, since OpenAI wants one message per tool result.
    """
    openai_messages: list[dict] = [{"role": "system", "content": system}]
    for message in messages:
        role = message["role"]
        content = message["content"]

        if isinstance(content, str):
            openai_messages.append({"role": role, "content": content})
            continue

        if role == "assistant":
            text_parts = [block["text"] for block in content if block["type"] == "text"]
            tool_calls = [
                {
                    "id": block["id"],
                    "type": "function",
                    "function": {"name": block["name"], "arguments": json.dumps(block["input"])},
                }
                for block in content
                if block["type"] == "tool_use"
            ]
            assistant_message: dict = {"role": "assistant", "content": "".join(text_parts) or None}
            if tool_calls:
                assistant_message["tool_calls"] = tool_calls
            openai_messages.append(assistant_message)
        else:
            # A "user" message here is either plain text or a batch of
            # tool_result blocks (never both, per how loop.py builds it).
            for block in content:
                if block["type"] == "tool_result":
                    openai_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": block["tool_use_id"],
                            "content": block["content"],
                        }
                    )
                elif block["type"] == "text":
                    openai_messages.append({"role": "user", "content": block["text"]})
    return openai_messages


def _parse_tool_arguments(raw: str | None) -> dict:
    """Some gateways occasionally return empty or malformed JSON for a tool
    call's arguments (observed live, via UF NaviGator). Degrade to an empty
    dict instead of crashing the whole run -- the tool dispatcher already
    turns a missing/wrong argument into a normal {"ok": False, "error": ...}
    result the model can see and correct, rather than this being fatal.
    """
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _response_from_openai(completion: Any) -> LLMResponse:
    choice = completion.choices[0]
    message = choice.message
    content: list[ContentBlock] = []
    if message.content:
        content.append(TextBlock(text=message.content))

    tool_calls = getattr(message, "tool_calls", None) or []
    for call in tool_calls:
        content.append(
            ToolUseBlock(
                id=call.id,
                name=call.function.name,
                input=_parse_tool_arguments(call.function.arguments),
            )
        )

    stop_reason = "tool_use" if tool_calls else (choice.finish_reason or "end_turn")
    usage = completion.usage
    return LLMResponse(
        content=content,
        stop_reason=stop_reason,
        input_tokens=getattr(usage, "prompt_tokens", 0) if usage else 0,
        output_tokens=getattr(usage, "completion_tokens", 0) if usage else 0,
    )


class OpenAICompatibleClient:
    """Talks to any OpenAI-chat-completions-compatible endpoint. See the
    module docstring; `make_navigator_client` below is the UF-specific
    convenience constructor.
    """

    def __init__(self, *, model: str, base_url: str, api_key: str, max_tokens: int = 4096):
        self.model = model
        self._max_tokens = max_tokens
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key)

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> LLMResponse:
        completion = self._client.chat.completions.create(
            model=self.model,
            max_tokens=self._max_tokens,
            messages=_messages_to_openai(system, messages),
            tools=_tools_to_openai(tools) if tools else openai.NOT_GIVEN,
        )
        return _response_from_openai(completion)


def make_navigator_client(model: str | None = None) -> OpenAICompatibleClient:
    """UF NaviGator AI Toolkit -- an OpenAI-compatible alternative to a
    direct Anthropic API key. Reads the key from NAVIGATOR_TOOLKIT_API_KEY
    (never hardcoded, never logged). Defaults to an open-weight model your
    key's tier already has access to -- see config.NAVIGATOR_DEFAULT_MODEL.
    """
    api_key = os.environ.get(config.NAVIGATOR_API_KEY_ENV)
    if not api_key:
        raise RuntimeError(
            f"{config.NAVIGATOR_API_KEY_ENV} is not set -- export it before using "
            "--provider navigator"
        )
    return OpenAICompatibleClient(
        model=model or config.NAVIGATOR_DEFAULT_MODEL,
        base_url=config.NAVIGATOR_BASE_URL,
        api_key=api_key,
    )


class ScriptedClient:
    """Replays a fixed list of LLMResponse objects, one per `create` call.
    Once exhausted, returns a plain end-of-turn response so a test that
    under-scripts a scenario fails on an assertion, not a crash.
    """

    def __init__(self, responses: list[LLMResponse], model: str = "scripted-model"):
        self.model = model
        self._responses = list(responses)
        self._index = 0
        self.calls: list[dict] = []  # recorded for test introspection

    def create(self, *, system: str, tools: list[dict], messages: list[dict]) -> LLMResponse:
        self.calls.append({"system": system, "tools": tools, "messages": messages})
        if self._index >= len(self._responses):
            return LLMResponse(
                content=[TextBlock(text="(scripted client: no more responses)")],
                stop_reason="end_turn",
            )
        response = self._responses[self._index]
        self._index += 1
        return response
