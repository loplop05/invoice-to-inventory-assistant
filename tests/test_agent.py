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
    def make_agent(self, responses, *, tools=(), rounds=2):
        client = Mock()
        client.responses.parse.side_effect = responses
        agent = OpenAIInvoiceAgent(
            client=client, settings=AgentSettings(model="offline-fake", max_tool_rounds=rounds),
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

    def test_repeated_tools_stop_at_configured_bound(self):
        handler = Mock(return_value=[])
        agent, parse = self.make_agent(
            [response(calls=[tool_call()]), response(calls=[tool_call()])],
            tools=(self.lookup(handler),), rounds=1,
        )
        with self.assertRaisesRegex(InvoiceAgentError, "exceeded its tool-call limit"):
            agent.extract("Fictional invoice")
        self.assertEqual(parse.call_count, 2)
        handler.assert_called_once()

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
        self.assertEqual(run.tool_calls[0].error, "fake lookup failure")
        self.assertIsNotNone(run.tool_calls[0].started_at)
        output = parse.call_args.kwargs["input"][-1]
        self.assertEqual(output["type"], "function_call_output")
        self.assertIn("Approved tool failed", output["output"])
