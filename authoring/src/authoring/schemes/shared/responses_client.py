"""AutoGen adapter that sends every OpenAI model through the Responses API.

AutoGen still owns the conversation and executes the tools. Replay complete
Responses output (including encrypted reasoning) when its matching assistant
message comes back, without keeping a server-side conversation or mixing agents.
"""

from __future__ import annotations

import asyncio
import hashlib
import json

from autogen_core import FunctionCall, Image
from autogen_core.models import (
    AssistantMessage, CreateResult, FunctionExecutionResultMessage,
    RequestUsage, SystemMessage, UserMessage,
)
from autogen_core.tools import Tool
from autogen_ext.models.openai import OpenAIChatCompletionClient
from openai.lib._parsing._responses import type_to_text_format_param
from pydantic import BaseModel

import config
from schemes.shared.llm import add_billing


def _history_key(items, content):
    if isinstance(content, list):
        content = [dict(id=c.id, name=c.name, arguments=c.arguments) for c in content]
    value = json.dumps([items, content], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def _replay_item(output):
    # keeps `phase`, which these models need on replayed messages
    return output.model_dump(exclude_none=True)


class ResponsesClient(OpenAIChatCompletionClient):
    """Retain AutoGen configuration/usage interfaces, replace its API transport.

    Raw output replay is local to this client and matches the entire history
    prefix, so resets and separate agents cannot inherit another conversation.
    Like the current schemes, this adapter makes non-streaming requests.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.call_count = 0
        self.billing = {}
        self._response_outputs = {}

    def _input(self, messages):
        items = []
        for message in messages:
            if isinstance(message, SystemMessage):
                items.append({"role": "developer", "content": message.content})
            elif isinstance(message, UserMessage):
                content = message.content
                if isinstance(content, list):
                    content = [
                        {"type": "input_image", "image_url": part.data_uri, "detail": "auto"}
                        if isinstance(part, Image) else {"type": "input_text", "text": part}
                        for part in content
                    ]
                items.append({"role": "user", "content": content})
            elif isinstance(message, AssistantMessage):
                original = self._response_outputs.get(_history_key(items, message.content))
                if original is not None:
                    items.extend(original)
                elif isinstance(message.content, str):
                    items.append({"role": "assistant", "content": message.content})
                else:
                    items.extend({"type": "function_call", "call_id": c.id,
                                  "name": c.name, "arguments": c.arguments}
                                 for c in message.content)
            elif isinstance(message, FunctionExecutionResultMessage):
                items.extend({"type": "function_call_output", "call_id": r.call_id,
                              "output": r.content} for r in message.content)
            else:
                raise TypeError(f"Unsupported AutoGen message: {type(message).__name__}")
        return items

    async def create(self, messages, *, tools=(), tool_choice="auto", json_output=None,
                     extra_create_args=None, cancellation_token=None):
        items = self._input(messages)
        args = dict(extra_create_args or {})
        # History belongs to AutoGen; callers must not replace it or enable storage.
        forbidden = {"input", "previous_response_id", "conversation", "store", "stream"} & args.keys()
        if forbidden:
            raise ValueError(f"Unsupported Responses overrides: {sorted(forbidden)}")
        args.update(model=self._create_args["model"], input=items, store=False,
                    include=["reasoning.encrypted_content"])
        args = {**config.reasoning_args(config.AUTHORING_REASONING_EFFORT), **args}
        if tools:
            schemas = [t.schema if isinstance(t, Tool) else t for t in tools]
            args["tools"] = [{"type": "function", "name": t["name"],
                              "description": t.get("description", ""),
                              "parameters": t["parameters"], "strict": t.get("strict", False)}
                             for t in schemas]
            if isinstance(tool_choice, Tool):
                if tool_choice.schema["name"] not in {t["name"] for t in schemas}:
                    raise ValueError("tool_choice is not in tools")
                args["tool_choice"] = {"type": "function", "name": tool_choice.schema["name"]}
            else:
                args["tool_choice"] = tool_choice
        elif tool_choice not in ("auto", "none"):
            raise ValueError("tool_choice requires tools")

        if isinstance(json_output, type) and issubclass(json_output, BaseModel):
            # Strict schema without responses.parse, which also parses commentary
            # messages as JSON; AutoGen validates the final answer itself.
            args["text"] = {"format": type_to_text_format_param(json_output)}
        elif json_output is True:
            args["text"] = {"format": {"type": "json_object"}}
        request = self._client.responses.create(**args)
        self.call_count += 1
        task = asyncio.ensure_future(request)
        if cancellation_token is not None:
            cancellation_token.link_future(task)
        response = await task
        add_billing(self.billing, response)
        usage = RequestUsage(
            prompt_tokens=response.usage.input_tokens if response.usage else 0,
            completion_tokens=response.usage.output_tokens if response.usage else 0,
        )
        for total in (self._actual_usage, self._total_usage):
            total.prompt_tokens += usage.prompt_tokens
            total.completion_tokens += usage.completion_tokens
        if response.status != "completed":
            # Never let AutoGen execute a truncated tool call or accept partial JSON.
            raise RuntimeError(f"Responses request {response.id} ended with {response.status}: "
                               f"{response.incomplete_details or response.error}")
        calls = [FunctionCall(id=o.call_id, name=o.name, arguments=o.arguments)
                 for o in response.output if o.type == "function_call"]
        refusals = [c.refusal for o in response.output if o.type == "message"
                    for c in o.content if c.type == "refusal"]
        if refusals:
            raise RuntimeError("Model refused the request: " + " ".join(refusals))
        # commentary is a preamble to tool calls, not part of the answer
        content = calls or "".join(c.text for o in response.output
                                   if o.type == "message" and getattr(o, "phase", None) != "commentary"
                                   for c in o.content if c.type == "output_text")
        if not content:
            raise RuntimeError(f"Responses request {response.id} returned no text or tool calls")
        self._response_outputs[_history_key(items, content)] = [
            _replay_item(o) for o in response.output
        ]
        return CreateResult(finish_reason="function_calls" if calls else "stop",
                            content=content, usage=usage, cached=False)

    async def create_stream(self, *args, **kwargs):
        # Buffered fallback for AutoGen callers; never fall back to Chat Completions.
        yield await self.create(*args, **kwargs)

    def remaining_tokens(self, messages, *, tools=()):
        # AutoGen's model registry knows none of these models; only Astra's window is set here.
        if self._create_args["model"].startswith("gpt-6-astra"):
            return 1_050_000 - self.count_tokens(messages, tools=tools)
        return super().remaining_tokens(messages, tools=tools)

    async def close(self):
        self._response_outputs.clear()
        await super().close()
