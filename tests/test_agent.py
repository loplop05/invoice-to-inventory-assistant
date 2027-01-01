"""The real adapter runs against a fake Responses client; no API requests."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from invoice_app.invoice_agent import (
    AgentSettings, AgentTool, InvoiceAgentError, OpenAIInvoiceAgent,
)
from tests.helpers import OfflineTestCase, proposal


def response(*, calls=(), draft=None):
    return SimpleNamespace(id="fake-response", output=list(calls), output_parsed=draft, status="completed")


def tool_call(name="lookup", arguments="{}"):
    data = dict(type="function_call", call_id="call-1", name=name, arguments=arguments)
    return SimpleNamespace(**data, to_dict=lambda: dict(data))


class AgentTests(OfflineTestCase):
    def make_agent(self, responses, *, tools=(), rounds=2, model_calls=10, tool_calls=16):
        client = Mock()
        client.responses.parse.side_effect = responses
        agent = OpenAIInvoiceAgent(
            client=client, settings=AgentSettings(
                model="offline-fake", max_tool_rounds=rounds,
                max_model_calls=model_calls, max_tool_calls=tool_calls,
            ),
            tools=tools,
        )
        return agent, client.responses.parse

    def lookup(self, handler):
        return AgentTool(
            name="lookup", description="Fake read-only lookup",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handler,
        )

    def test_one_failed_request_recovers_and_preserves_raw_output(self):
        draft = proposal()
        draft.items[0].supplier_sku.value = "4006381333931"
        agent, parse = self.make_agent([RuntimeError("temporary"), response(draft=draft)])
        run = agent.extract("Fictional invoice text")
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(run.response_id, "fake-response")
        self.assertEqual(run.proposal.items[0].barcode.value, "4006381333931")
        self.assertIs(run.raw_proposal, draft)
        self.assertEqual(run.validation_issues, ())
        self.assertFalse(parse.call_args.kwargs["store"])

    def test_two_failed_requests_stop(self):
        agent, parse = self.make_agent([RuntimeError("first"), RuntimeError("second")])
        with self.assertRaisesRegex(InvoiceAgentError, "after one retry"):
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 2)

    def test_retry_budget_is_shared_across_tool_rounds(self):
        handler = Mock(return_value=[])
        agent, parse = self.make_agent([
            RuntimeError("first"), response(calls=[tool_call()]), RuntimeError("second"),
        ], tools=(self.lookup(handler),))
        with self.assertRaisesRegex(InvoiceAgentError, "after one retry"):
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 3)
        handler.assert_called_once_with({})

    def test_sdk_automatic_retries_are_disabled(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "offline-placeholder"}), patch(
            "invoice_app.invoice_agent.OpenAI", return_value=Mock(),
        ) as client:
            OpenAIInvoiceAgent(settings=AgentSettings(model="offline-fake"))
        client.assert_called_once_with(max_retries=0)

    def test_empty_input_and_missing_structured_output_fail(self):
        agent, parse = self.make_agent([response()])
        with self.assertRaisesRegex(InvoiceAgentError, "no readable text"):
            agent.extract("   ")
        parse.assert_not_called()
        with self.assertRaisesRegex(InvoiceAgentError, "complete structured invoice"):
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 1)

    def test_tool_rounds_stop_at_configured_bound(self):
        handler = Mock(return_value=[])
        agent, parse = self.make_agent(
            [response(calls=[tool_call()]), response(calls=[tool_call()])],
            tools=(self.lookup(handler),), rounds=1,
        )
        with self.assertRaisesRegex(InvoiceAgentError, "tool-round limit"):
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 2)
        handler.assert_called_once()

    def test_last_response_requests_proposal_without_another_tool_round(self):
        for rounds, model_calls in ((1, 10), (2, 2)):
            with self.subTest(rounds=rounds, model_calls=model_calls):
                handler = Mock(return_value={"text": "corroborating reading"})
                agent, parse = self.make_agent([
                    response(calls=[tool_call()]), response(draft=proposal()),
                ], tools=(self.lookup(handler),), rounds=rounds, model_calls=model_calls)
                run = agent.extract("Fictional invoice")
                self.assertEqual(run.validation_issues, ())
                self.assertNotIn("tool_choice", parse.call_args_list[0].kwargs)
                self.assertEqual(parse.call_args_list[1].kwargs["tool_choice"], "none")
                self.assertEqual(parse.call_count, 2)
                handler.assert_called_once()

    def test_single_request_budget_requests_structured_output_immediately(self):
        handler = Mock()
        agent, parse = self.make_agent([response(draft=proposal())],
            tools=(self.lookup(handler),), model_calls=1)
        self.assertEqual(agent.extract("Fictional invoice").usage["model_calls"], 1)
        self.assertEqual(parse.call_args.kwargs["tool_choice"], "none")
        handler.assert_not_called()

    def test_unknown_tool_and_malformed_arguments_never_reach_handler(self):
        for call in [tool_call(name="raw_sql"), tool_call(arguments="[]"), tool_call(arguments="{")]:
            with self.subTest(name=call.name, arguments=call.arguments):
                handler = Mock()
                agent, parse = self.make_agent([response(calls=[call])], tools=(self.lookup(handler),))
                with self.assertRaises(InvoiceAgentError):
                    agent.extract("Fictional invoice")
                handler.assert_not_called()
                self.assertEqual(parse.call_count, 1)

    def test_failed_tool_is_recorded_and_model_can_finish(self):
        agent, parse = self.make_agent([
            response(calls=[tool_call()]), response(draft=proposal()),
        ], tools=(self.lookup(Mock(side_effect=RuntimeError("fake lookup failure"))),))
        run = agent.extract("Fictional invoice")
        self.assertEqual(run.tool_calls[0].error, "Approved tool failed.")
        self.assertIsNotNone(run.tool_calls[0].started_at)
        output = parse.call_args.kwargs["input"][-1]
        self.assertEqual(output["type"], "function_call_output")
        self.assertIn("Approved tool failed", output["output"])

    def test_historical_supplier_loop_stops_after_one_real_handler_execution(self):
        handler = Mock(return_value=[{"supplier_id": 2}])
        tool = AgentTool(
            name="find_supplier", description="Legacy read-only fake, not registered by shared composition",
            parameters={"type": "object", "additionalProperties": False}, handler=handler,
        )
        agent, parse = self.make_agent([
            response(calls=[tool_call("find_supplier", '{"supplier_name":"Example Supplies"}')]),
            response(calls=[tool_call("find_supplier", '{ "supplier_name": "Example Supplies" }')]),
        ], tools=(tool,), rounds=8)
        with self.assertRaisesRegex(InvoiceAgentError, "repeated tool requests") as caught:
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 2)
        handler.assert_called_once_with({"supplier_name": "Example Supplies"})
        error = caught.exception
        self.assertEqual(error.usage["tool_executions"], 1)
        self.assertEqual(error.usage["tool_cache_hits"], 1)
        original, cached = error.tool_calls
        self.assertFalse(original.cached)
        self.assertTrue(cached.cached)
        self.assertEqual(original.result, cached.result)
        self.assertEqual(original.started_at, cached.started_at)
        self.assertEqual(original.completed_at, cached.completed_at)

    def test_parallel_repeated_calls_are_canonicalized_and_cached(self):
        handler = Mock(return_value={"answer": "real fake outcome"})
        agent, parse = self.make_agent([
            response(calls=[tool_call(arguments='{"b":2,"a":1}'), tool_call(arguments='{"a":1,"b":2}')]),
            response(draft=proposal()),
        ], tools=(self.lookup(handler),))
        run = agent.extract("Fictional invoice")
        handler.assert_called_once_with({"b": 2, "a": 1})
        self.assertEqual(run.usage["tool_requests"], 2)
        self.assertEqual(run.usage["tool_cache_hits"], 1)
        self.assertEqual(parse.call_count, 2)

    def test_failed_outcomes_are_cached_and_retained_on_terminal_error(self):
        handler = Mock(side_effect=RuntimeError("genuine fake failure"))
        agent, parse = self.make_agent([
            response(calls=[tool_call()]), response(calls=[tool_call()]),
        ], tools=(self.lookup(handler),))
        with self.assertRaisesRegex(InvoiceAgentError, "no progress") as caught:
            agent.extract("Fictional invoice")
        handler.assert_called_once()
        self.assertEqual(parse.call_count, 2)
        self.assertEqual([call.error for call in caught.exception.tool_calls], ["Approved tool failed."] * 2)

    def test_model_call_cap_includes_the_failed_request_and_retry(self):
        agent, parse = self.make_agent([
            RuntimeError("temporary"), response(calls=[tool_call()]), response(draft=proposal()),
        ], tools=(self.lookup(Mock(return_value=[])),), model_calls=2)
        with self.assertRaisesRegex(InvoiceAgentError, "total model-call limit") as caught:
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(caught.exception.usage["model_retries"], 1)
        self.assertEqual(len(caught.exception.tool_calls), 1)

    def test_parallel_tool_call_cap_rejects_batch_before_execution(self):
        handler = Mock()
        agent, parse = self.make_agent([
            response(calls=[tool_call(), tool_call(), tool_call()]),
        ], tools=(self.lookup(handler),), tool_calls=2)
        with self.assertRaisesRegex(InvoiceAgentError, "total tool-call limit"):
            agent.extract("Fictional invoice")
        handler.assert_not_called()
        self.assertEqual(parse.call_count, 1)

    def test_tool_call_cap_also_applies_across_rounds(self):
        handler = Mock(return_value=[])
        agent, parse = self.make_agent([
            response(calls=[tool_call(arguments='{"page":1}')]),
            response(calls=[tool_call(arguments='{"page":2}')]),
        ], tools=(self.lookup(handler),), tool_calls=1)
        with self.assertRaisesRegex(InvoiceAgentError, "total tool-call limit"):
            agent.extract("Fictional invoice")
        handler.assert_called_once_with({"page": 1})

    def test_same_invoice_retry_retains_cache_and_genuine_execution_times(self):
        handler = Mock(return_value={"text": "alternate reading"})
        agent, parse = self.make_agent([
            response(calls=[tool_call()]), response(draft=proposal()),
            response(calls=[tool_call()]), response(draft=proposal()),
        ], tools=(self.lookup(handler),))
        first = agent.extract("Fictional invoice")
        second = agent.extract("Fictional invoice")
        handler.assert_called_once()
        self.assertEqual(second.usage["tool_executions"], 0)
        self.assertEqual(second.usage["tool_cache_hits"], 1)
        self.assertEqual(first.tool_calls[0].started_at, second.tool_calls[0].started_at)

    def test_different_text_does_not_reuse_another_extraction_cache(self):
        handler = Mock(return_value=[])
        agent, parse = self.make_agent([
            response(calls=[tool_call()]), response(draft=proposal()),
            response(calls=[tool_call()]), response(draft=proposal()),
        ], tools=(self.lookup(handler),))
        agent.extract("First fictional invoice")
        agent.extract("Different fictional invoice")
        self.assertEqual(handler.call_count, 2)

    def test_limits_are_loaded_from_environment_and_validate(self):
        values = {"OPENAI_MODEL": "offline-fake", "OPENAI_MAX_MODEL_CALLS": "3", "OPENAI_MAX_TOOL_CALLS": "4"}
        with patch.dict("os.environ", values, clear=True):
            settings = AgentSettings.from_environment()
        self.assertEqual((settings.max_model_calls, settings.max_tool_calls), (3, 4))
        with self.assertRaisesRegex(InvoiceAgentError, "positive integer"):
            AgentSettings(model="offline-fake", max_tool_calls=0)
