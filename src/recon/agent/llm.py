"""The LLM client abstraction the agent loop depends on, so unit tests never
call a real model -- see docs/agent.md "LLM client abstraction".

`AnthropicClient` wraps the real API. `ScriptedClient` replays a fixed list
of responses and never imports the SDK; every unit test and the fully
offline demo path use it instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

import anthropic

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
