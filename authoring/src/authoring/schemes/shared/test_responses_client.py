"""No API key needed: python -m unittest discover -s src/authoring/schemes/shared -p 'test_*.py'."""

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

sys.path[:0] = [str(Path(__file__).resolve().parents[3]),
               str(Path(__file__).resolve().parents[2])]

from autogen_core import CancellationToken, FunctionCall, Image
from autogen_core.models import (
    AssistantMessage, FunctionExecutionResult, FunctionExecutionResultMessage,
    SystemMessage, UserMessage,
)
from autogen_core.tools import FunctionTool
from PIL import Image as PILImage
from schemes.shared.llm import make_client, aggregate_usage
from schemes.shared.orchestrator import ReviewDecisionInteractive
from schemes.shared.responses_client import ResponsesClient, _replay_item


class Output(SimpleNamespace):
    def model_dump(self, **kwargs):
        return {k: [v.model_dump() if isinstance(v, Output) else v for v in val]
                if isinstance(val, list) else val for k, val in vars(self).items()}


DECISION = '{"assessment":"ok","action":"CONFIRM","question":""}'


def message(text, phase="final_answer"):
    return Output(type="message", id="msg_1", role="assistant", phase=phase,
                  content=[Output(type="output_text", text=text, annotations=[])])


def response(outputs=None, status="completed"):
    return SimpleNamespace(id="resp_test", status=status, output=outputs or [message(DECISION)],
                           usage=SimpleNamespace(input_tokens=10, output_tokens=3),
                           incomplete_details="max_output_tokens", error=None)


class ResponsesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = make_client("gpt-6-astra", "offline-test", vision=True)
        await self.client._client.close()
        self.api = SimpleNamespace(create=AsyncMock())
        self.client._client = SimpleNamespace(responses=self.api, close=AsyncMock())
        self.messages = [SystemMessage(content="Use tools"), UserMessage(content="hello", source="user")]

    async def asyncTearDown(self):
        await self.client.close()

    async def test_factory_sends_every_openai_model_through_responses(self):
        for model in ("gpt-5.4", "gpt-6-sol", "gpt-6-luna", "gpt-6-astra-2026-09-01"):
            client = make_client(model, "offline-test")
            try:
                self.assertIs(type(client), ResponsesClient)
            finally:
                await client.close()

    async def test_tool_loop_replays_reasoning_and_parallel_call_ids(self):
        reasoning = Output(type="reasoning", id="rs_1", summary=[], encrypted_content="opaque")
        calls = [Output(type="function_call", id=f"fc_{i}", call_id=f"call_{i}",
                        name="echo", arguments='{"value":"hello"}') for i in range(2)]
        self.api.create.side_effect = [response([reasoning, *calls]), response()]

        def echo(value: str) -> str:
            return value

        tool = FunctionTool(echo, description="Echo", strict=True)
        first = await self.client.create(self.messages, tools=[tool], tool_choice=tool,
                                         json_output=ReviewDecisionInteractive)
        kwargs = self.api.create.call_args.kwargs
        self.assertEqual(kwargs["tools"][0]["type"], "function")
        self.assertNotIn("function", kwargs["tools"][0])
        self.assertEqual(kwargs["tool_choice"], {"type": "function", "name": "echo"})
        self.assertEqual(kwargs["text"]["format"]["type"], "json_schema")
        self.assertTrue(kwargs["text"]["format"]["strict"])
        self.assertFalse(kwargs["store"])
        self.assertEqual(first.finish_reason, "function_calls")
        self.assertEqual([c.id for c in first.content], ["call_0", "call_1"])
        history = self.messages + [AssistantMessage(content=first.content, source="author"),
            FunctionExecutionResultMessage(content=[FunctionExecutionResult(
                name="echo", call_id=f"call_{i}", content="hello") for i in range(2)])]
        final = await self.client.create(history, json_output=ReviewDecisionInteractive, tool_choice="none")
        replay = self.api.create.call_args.kwargs["input"]
        self.assertEqual(replay[2], reasoning.model_dump())
        self.assertEqual([r["call_id"] for r in replay if r.get("type") == "function_call_output"],
                         ["call_0", "call_1"])
        self.assertEqual(final.finish_reason, "stop")
        self.assertEqual(aggregate_usage(self.client), {"input_tokens": 20, "output_tokens": 6, "calls": 2,
                                                        "cached_input_tokens": 0, "service_tiers": []})
        # Changed history / another agent must not inherit the opaque reasoning.
        unrelated = [SystemMessage(content="Other agent"), *history[1:]]
        self.assertFalse(any(i.get("type") == "reasoning" for i in self.client._input(unrelated)))
        self.assertEqual(self.client._input(self.messages), replay[:2])

    async def test_billing_sums_cached_tokens_and_tiers_across_clients(self):
        other = make_client("gpt-5.4", "offline-test")
        await other._client.close()
        other._client = SimpleNamespace(responses=SimpleNamespace(create=AsyncMock()), close=AsyncMock())
        try:
            for client, tier in ((self.client, "default"), (other, "flex")):
                resp = response()
                resp.service_tier = tier
                resp.usage.input_tokens_details = SimpleNamespace(cached_tokens=7)
                client._client.responses.create.return_value = resp
                await client.create(self.messages)
            usage = aggregate_usage(self.client, other)
        finally:
            await other.close()
        self.assertEqual(usage["cached_input_tokens"], 14)
        self.assertEqual(usage["service_tiers"], ["default", "flex"])

    async def test_images_and_plain_assistant_history(self):
        self.api.create.return_value = response()
        messages = [*self.messages,
                    AssistantMessage(content="Previous result", source="author"),
                    UserMessage(content=["Review screenshot", Image(PILImage.new("RGB", (2, 2)))], source="renderer")]
        await self.client.create(messages, json_output=True)
        kwargs = self.api.create.call_args.kwargs
        self.assertEqual(kwargs["input"][0]["role"], "developer")
        self.assertEqual(kwargs["input"][-2], {"role": "assistant", "content": "Previous result"})
        parts = kwargs["input"][-1]["content"]
        self.assertEqual(parts[0]["type"], "input_text")
        self.assertTrue(parts[1]["image_url"].startswith("data:image/png;base64,"))
        self.assertEqual(kwargs["text"]["format"]["type"], "json_object")

    async def test_commentary_is_not_part_of_the_structured_answer(self):
        preamble = message("No spec or screenshot is available yet.", phase="commentary")
        self.api.create.return_value = response([preamble, message(DECISION)])
        result = await self.client.create(self.messages, json_output=ReviewDecisionInteractive)
        self.assertEqual(ReviewDecisionInteractive.model_validate_json(result.content).action, "CONFIRM")

    async def test_replay_keeps_message_phase(self):
        replay = _replay_item(message('{"action":"CONFIRM"}', phase="commentary"))
        self.assertEqual(replay["phase"], "commentary")

    async def test_incomplete_output_cannot_execute_tools(self):
        self.api.create.return_value = response([Output(type="function_call", call_id="call_partial",
            name="update_spec", arguments='{')], status="incomplete")
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            await self.client.create(self.messages)
        self.assertEqual(self.client.total_usage().completion_tokens, 3)
        self.assertFalse(self.client._response_outputs)

    async def test_cancellation_reaches_request(self):
        entered = asyncio.Event()

        async def wait_forever(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.api.create.side_effect = wait_forever
        token = CancellationToken()
        task = asyncio.create_task(self.client.create(self.messages, cancellation_token=token))
        await asyncio.wait_for(entered.wait(), timeout=2)
        token.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_stream_fallback_still_uses_responses(self):
        self.api.create.return_value = response()
        results = [r async for r in self.client.create_stream(self.messages)]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].finish_reason, "stop")
        self.api.create.assert_awaited_once()

    async def test_refusal_and_history_overrides_are_not_silent(self):
        self.api.create.return_value = response([Output(type="message", content=[Output(type="refusal", refusal="No")])])
        with self.assertRaisesRegex(RuntimeError, "refused"):
            await self.client.create(self.messages)
        with self.assertRaisesRegex(ValueError, "overrides"):
            await self.client.create(self.messages, extra_create_args={"previous_response_id": "other"})


if __name__ == "__main__":
    unittest.main()
