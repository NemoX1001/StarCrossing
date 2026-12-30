"""Synthetic cases for the diagnostic channel and one-to-one item completion."""
import json
import unittest

from starcrossing.adapters import codex


def item(stage="completed", typ="command_execution", ident="c", **fields):
    return {"type": "item." + stage, "item": {"id": ident, "type": typ, **fields}}


def reply(ident="m"):
    return item(typ="agent_message", ident=ident, text="ok")


def result(*events, rc=0, err=""):
    lines = [*events, reply(), {"type": "turn.completed"}]
    return codex.parse("\n".join(map(json.dumps, lines)), err, rc)


class DiagnosticTests(unittest.TestCase):
    def test_successful_command_data_is_not_a_failure(self):
        for text in ("quota limit", "permission denied", "authentication failed",
                     "RESOURCE_EXHAUSTED", "not logged in", "402 Insufficient Balance"):
            with self.subTest(text=text):
                data = item(status="completed", command="echo " + text,
                            exit_code=0, aggregated_output=text)
                self.assertEqual(result(data)["execution_status"], "SUCCESS")

    def test_nonzero_exit_does_not_reinterpret_successful_command_output(self):
        data = item(exit_code=0, aggregated_output="quota limit")
        self.assertEqual(result(data, rc=1)["error_type"], "CLI_EXIT_NONZERO")

    def test_nonzero_tool_exit_is_still_a_failure(self):
        data = item(exit_code=1, aggregated_output="permission denied")
        self.assertEqual(result(data)["error_type"], "TOOL_FAILED")

    def test_structured_errors_and_stderr_keep_meaning(self):
        for rc in (0, 1):
            with self.subTest(rc=rc):
                e = {"type": "turn.failed", "error": {"message": "quota exhausted"}}
                self.assertEqual(result(e, rc=rc)["error_type"], "QUOTA_EXCEEDED")
                self.assertEqual(result(err="permission denied", rc=rc)["error_type"],
                                 "PERMISSION_DENIED")
                self.assertEqual(result({"type": "error", "message": "not logged in"},
                                        rc=rc)["error_type"], "AUTH_FAILED")

    def test_error_context_does_not_override_diagnosis(self):
        e = {"type": "error", "error": {"message": "permission denied",
                                         "context": "quota limit"}}
        self.assertEqual(result(e)["error_type"], "PERMISSION_DENIED")

    def test_invalid_stdout_not_a_quota_signal(self):
        self.assertEqual(codex.parse("broken: quota limit", "", 0)["error_type"], "INVALID_JSON")

    def test_structured_denial_wins_over_prose(self):
        self.assertEqual(result(item(status="denied", command="echo quota limit"))["error_type"],
                         "PERMISSION_DENIED")


class ItemTests(unittest.TestCase):
    def test_cross_kind_completion(self):
        self.assertEqual(result(item("started"), reply("c"))["error_type"], "ITEM_TYPE_CONFLICT")

    def test_update_must_keep_declared_kind(self):
        change = item("updated", typ="agent_message")
        self.assertEqual(result(item("started"), change, item())["error_type"], "ITEM_TYPE_CONFLICT")

    def test_completion_cannot_be_in_progress(self):
        for status in ("in_progress", "pending", "running", "queued"):
            with self.subTest(status=status):
                self.assertEqual(result(item("started"), item(status=status))["error_type"],
                                 "NONTERMINAL_ITEM")

    def test_repeated_completion_same_id(self):
        self.assertEqual(result(reply())["error_type"], "ITEM_ALREADY_COMPLETED")

    def test_reopen_closed_id(self):
        self.assertEqual(result(item(), item("updated"), item())["error_type"],
                         "ITEM_ALREADY_COMPLETED")

    def test_missing_kind_cannot_close_known_work(self):
        self.assertNotEqual(result(item("started"), item(typ=None))["execution_status"], "SUCCESS")

    def test_different_ids_same_content_preserved(self):
        self.assertEqual(result(reply("m2"))["response"], "ok\nok")

    def test_distinct_open_items_and_multiple_updates(self):
        sequence = [item("started"), item("started", ident="d"), item("updated"),
                    item("updated"), item(ident="d"), item()]
        self.assertEqual(result(*sequence)["execution_status"], "SUCCESS")


if __name__ == "__main__":
    unittest.main()
