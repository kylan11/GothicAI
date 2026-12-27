"""Claude Code print mode. Each request owns its history, including after a save reload."""

from __future__ import annotations

import asyncio
import json
import tempfile
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import aclosing
from typing import Any

from gothic_common import claude
from pydantic_core import from_json

from .base import Done, Item, LLMError, LLMEvent, Message, TextDelta, Tool, ToolCall, ToolChoice, Usage
from .openai_compat import chat_messages

_SYSTEM = (
    "This is a real-time game. Respond immediately without extended thinking on routine turns. "
    "Follow the game instructions in the input JSON. The messages are the conversation so far. "
    "System messages are game events or instructions. Answer the last turn only. "
    "A rejected game action never happened. Correct it without inventing a transfer. "
    "Preserve the requested language and mood tags. Never add speaker labels or stage directions."
)
_STRUCTURED = (
    " Start with StructuredOutput immediately. Write text first, then actions. Put only the reply in text "
    "(empty for silent actions). Use actions for game function calls, or [] when no action is needed."
)


def _schema(tools: list[Tool], required: bool) -> str:
    calls = [{
        "type": "object",
        "description": tool.description,
        "properties": {"name": {"const": tool.name}, "arguments": tool.parameters},
        "required": ["name", "arguments"],
        "additionalProperties": False,
    } for tool in tools]
    return json.dumps({
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "actions": {"type": "array", "items": {"anyOf": calls}, "minItems": int(required)},
        },
        "required": ["text", "actions"],
        "additionalProperties": False,
    }, ensure_ascii=False, separators=(",", ":"))


async def _events(argv: list[str], prompt: bytes, env: dict[str, str]) -> AsyncIterator[dict[str, Any]]:
    if error := await asyncio.to_thread(claude.login_error):
        raise LLMError(error)
    with tempfile.TemporaryDirectory() as cwd:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=2**22,
            )
        except OSError as err:
            raise LLMError(f"Cannot start Claude Code: {err.strerror}") from err
        try:
            assert proc.stdin and proc.stdout
            proc.stdin.write(prompt)
            await proc.stdin.drain()
            proc.stdin.close()
            async for line in proc.stdout:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise LLMError("Invalid Claude Code event")
                yield event
            if await proc.wait():
                raise LLMError("Claude Code failed. Check your login, CLI version and plan usage.")
        except (ValueError, OSError) as err:
            raise LLMError("Claude Code stream interrupted") from err
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.communicate()


class ClaudeBackend:
    name = "claude"

    def __init__(self, model: str, effort: str):
        self.model = model
        self.effort = effort

    async def aclose(self) -> None:
        pass

    async def stream(
        self, *, instructions: str, messages: Sequence[Item], tools: list[Tool] | None = None,
        tool_choice: ToolChoice | None = None, allowed: Collection[str] | None = None,
        cache_key: str | None = None, temperature: float | None = None, max_tokens: int | None = None,
        grammar: str | None = None,
    ) -> AsyncIterator[LLMEvent]:
        offered = [t for t in tools or [] if allowed is None or t.name in allowed]
        if tool_choice == "none":
            offered = []
        required = tool_choice == "required"
        if required and not offered:
            raise LLMError("Claude has no permitted actions for a required call")
        argv = [
            "claude", "-p", *claude.ISOLATION, "--strict-mcp-config", "--tools", "",
            "--disable-slash-commands", "--permission-mode", "dontAsk", "--no-session-persistence",
            "--no-chrome", "--model", self.model, "--effort", self.effort,
            "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--system-prompt", _SYSTEM + (_STRUCTURED if offered else ""),
        ]
        if offered:
            argv += ["--json-schema", _schema(offered, required)]
        prompt = json.dumps({"instructions": instructions, "messages": chat_messages(messages)},
                            ensure_ascii=False).encode()
        text = partial = ""
        result = None
        env = claude.environment()
        if self.model == "claude-haiku-4-5" and self.effort == "low":
            env["MAX_THINKING_TOKENS"] = "0"
        async with aclosing(_events(argv, prompt, env)) as events:
            async for msg in events:
                if msg.get("type") == "result":
                    result = msg
                elif msg.get("type") == "stream_event":
                    delta = msg["event"].get("delta", {})
                    if not offered and delta.get("type") == "text_delta":
                        text += delta["text"]
                        yield TextDelta(delta["text"])
                    elif offered and delta.get("type") == "input_json_delta" and delta.get("partial_json"):
                        # Start TTS before the action arguments arrive. Never speak the JSON envelope.
                        partial += delta["partial_json"]
                        try:
                            parsed = from_json(partial, allow_partial="trailing-strings")
                        except ValueError:
                            continue
                        reply = parsed.get("text") if isinstance(parsed, dict) else None
                        if isinstance(reply, str) and reply.startswith(text) and reply != text:
                            yield TextDelta(reply[len(text):])
                            text = reply
        if not result or result.get("is_error") or result.get("subtype") != "success":
            raise LLMError("Claude Code returned no successful result. Check model access and plan usage.")
        output = result.get("structured_output") if offered else {"text": result.get("result"), "actions": []}
        if not isinstance(output, dict) or not isinstance(output.get("text"), str):
            raise LLMError("Claude Code returned no reply")
        reply, actions = output["text"], output.get("actions")
        if not reply.startswith(text) or not isinstance(actions, list) or (required and not actions):
            raise LLMError("Incomplete Claude response")
        items: list[Item] = [Message("assistant", reply)] if reply else []
        names = {t.name for t in offered}
        for action in actions:
            if not isinstance(action, dict) or not isinstance(action.get("arguments"), dict):
                raise LLMError("Invalid Claude action")
            name, args = action.get("name"), action["arguments"]
            if not isinstance(name, str) or name not in names:
                raise LLMError("Claude requested an unavailable action")
            items.append(ToolCall(name, args, uuid.uuid4().hex, json.dumps(args, ensure_ascii=False)))
        if reply != text:
            yield TextDelta(reply[len(text):])
        for item in items:
            if isinstance(item, ToolCall):
                yield item
        usage = result.get("usage") or {}
        cached = usage.get("cache_read_input_tokens", 0)
        total = usage.get("input_tokens", 0) + cached + usage.get("cache_creation_input_tokens", 0)
        yield Done(reply, tuple(items), Usage(total, cached, usage.get("output_tokens", 0)))
