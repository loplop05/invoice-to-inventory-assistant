"""Offline approval, quarantine, and actual workbench-handler contracts."""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from invoice_app import invoice_workflow as workflow
from invoice_app import invoice_quarantine as quarantine
from invoice_app.invoice_models import InvoiceApproval
from invoice_app.invoice_posting import InvoicePostingError, PostingResult
from tests.helpers import OfflineTestCase, proposal


class ApprovalWorkflowTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        self.run = SimpleNamespace(proposal=proposal(), validation_issues=())
        self.source = Path("offline/inbox.pdf")
        self.processed = Path("offline/processed.pdf")
        self.safe = self.enterContext(patch.object(workflow, "_safe_inbox_file", return_value=self.source))
        self.move = self.enterContext(patch.object(workflow, "_move_to_processed", return_value=self.processed))
        self.restore = self.enterContext(patch.object(workflow, "_restore_to_inbox"))
        self.post = self.enterContext(patch.object(workflow, "post_invoice", return_value=PostingResult(
            invoice_id=10, status="Processed", duplicate_of_invoice_id=None,
            line_count=1, created_internal_skus=(),
        )))
        self.quarantine = self.enterContext(patch.object(workflow, "_quarantine", return_value=workflow.WorkflowResult(
            status="Quarantined", invoice_id=11, stored_file_path="offline/quarantine.pdf",
            message="Quarantined", issues=("blocked",),
        )))
        self.history = self.enterContext(patch.object(workflow, "record_terminal_run", side_effect=lambda result, *args: result))

    def process(self, approval=None):
        return workflow.process_extracted_invoice(
            self.source, original_file_name="fictional.pdf", agent_run=self.run, approval=approval,
        )

    def test_unapproved_draft_is_not_moved_posted_or_quarantined(self):
        for approval in (None, InvoiceApproval()):
            with self.subTest(approval=approval), self.assertRaisesRegex(workflow.InvoiceWorkflowError, "approval"):
                self.process(approval)
        for call in (self.safe, self.move, self.post, self.quarantine, self.history):
            call.assert_not_called()

    def test_workflow_passes_the_same_explicit_decisions_to_final_boundary(self):
        approval = InvoiceApproval(approved=True, selected_products={1: 8})
        self.assertEqual(self.process(approval).status, "Processed")
        self.assertIs(self.post.call_args.kwargs["approval"], approval)
        self.quarantine.assert_not_called()

    def test_final_boundary_failure_restores_then_quarantines_the_whole_invoice(self):
        self.post.side_effect = InvoicePostingError("source or catalog changed")
        result = self.process(InvoiceApproval(approved=True))
        self.assertEqual(result.status, "Quarantined")
        self.restore.assert_called_once_with(self.processed, self.source)
        self.quarantine.assert_called_once()
        self.assertEqual(self.quarantine.call_args.kwargs["issues"], ("source or catalog changed",))

    def test_validation_warning_and_explicit_quarantine_never_call_posting(self):
        self.run.validation_issues = ("source is uncertain",)
        self.assertEqual(self.process(InvoiceApproval(approved=True)).status, "Quarantined")
        result = workflow.quarantine_extracted_invoice(
            self.source, original_file_name="fictional.pdf", agent_run=self.run, issue="Reviewer chose quarantine",
        )
        self.assertEqual(result.status, "Quarantined")
        self.move.assert_not_called()
        self.post.assert_not_called()


class WorkbenchApprovalTests(OfflineTestCase):
    def handlers(self, result):
        """Execute actual mapping/approval handlers with injected UI/backend fakes."""
        path = Path(__file__).resolve().parent.parent / "app.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = ast.Module(body=[node for node in tree.body
                                    if isinstance(node, ast.FunctionDef)
                                    and node.name in {"_resolve_line", "_approve_invoice"}], type_ignores=[])
        namespace = dict(
            InvoiceApproval=InvoiceApproval, InvoicePostingError=InvoicePostingError,
            InvoiceWorkflowError=workflow.InvoiceWorkflowError,
            st=MagicMock(), _utc_now=Mock(return_value="offline-time"), _add_event=Mock(),
            _draft_posting_ready=Mock(return_value=True), process_extracted_invoice=Mock(return_value=result),
        )
        exec(compile(functions, str(path), "exec"), namespace)
        return namespace

    def test_reviewer_mapping_and_approval_use_one_backend_contract_once(self):
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                result = workflow.WorkflowResult(
                    status="Duplicate" if duplicate else "Processed", invoice_id=None,
                    stored_file_path=None, message="offline", issues=(), line_count=0 if duplicate else 2,
                )
                functions = self.handlers(result)
                invoice = proposal()
                invoice.items.append(invoice.items[0].model_copy(deep=True, update={"line_number": 2}))
                draft = dict(
                    stored_path="fictional.pdf", original_name="fictional.pdf", selected_products={},
                    selected_product_details={}, new_product_lines=[1, 2], lookup_errors=[],
                    duplicate_result={"is_duplicate": duplicate},
                    agent_run=SimpleNamespace(proposal=invoice, validation_issues=()),
                )
                functions["_resolve_line"](draft, 1, {"Product ID": 8, "Internal SKU": "EXISTING-8", "Product": "Blue Pen"})
                functions["_approve_invoice"](draft, record_duplicate=duplicate)
                functions["_approve_invoice"](draft, record_duplicate=duplicate)
                backend = functions["process_extracted_invoice"]
                backend.assert_called_once()
                self.assertEqual(backend.call_args.kwargs["approval"], InvoiceApproval(
                    approved=True, selected_products={1: 8}, create_new_line_numbers=(2,),
                ))
                self.assertIs(draft["workflow_result"], result)
                self.assertFalse(draft["posting_in_progress"])


class QuarantineWriteTests(OfflineTestCase):
    def test_quarantine_success_and_commit_failure_never_write_inventory(self):
        for fail_commit in (False, True):
            with self.subTest(fail_commit=fail_commit):
                source, target, folder = MagicMock(spec=Path), MagicMock(spec=Path), MagicMock(spec=Path)
                source.stem, source.suffix = "fictional", ".pdf"
                source.exists.return_value = False
                target.exists.return_value = True
                folder.__truediv__.return_value = target
                connection = MagicMock()
                cursor = connection.cursor.return_value
                cursor.fetchone.side_effect = [None, (11,)]
                if fail_commit:
                    connection.commit.side_effect = RuntimeError("forced failure")
                with patch.object(quarantine, "_safe_inbox_file", return_value=source), \
                        patch.object(quarantine, "QUARANTINE_DIR", folder), \
                        patch.object(quarantine, "connect", return_value=connection):
                    if fail_commit:
                        with self.assertRaises(quarantine.InvoiceQuarantineError):
                            quarantine.quarantine_invoice(source, original_file_name="fictional.pdf",
                                                          issues=("unsupported source",), proposal=proposal())
                        connection.rollback.assert_called_once()
                        target.replace.assert_called_once_with(source)
                    else:
                        result = quarantine.quarantine_invoice(source, original_file_name="fictional.pdf",
                                                               issues=("unsupported source",), proposal=proposal())
                        self.assertEqual(result.invoice_id, 11)
                        connection.rollback.assert_not_called()
                for call in cursor.execute.call_args_list:
                    for table in ("dbo.Products", "dbo.InvoiceLines", "dbo.SupplierProductCodes"):
                        self.assertNotIn(table, call.args[0])
                source.replace.assert_called_once_with(target)
                connection.close.assert_called_once()
