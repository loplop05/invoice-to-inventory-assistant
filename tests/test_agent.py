"""Real Pydantic AI execution with local FunctionModels and mocked HTTP only."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock, patch

import httpx
from openai import AsyncOpenAI
from pydantic import StrictInt
from pydantic_ai import Agent, Tool
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from invoice_app.invoice_agent import AgentSettings, InvoiceAgentError, OpenAIInvoiceAgent
from tests.helpers import OfflineTestCase, proposal


def response(*, calls=(), draft=None):
    parts = list(calls)
    if draft is not None:
        parts.append(TextPart(draft.model_dump_json()))
    return ModelResponse(parts=parts, provider_response_id="fake-response",
                         usage=RequestUsage(input_tokens=10, output_tokens=20))


def tool_call(name="lookup", arguments="{}"):
    return ToolCallPart(name, arguments)


def fake_model(responses=None):
    reply = Mock(side_effect=responses)

    async def answer(messages, info):
        return reply(messages=list(messages), info=info)

    model = FunctionModel(answer, model_name="offline-fake")
    model.reply = reply
    return model


def lookup_tool(handler):
    def lookup(a: StrictInt = 1, b: StrictInt = 2):
        return handler({"a": a, "b": b})
    return Tool(lookup, takes_ctx=False, name="lookup", strict=True, sequential=True, max_retries=0)


def sdk_response(output):
    return {
        "id": "resp_offline", "object": "response", "created_at": 1,
        "status": "completed", "model": "gpt-4o-mini", "error": None,
        "incomplete_details": None, "instructions": None, "metadata": {}, "output": output,
        "parallel_tool_calls": False, "tools": [], "tool_choice": "auto",
        "temperature": 1, "top_p": 1, "truncation": "disabled",
        "usage": {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30,
                  "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
    }


def sdk_proposal_message():
    return {"type": "message", "id": "msg_offline", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": proposal().model_dump_json(), "annotations": []}]}


class AgentTests(OfflineTestCase):
    def make_agent(self, responses, *, tools=(), rounds=2, model_calls=10, tool_calls=16):
        model = fake_model(responses)
        agent = OpenAIInvoiceAgent(model=model, settings=AgentSettings(
            model="offline-fake", max_tool_rounds=rounds,
            max_model_calls=model_calls, max_tool_calls=tool_calls,
        ), tools=tools)
        return agent, model.reply

    def test_one_failed_request_recovers_and_preserves_raw_output(self):
        draft = proposal()
        draft.items[0].supplier_sku.value = "4006381333931"
        agent, reply = self.make_agent([ModelAPIError("offline-fake", "temporary"), response(draft=draft)])
        run = agent.extract("Fictional invoice text")
        self.assertEqual(reply.call_count, 2)
        self.assertEqual(run.response_id, "fake-response")
        self.assertEqual(run.proposal.items[0].barcode.value, "4006381333931")
        self.assertEqual(run.raw_proposal, draft)
        self.assertEqual(run.validation_issues, ())
        self.assertFalse(reply.call_args.kwargs["info"].model_settings["openai_store"])
        self.assertEqual(run.usage["model_retries"], 1)
        self.assertEqual((run.usage["input_tokens"], run.usage["output_tokens"]), (10, 20))

    def test_two_failed_requests_stop_and_keep_safe_metadata(self):
        agent, reply = self.make_agent([ModelAPIError("offline-fake", "secret")] * 2)
        with self.assertRaisesRegex(InvoiceAgentError, "after one retry") as caught:
            agent.extract("Fictional invoice")
        self.assertEqual(reply.call_count, 2)
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(caught.exception.usage["model_calls"], 2)

    def test_retry_budget_is_shared_across_tool_rounds(self):
        handler = Mock(return_value=[])
        agent, reply = self.make_agent([
            ModelAPIError("offline-fake", "first"), response(calls=[tool_call()]),
            ModelAPIError("offline-fake", "second"),
        ], tools=(lookup_tool(handler),))
        with self.assertRaisesRegex(InvoiceAgentError, "after one retry"):
            agent.extract("Fictional invoice")
        self.assertEqual(reply.call_count, 3)
        handler.assert_called_once()

    def test_empty_input_and_missing_structured_output_fail(self):
        agent, reply = self.make_agent([response(), response()])
        with self.assertRaisesRegex(InvoiceAgentError, "no readable text"):
            agent.extract("   ")
        reply.assert_not_called()
        with self.assertRaisesRegex(InvoiceAgentError, "complete structured invoice"):
            agent.extract("Fictional invoice")
        self.assertLessEqual(reply.call_count, 2)

    def test_framework_retries_invalid_output_and_returns_typed_proposal(self):
        bad = ModelResponse(parts=[TextPart('{"items": []}')])
        agent, reply = self.make_agent([bad, response(draft=proposal())])
        self.assertEqual(agent.extract("Fictional invoice").proposal, proposal())
        self.assertEqual(reply.call_count, 2)

    def test_final_response_has_no_tools_for_round_request_and_tool_caps(self):
        for limits in ({"rounds": 1}, {"model_calls": 2}, {"tool_calls": 1}):
            with self.subTest(limits=limits):
                handler = Mock(return_value={"text": "corroborating reading"})
                agent, reply = self.make_agent([response(calls=[tool_call()]), response(draft=proposal())],
                                               tools=(lookup_tool(handler),), **limits)
                self.assertEqual(agent.extract("Fictional invoice").validation_issues, ())
                self.assertEqual(reply.call_args.kwargs["info"].function_tools, [])
                self.assertEqual(reply.call_args.kwargs["info"].model_settings["tool_choice"], "none")
                self.assertEqual(reply.call_count, 2)
                handler.assert_called_once()

    def test_single_request_budget_and_failed_retry_reserve_output(self):
        for replies, count in (([response(draft=proposal())], 1),
                               ([ModelAPIError("offline-fake", "first"), response(draft=proposal())], 2)):
            agent, reply = self.make_agent(replies, model_calls=count)
            agent.extract("Fictional invoice")
            self.assertEqual(reply.call_args.kwargs["info"].function_tools, [])
            self.assertEqual(reply.call_args.kwargs["info"].model_settings["tool_choice"], "none")

    def test_unknown_tool_and_malformed_arguments_never_reach_handler(self):
        for call in [tool_call(name="raw_sql"), tool_call(arguments="[]"), tool_call(arguments="{"),
                     tool_call(arguments='{"a":true}'), tool_call(arguments='{"path":"other.pdf"}')]:
            with self.subTest(call=call):
                handler = Mock()
                agent, reply = self.make_agent([response(calls=[call])], tools=(lookup_tool(handler),))
                with self.assertRaises(InvoiceAgentError):
                    agent.extract("Fictional invoice")
                handler.assert_not_called()
                self.assertEqual(reply.call_count, 1)

    def test_failed_tool_is_recorded_and_framework_delivers_safe_error(self):
        agent, reply = self.make_agent([response(calls=[tool_call()]), response(draft=proposal())],
            tools=(lookup_tool(Mock(side_effect=RuntimeError("secret"))),))
        run = agent.extract("Fictional invoice")
        self.assertEqual(run.tool_calls[0].error, "Approved tool failed.")
        self.assertIsNotNone(run.tool_calls[0].started_at)
        returns = [part for message in reply.call_args.kwargs["messages"]
                   for part in message.parts if isinstance(part, ToolReturnPart)]
        self.assertIn("Approved tool failed", str(returns[-1].content))
        self.assertNotIn("secret", str(returns[-1].content))

    def test_repeated_tool_requests_stop_and_reuse_actual_outcome(self):
        for failure in (False, True):
            handler = Mock(return_value={"answer": "real fake outcome"},
                           side_effect=RuntimeError("secret") if failure else None)
            agent, reply = self.make_agent([
                response(calls=[tool_call(arguments='{"b":2,"a":1}')]),
                response(calls=[tool_call(arguments='{ "a": 1, "b": 2 }')]),
            ], tools=(lookup_tool(handler),), rounds=8)
            with self.assertRaisesRegex(InvoiceAgentError, "no progress") as caught:
                agent.extract("Fictional invoice")
            handler.assert_called_once_with({"a": 1, "b": 2})
            self.assertEqual(reply.call_count, 2)
            self.assertEqual(caught.exception.usage["tool_cache_hits"], 1)
            first, cached = caught.exception.tool_calls
            self.assertFalse(first.cached)
            self.assertTrue(cached.cached)
            self.assertEqual((first.result, first.error, first.started_at, first.completed_at),
                             (cached.result, cached.error, cached.started_at, cached.completed_at))

    def test_parallel_repeated_calls_are_canonicalized_and_cached(self):
        handler = Mock(return_value=[])
        agent, reply = self.make_agent([
            response(calls=[tool_call(arguments='{"b":2,"a":1}'), tool_call(arguments='{"a":1,"b":2}')]),
            response(draft=proposal()),
        ], tools=(lookup_tool(handler),))
        run = agent.extract("Fictional invoice")
        handler.assert_called_once()
        self.assertEqual(run.usage["tool_requests"], 2)
        self.assertEqual(run.usage["tool_cache_hits"], 1)

    def test_model_call_cap_includes_failed_requests(self):
        agent, reply = self.make_agent([ModelAPIError("offline-fake", "temporary")], model_calls=1)
        with self.assertRaisesRegex(InvoiceAgentError, "total model-call limit") as caught:
            agent.extract("Fictional invoice")
        self.assertEqual(reply.call_count, 1)
        self.assertEqual(caught.exception.usage["model_calls"], 1)

    def test_parallel_tool_cap_rejects_whole_batch_before_execution(self):
        handler = Mock()
        agent, reply = self.make_agent([response(calls=[tool_call(), tool_call(), tool_call()])],
                                      tools=(lookup_tool(handler),), tool_calls=2)
        with self.assertRaisesRegex(InvoiceAgentError, "total tool-call limit"):
            agent.extract("Fictional invoice")
        handler.assert_not_called()
        self.assertEqual(reply.call_count, 1)

    def test_same_invoice_retry_retains_cache_but_different_text_clears_it(self):
        handler = Mock(return_value={"text": "alternate"})
        agent, reply = self.make_agent([
            response(calls=[tool_call()]), response(draft=proposal()),
            response(calls=[tool_call()]), response(draft=proposal()),
            response(calls=[tool_call()]), response(draft=proposal()),
        ], tools=(lookup_tool(handler),))
        first = agent.extract("Fictional invoice")
        second = agent.extract("Fictional invoice")
        handler.assert_called_once()
        self.assertEqual(second.usage["tool_executions"], 0)
        self.assertEqual(first.tool_calls[0].started_at, second.tool_calls[0].started_at)
        agent.extract("Different fictional invoice")
        self.assertEqual(handler.call_count, 2)

    def test_limits_are_loaded_from_environment_and_validate(self):
        values = {"OPENAI_MODEL": "offline-fake", "OPENAI_MAX_MODEL_CALLS": "3", "OPENAI_MAX_TOOL_CALLS": "4"}
        with patch.dict("os.environ", values, clear=True):
            settings = AgentSettings.from_environment()
        self.assertEqual((settings.max_model_calls, settings.max_tool_calls), (3, 4))
        with self.assertRaisesRegex(InvoiceAgentError, "positive integer"):
            AgentSettings(model="offline-fake", max_tool_calls=0)

    def test_actual_responses_adapter_uses_configured_model_native_output_and_no_storage(self):
        requests = []

        def handle(request):
            requests.append(request)
            return httpx.Response(200, json=sdk_response([sdk_proposal_message()]))

        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        client = AsyncOpenAI(api_key="offline-placeholder", http_client=http_client, max_retries=0)
        self.addCleanup(lambda: asyncio.run(client.close()))
        agent = OpenAIInvoiceAgent(client=client, settings=AgentSettings(model="gpt-4o-mini", max_model_calls=1))
        self.assertEqual(agent.extract("Fictional invoice").proposal, proposal())
        body = json.loads(requests[0].content)
        self.assertEqual(requests[0].url.path, "/v1/responses")
        self.assertEqual(body["model"], "gpt-4o-mini")
        self.assertFalse(body["store"])
        self.assertEqual(body["text"]["format"]["type"], "json_schema")
        self.assertEqual(body["max_output_tokens"], 2200)
        self.assertNotIn("previous_response_id", body)
        self.assertEqual(len(requests), 1)

    def test_responses_tool_round_uses_native_schema_and_preserves_local_result(self):
        requests = []

        def handle(request):
            requests.append(json.loads(request.content))
            output = [{"type": "function_call", "id": "fc_offline", "call_id": "call_offline",
                       "name": "read_invoice_text", "arguments": '{"page_number":1}', "status": "completed"}]
            return httpx.Response(200, json=sdk_response(output if len(requests) == 1 else [sdk_proposal_message()]))

        pages = []

        def read_page(page_number: StrictInt):
            pages.append(page_number)
            return {"text": "Independent local alternate reading", "page_number": page_number}

        tool = Tool(read_page, name="read_invoice_text", takes_ctx=False, strict=True, sequential=True)
        client = AsyncOpenAI(api_key="offline-placeholder", max_retries=0,
                             http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
        self.addCleanup(lambda: asyncio.run(client.close()))
        agent = OpenAIInvoiceAgent(client=client, tools=(tool,),
                                  settings=AgentSettings(model="gpt-4o-mini", max_model_calls=2))
        run = agent.extract("Fictional invoice")
        self.assertEqual(pages, [1])
        self.assertEqual(run.tool_calls[0].result["page_number"], 1)
        self.assertEqual(run.usage["model_calls"], 2)
        self.assertEqual(requests[0]["tools"][0]["name"], "read_invoice_text")
        self.assertTrue(requests[0]["tools"][0]["strict"])
        self.assertFalse(requests[0]["tools"][0]["parameters"]["additionalProperties"])
        returned = next(item for item in requests[1]["input"] if item.get("type") == "function_call_output")
        self.assertIn("Independent local alternate reading", returned["output"])
        self.assertEqual(requests[1].get("tools", []), [])
        self.assertIn(requests[1].get("tool_choice"), (None, "none"))
        self.assertTrue(all(body["store"] is False for body in requests))
        self.assertTrue(all(body["text"]["format"]["type"] == "json_schema" for body in requests))

    def test_owned_sdk_client_disables_automatic_retries_and_closes(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "offline-placeholder"}), patch(
            "invoice_app.invoice_agent.AsyncOpenAI", return_value=Mock(close=AsyncMock()),
        ) as factory, patch("invoice_app.invoice_agent.OpenAIResponsesModel", return_value=fake_model([response(draft=proposal())])):
            OpenAIInvoiceAgent(settings=AgentSettings(model="offline-fake")).extract("Fictional invoice")
        factory.assert_called_once_with(max_retries=0, timeout=60.0)
        factory.return_value.close.assert_awaited_once()

    def test_no_instrumentation_even_when_framework_global_default_is_enabled(self):
        with patch.object(Agent, "_instrument_default", True), patch(
            "pydantic_ai.capabilities.instrumentation.Instrumentation", side_effect=AssertionError("No remote tracing"),
        ):
            agent, _ = self.make_agent([response(draft=proposal())])
            self.assertEqual(agent.extract("Fictional invoice").proposal, proposal())

    def test_conversation_size_blocks_followup_and_retains_tool_evidence(self):
        handler = Mock(return_value="x" * 15000)
        agent, reply = self.make_agent([response(calls=[tool_call()])], tools=(lookup_tool(handler),))
        with patch("invoice_app.resource_limits.MAX_REQUEST_CHARS", 10000):
            with self.assertRaisesRegex(InvoiceAgentError, "conversation exceeds") as caught:
                agent.extract("Fictional invoice")
        self.assertEqual(reply.call_count, 1)
        self.assertEqual(caught.exception.tool_calls[0].result, "x" * 15000)

    def test_disabled_tools_cannot_execute_on_final_response(self):
        handler = Mock()
        agent, reply = self.make_agent([response(calls=[tool_call()])],
                                      tools=(lookup_tool(handler),), model_calls=1)
        with self.assertRaisesRegex(InvoiceAgentError, "unapproved or unavailable"):
            agent.extract("Fictional invoice")
        handler.assert_not_called()

    def test_framework_token_limit_fails_closed_and_retains_actual_usage(self):
        oversized = response(draft=proposal())
        oversized.usage.output_tokens = 4401
        agent, reply = self.make_agent([oversized], model_calls=2)
        with self.assertRaises(InvoiceAgentError) as caught:
            agent.extract("Fictional invoice")
        self.assertEqual(reply.call_count, 1)
        self.assertEqual(caught.exception.usage["output_tokens"], 4401)

    def test_deadline_stops_an_unresponsive_model_without_another_call(self):
        async def blocked(messages, info):
            await asyncio.Event().wait()

        original_timeout = asyncio.timeout
        agent = OpenAIInvoiceAgent(model=FunctionModel(blocked), settings=AgentSettings(model="offline-fake"))
        with patch("invoice_app.invoice_agent.asyncio.timeout", side_effect=lambda seconds: original_timeout(0)):
            with self.assertRaises(InvoiceAgentError) as caught:
                agent.extract("Fictional invoice")
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)
        self.assertEqual(caught.exception.usage["model_calls"], 0)
