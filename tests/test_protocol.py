"""Synthetic single-turn transcripts and offline process-level contracts."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from starcrossing import dispatch as d, isolation
from starcrossing.adapters import antigravity, codex
from support import sample, sandbox_fixture

END = {"type": "turn.completed"}
START = {"type": "turn.started"}


def message(text="ok", **fields):
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}, **fields}


def encode(*events):
    return "\n".join(map(json.dumps, events))


def parse(*events):
    return codex.parse(encode(*events), "", 0)


class ProtocolTests(unittest.TestCase):
    def test_optional_start_and_unique_end(self):
        for events in ([message(), END], [START, message(), END]):
            self.assertEqual(parse(*events)["execution_status"], "SUCCESS")
        for events in ([message()], [START, END], [message(" \t"), END],
                       [START, START, message(), END], [message(), END, END]):
            with self.subTest(events=events):
                self.assertEqual(parse(*events)["execution_status"], "PARTIAL")

    def test_end_is_terminal_even_for_unknown_work(self):
        for kind in ("turn.started", "item.started", "item.updated", "item.completed",
                     "thread.started", "other", "turn.completed"):
            with self.subTest(kind=kind):
                res = parse(message(), END, {"type": kind})
                self.assertEqual(res["execution_status"], "PARTIAL")
                self.assertTrue(res["error_type"])
        self.assertEqual(parse(message(), END, {"type": "metadata", "item": {}})["execution_status"], "PARTIAL")

    def test_item_lifecycle(self):
        item = {"id": "t", "type": "command_execution"}
        begin = {"type": "item.started", "item": item}
        update = {"type": "item.updated", "item": item}
        done = {"type": "item.completed", "item": dict(item, exit_code=0)}
        self.assertEqual(parse(begin, update, done, message(), END)["execution_status"], "SUCCESS")
        self.assertEqual(parse(begin, message(), END)["execution_status"], "PARTIAL")

    def test_explicit_failure_or_denial_survives_completion(self):
        for event in ({"type": "turn.failed"}, {"type": "error"},
                      {"type": "item.failed"}, {"type": "item.completed", "item": {"status": "failed"}}):
            self.assertNotEqual(parse(event, message(), END)["execution_status"], "SUCCESS")
        deny = {"type": "item.completed", "item": {"status": "denied"}}
        self.assertEqual(parse(deny, message(), END)["error_type"], "PERMISSION_DENIED")

    def test_message_transcript_retains_blank_last_message(self):
        text = "Explain permission denied and quota exhausted"
        res = parse(message(text), message("answer"), message(" "), END)
        self.assertEqual(res["execution_status"], "SUCCESS")
        self.assertEqual(res["response"], text + "\nanswer\n ")
        self.assertEqual(parse(message(), message("more"))["execution_status"], "PARTIAL")
        broken = {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 3}}
        self.assertEqual(parse(message(), broken, message(), END)["error_type"], "TOOL_FAILED")

    def test_empty_reports_and_non_evidence(self):
        for label in (None, "", "  \t"):
            self.assertIsNone(parse(message(), dict(END, model=label))["actual_model"])
            data = dict(status="SUCCESS", response="reported in prose", model=label)
            self.assertIsNone(antigravity.parse(json.dumps(data), "", 0)["actual_model"])
        res = parse({"type": "thread.started", "model": "override"}, dict(START, model="echo"),
                    message("executed by other"), END)
        self.assertEqual(res["execution_status"], "SUCCESS")
        self.assertIsNone(res["actual_model"])
        init = {"event": "init", "init": {"model": "override"}}
        final = {"event": "result", "result": {"status": "SUCCESS", "response": "model other"}}
        self.assertIsNone(antigravity.parse(encode(init, final), "", 0)["actual_model"])

    def test_repeated_and_conflicting_reports(self):
        first = message(model="one")
        meta = {"type": "metadata", "model": "one"}
        same = parse(first, dict(END, model="one"), meta)
        self.assertEqual((same["execution_status"], same["actual_model"]), ("SUCCESS", "one"))
        for events in ([first, dict(END, model="two")], [message(), dict(END, model="two"), meta]):
            res = parse(*events)
            self.assertEqual((res["execution_status"], res["error_type"]), ("FAILED", "MODEL_CONFLICT"))
            self.assertIsNone(res["actual_model"])

    def test_antigravity_mismatch_and_init_echo(self):
        sandbox_fixture(self)
        config = sample()
        with tempfile.TemporaryDirectory() as tmp:
            for label, expected in [("synthetic-reviewer", None), ("other", "MODEL_MISMATCH"), ("  ", None)]:
                init = {"event": "init", "init": {"model": "override"}}
                final = {"event": "result", "result": {"status": "SUCCESS", "response": "ok", "model": label}}
                out = Path(tmp) / ("out-" + label.strip())
                args = d.parser().parse_args(["--state-dir", str(Path(tmp) / "state"), "run", "--route", "audit",
                                              "--prompt", "public", "--allow-live", "--allow-prompt-argv",
                                              "--output", str(out)])
                with patch.object(d, "run_process", return_value=(encode(init, final), "", 0, None)):
                    result = d.execute(args, config)
                self.assertEqual(result["error_type"], expected)
                self.assertEqual(out.exists(), expected is None)
                self.assertEqual(result["actual_model"], label.strip() or None)

    def test_duplicate_antigravity_results_cannot_hide_conflict(self):
        result = {"status": "SUCCESS", "response": "ok"}
        a = {"event": "result", "result": dict(result, model="one")}
        b = {"event": "result", "result": dict(result, model="two")}
        self.assertEqual(antigravity.parse(encode(a, b), "", 0)["error_type"], "MODEL_CONFLICT")
        self.assertEqual(antigravity.parse(encode(a, a), "", 0)["execution_status"], "PARTIAL")

    def test_rules_native_and_wrapped(self):
        sandbox_fixture(self)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".git").mkdir()
            model = sample()["models"]["builder"]
            for write in (False, True):
                native = codex.command(model, repo, write)
                wrapped = isolation.codex_sandbox_command(native, repo, model["profile"], write)
                for cmd in (native, wrapped):
                    self.assertNotIn("--ignore-rules", cmd)
                    self.assertEqual(cmd[cmd.index("-a") + 1], "never")
                    self.assertIn('approval_policy="never"', cmd)
                    self.assertEqual(cmd[cmd.index("--sandbox") + 1],
                                     "workspace-write" if write else "read-only")
                self.assertNotIn("rules", " ".join(wrapped))
                self.assertNotIn("auth.json", " ".join(wrapped))

    def test_confirmation_domain_changes_for_codex_only(self):
        for name in ("reader", "builder", "reviewer"):
            model = sample()["models"][name]
            new = d.fingerprint(model)
            spec = {k: v for k, v in model.items() if k != "verification"}
            raw = "starcrossing/v1:" + json.dumps(spec, sort_keys=True, separators=(",", ":"))
            model["verification"] = "sha256:" + hashlib.sha256(raw.encode()).hexdigest()
            expected = "STALE" if model["adapter"] == "codex" else "CONFIRMED"
            self.assertEqual(d.verification_status(model), expected)
            args = d.parser().parse_args(["run", "--dry-run", "--prompt", "hi", "--allow-paid"])
            if expected == "STALE":
                with self.assertRaisesRegex(d.DispatchError, "UNVERIFIED_MODEL"):
                    d.gate(args, model)
            model["verification"] = new
            d.gate(args, model)
            self.assertEqual(d.verification_status(model), "CONFIRMED")
        self.assertEqual(d.verification_status(sample()["models"]["demo"]), "PREVIEW_ONLY")

    def test_fake_cli_output_and_single_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            fake = home / "synthetic"
            marker = home / "count"
            cfg = home / "sample.toml"
            text = (d.ROOT / "default.toml").read_text().replace("replace-reader", "two")
            text = text.replace('executable = "codex"', "executable = " + json.dumps(str(fake)), 1)
            fp = d.fingerprint(tomllib.loads(text)["models"]["reader"])
            before, after = text.split("[models.reader]", 1)
            cfg.write_text(before + "[models.reader]" + after.replace("UNVERIFIED", fp, 1))
            cases = [
                ([message(), END, START], "TRAILING_EVENT", None),
                ([message(model="one"), dict(END, model="two")], "MODEL_CONFLICT", None),
                ([message(model="one"), END], "MODEL_MISMATCH", None),
                ([message(), {"type": "turn.failed"}, END], "CLI_REPORTED_FAILURE", None),
                ([message("working"), message("ok"), dict(END, model="two")], None, "working\nok"),
            ]
            for i, (events, error, output) in enumerate(cases, 1):
                with self.subTest(error=error):
                    dest = home / f"output-{i}"
                    fake.write_text(f"#!{sys.executable} -I\nimport sys\nsys.stdin.read()\n"
                                    f"with open({str(marker)!r}, 'a') as f: f.write('x')\n"
                                    f"print({encode(*events)!r})\n")
                    fake.chmod(0o700)
                    proc = subprocess.run(
                        [sys.executable, "-B", "-m", "starcrossing", "--config", str(cfg),
                         "run", "--route", "research", "--prompt", "synthetic", "--cwd", tmp,
                         "--allow-live", "--json", "--output", str(dest)],
                        env={"HOME": tmp, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                        capture_output=True, text=True, timeout=10)
                    result = json.loads(proc.stdout)
                    self.assertEqual(proc.returncode, 2 if error else 0)
                    self.assertEqual(result["requested_model"], "two")
                    self.assertEqual(result["error_type"], error)
                    self.assertIsNone(result["task_success"])
                    self.assertTrue(result["invoked"])
                    self.assertEqual(marker.read_text(), "x" * i)
                    self.assertEqual(dest.read_text() if dest.exists() else None, output)


class UsageTests(unittest.TestCase):
    def row(self, usage, invoked=True):
        return dict(invoked=invoked, requested_model="example", duration_seconds=1,
                    execution_status="SUCCESS", usage=usage)

    def test_total_is_not_a_breakdown(self):
        result = d.summary([self.row({"total_tokens": 50})])
        self.assertEqual(result["tokens"], dict(total_tokens=50, input_tokens=None,
                                                output_tokens=None, cached_input_tokens=None))
        self.assertEqual(result["token_coverage"]["total_tokens"], 1)

    def test_zero_and_partial_counts_exclude_noninvoked(self):
        rows = [self.row({"input_tokens": 0, "reasoning_output_tokens": 40}),
                self.row({"output_tokens": 5, "cache_read_tokens": 2}),
                self.row({"total_tokens": 99}, False)]
        result = d.summary(rows)
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["tokens"], dict(input_tokens=0, output_tokens=5,
                                                cached_input_tokens=None, total_tokens=None))
        self.assertEqual(result["token_coverage"], dict(input_tokens=1, output_tokens=1,
                                                        cached_input_tokens=0, total_tokens=0))

    def test_no_usage_or_empty_history(self):
        for rows in ([], [self.row(None)], [self.row({"input_tokens": 1}, False)]):
            res = d.summary(rows)
            self.assertIsNone(res["tokens"])
            self.assertEqual(sum(res["token_coverage"].values()), 0)

    def test_old_records_read_without_rewrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            rec = dict.fromkeys(d.RECORD_FIELDS)
            rec.update(self.row({"total_tokens": 50, "cached_input_tokens": 0}))
            rec.update(run_id="a"*32, workspace_hash="b"*64, task_id_hash="c"*64,
                       quota_remaining=None, cost=None)
            path = state / (rec["run_id"] + ".json")
            path.write_text(json.dumps(rec))
            path.chmod(0o600)
            before = path.read_bytes()
            result = d.summary(d.history(state))
            self.assertEqual(result["tokens"]["total_tokens"], 50)
            self.assertEqual(result["tokens"]["cached_input_tokens"], 0)
            self.assertEqual(before, path.read_bytes())

    def test_partial_subtotal_and_real_zero(self):
        keys = ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")
        zeros = dict.fromkeys(keys, 0)
        res = d.summary([self.row(zeros), self.row(None)])
        self.assertEqual(res["tokens"], zeros)
        self.assertEqual(res["token_coverage"], dict.fromkeys(keys, 1))
        mixed = d.summary([self.row({"total_tokens": 5}), self.row({"total_tokens": 7}), self.row({})])
        self.assertEqual(mixed["tokens"]["total_tokens"], 12)
        self.assertEqual(mixed["token_coverage"]["total_tokens"], 2)
