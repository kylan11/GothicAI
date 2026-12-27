import asyncio
import json
import sys
from contextlib import aclosing

import pytest

from gothic_ai.llm import Done, LLMError, Message, TextDelta, Tool, ToolCall, ToolResult, Usage, make_backend
from gothic_ai.llm import claude as provider

TOOLS = [Tool("give", "Give a coin"), Tool("leave", "Walk away")]


def delta(kind, **kwargs):
    return {"type": "stream_event", "event": {"delta": {"type": kind, **kwargs}}}


async def test_claude_streams_dialogue_before_the_action(monkeypatch):
    model = make_backend("claude")
    assert model.model == "claude-haiku-4-5"

    async def events(argv, prompt, env):
        assert env["MAX_THINKING_TOKENS"] == "0"
        assert argv[argv.index("--tools") + 1] == ""
        assert {"--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence"} <= set(argv)
        schema = json.loads(argv[argv.index("--json-schema") + 1])
        actions = schema["properties"]["actions"]
        assert actions["minItems"] == 1
        assert [x["properties"]["name"]["const"] for x in actions["items"]["anyOf"]] == ["give"]
        assert json.loads(prompt)["messages"] == [{"role": "user", "content": "Help me."}]
        yield delta("text_delta", text="I will answer with JSON.")
        yield delta("input_json_delta", partial_json='{"text":"Take ')
        yield delta("input_json_delta", partial_json=r'\"this\".","actions":[')
        yield {"type": "result", "subtype": "success",
               "structured_output": {"text": 'Take "this".', "actions": [{"name": "give", "arguments": {}}]},
               "usage": {"input_tokens": 10, "cache_read_input_tokens": 3, "output_tokens": 9}}

    monkeypatch.setattr(provider, "_events", events)
    stream = model.stream(instructions="Play a mage.", messages=[Message("user", "Help me.")],
                          tools=TOOLS, allowed=["give"], tool_choice="required")
    first, second, call, done = [event async for event in stream]
    assert (first, second) == (TextDelta("Take "), TextDelta('"this".'))
    assert isinstance(call, ToolCall) and call.name == "give" and call.arguments == {} and call.call_id
    assert done == Done('Take "this".', (Message("assistant", 'Take "this".'), call), Usage(13, 3, 9))


async def test_claude_plain_reply_preserves_rejection(monkeypatch):
    async def events(argv, prompt, env):
        assert "--json-schema" not in argv
        assert "MAX_THINKING_TOKENS" not in env
        last = json.loads(prompt)["messages"][-1]
        assert last == {"role": "tool", "content": "Rejected", "tool_call_id": "id"}
        yield delta("text_delta", text="I have ")
        yield {"type": "result", "subtype": "success", "result": "I have none."}

    monkeypatch.setattr(provider, "_events", events)
    messages = [ToolCall("give", {}, "id"), ToolResult("id", "Rejected")]
    stream = make_backend("claude", model="sonnet").stream(
        instructions="", messages=messages, tools=TOOLS, tool_choice="none",
    )
    first, last, done = [event async for event in stream]
    assert first.text + last.text == done.text == "I have none."


@pytest.mark.parametrize("actions", [[], [{"name": "leave", "arguments": {}}], [{"name": "give"}]])
async def test_invalid_or_unavailable_claude_actions(monkeypatch, actions):
    async def events(*args):
        yield {"type": "result", "subtype": "success", "structured_output": {"text": "", "actions": actions}}

    monkeypatch.setattr(provider, "_events", events)
    stream = make_backend("claude").stream(instructions="", messages=[], tools=TOOLS,
                                            allowed=["give"], tool_choice="required")
    with pytest.raises(LLMError):
        await anext(stream)


async def test_no_prompt_sent_without_personal_login(monkeypatch):
    monkeypatch.setattr(provider.claude, "login_error", lambda: "personal account required")
    with pytest.raises(LLMError, match="personal account required"):
        await anext(make_backend("claude").stream(instructions="private", messages=[]))


async def test_interruption_reaps_the_cli(monkeypatch):
    monkeypatch.setattr(provider.claude, "login_error", lambda: None)
    spawn = asyncio.create_subprocess_exec
    children = []

    async def track(*args, **kwargs):
        child = await spawn(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", track)
    argv = [sys.executable, "-c", "import time; print('{}', flush=True); time.sleep(20)"]
    async with asyncio.timeout(5), aclosing(provider._events(argv, b"hi", {})) as events:
        assert await anext(events) == {}
    assert children[0].returncode is not None
