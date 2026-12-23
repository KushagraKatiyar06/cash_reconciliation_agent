"""Tests for the Anthropic <-> OpenAI translation helpers used by
OpenAICompatibleClient (e.g. UF NaviGator AI Toolkit). These are pure
functions -- no network, no SDK calls -- see docs/conventions.md "Testing".
"""

from __future__ import annotations

from types import SimpleNamespace

from recon.agent.llm import (
    TextBlock,
    ToolUseBlock,
    _messages_to_openai,
    _parse_tool_arguments,
    _response_from_openai,
    _tools_to_openai,
)


def test_tools_to_openai_translates_shape():
    anthropic_tools = [
        {
            "name": "classify",
            "description": "Records a finding.",
            "input_schema": {"type": "object", "properties": {"record_id": {"type": "string"}}},
        }
    ]
    openai_tools = _tools_to_openai(anthropic_tools)
    assert openai_tools == [
        {
            "type": "function",
            "function": {
                "name": "classify",
                "description": "Records a finding.",
                "parameters": {"type": "object", "properties": {"record_id": {"type": "string"}}},
            },
        }
    ]


def test_messages_to_openai_plain_user_text():
    result = _messages_to_openai("be helpful", [{"role": "user", "content": "hello"}])
    assert result == [
        {"role": "system", "content": "be helpful"},
        {"role": "user", "content": "hello"},
    ]


def test_messages_to_openai_assistant_text_and_tool_use():
    messages = [
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me check."},
                {"type": "tool_use", "id": "t1", "name": "list_exceptions", "input": {}},
            ],
        }
    ]
    result = _messages_to_openai("sys", messages)
    assistant = result[1]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == "Let me check."
    assert assistant["tool_calls"] == [
        {"id": "t1", "type": "function", "function": {"name": "list_exceptions", "arguments": "{}"}}
    ]


def test_messages_to_openai_assistant_tool_use_only_has_null_content():
    messages = [
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "list_exceptions", "input": {}}],
        }
    ]
    result = _messages_to_openai("sys", messages)
    assert result[1]["content"] is None


def test_messages_to_openai_tool_result_expands_to_tool_messages():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": '{"ok": true}'},
                {"type": "tool_result", "tool_use_id": "t2", "content": '{"ok": false}'},
            ],
        }
    ]
    result = _messages_to_openai("sys", messages)
    assert result[1:] == [
        {"role": "tool", "tool_call_id": "t1", "content": '{"ok": true}'},
        {"role": "tool", "tool_call_id": "t2", "content": '{"ok": false}'},
    ]


def _fake_completion(*, content=None, tool_calls=None, finish_reason="stop", usage=(10, 5)):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(message=message, finish_reason=finish_reason)
    usage_obj = (
        SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None
    )
    return SimpleNamespace(choices=[choice], usage=usage_obj)


def test_response_from_openai_text_only():
    completion = _fake_completion(content="hello there")
    resp = _response_from_openai(completion)
    assert resp.content == [TextBlock(text="hello there")]
    assert resp.stop_reason == "stop"
    assert resp.input_tokens == 10
    assert resp.output_tokens == 5


def test_response_from_openai_tool_calls():
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(name="escalate", arguments='{"record_id": "B1", "reason": "x"}'),
    )
    completion = _fake_completion(content=None, tool_calls=[tool_call])
    resp = _response_from_openai(completion)
    assert resp.content == [
        ToolUseBlock(id="call_1", name="escalate", input={"record_id": "B1", "reason": "x"})
    ]
    assert resp.stop_reason == "tool_use"


def test_response_from_openai_missing_usage_defaults_to_zero():
    completion = _fake_completion(content="hi", usage=None)
    resp = _response_from_openai(completion)
    assert resp.input_tokens == 0
    assert resp.output_tokens == 0


# --- _parse_tool_arguments: a gateway can return empty/malformed JSON for a
# tool call's arguments (observed live, via UF NaviGator) -- this must
# degrade gracefully, never crash the run. ---


def test_parse_tool_arguments_valid_json():
    assert _parse_tool_arguments('{"record_id": "B1"}') == {"record_id": "B1"}


def test_parse_tool_arguments_none():
    assert _parse_tool_arguments(None) == {}


def test_parse_tool_arguments_empty_string():
    assert _parse_tool_arguments("") == {}


def test_parse_tool_arguments_malformed_json():
    assert _parse_tool_arguments("not json at all") == {}


def test_parse_tool_arguments_valid_json_but_not_an_object():
    # e.g. a bare number or list -- still not usable as kwargs.
    assert _parse_tool_arguments("42") == {}
    assert _parse_tool_arguments("[1, 2, 3]") == {}


def test_response_from_openai_tool_call_with_malformed_arguments_does_not_crash():
    tool_call = SimpleNamespace(
        id="call_1", function=SimpleNamespace(name="list_exceptions", arguments="")
    )
    completion = _fake_completion(content=None, tool_calls=[tool_call])
    resp = _response_from_openai(completion)
    assert resp.content == [ToolUseBlock(id="call_1", name="list_exceptions", input={})]
