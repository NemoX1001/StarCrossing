"""Check the public entry points with a private temporary HOME and no service access."""
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from starcrossing import dispatch as d
from starcrossing.adapters import antigravity, codex
from starcrossing.config import verification_status
from support import sample, confirm


class PublicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": tmp.name, "PATH": "/usr/bin:/bin"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.path = d.user_config()
        self.template = (d.ROOT / "default.toml").read_text()
        self.state = self.root / "state"

    def cli(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            actual = d.main(["--state-dir", str(self.state), *args])
        self.assertEqual(actual, code, out.getvalue())
        return json.loads(out.getvalue())

    def run_case(self, *extra, profile=None, code=2):
        opts = ["--route-profile", profile] if profile is not None else []
        return self.cli(*opts, "run", "--prompt", "public", "--json", *extra, code=code)

    def test_init_exclusive_and_private(self):
        self.cli("init")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.path.write_text("custom")
        self.assertEqual(self.cli("init", code=2)["error_type"], "CONFIG_EXISTS")
        self.assertEqual(self.path.read_text(), "custom")
        self.assertEqual(self.cli("routes", code=2)["error_type"], "INVALID_CONFIG")

    def test_custom_path_and_missing_config(self):
        dest = str(self.root / "example.toml")
        self.assertEqual(self.cli("--config", dest, "models", code=2)["error_type"], "CONFIG_UNREADABLE")
        self.cli("--config", dest, "init")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.cli("--config", dest, "routes")["plan"]["model"], "demo")

    def test_preview_without_side_effects(self):
        with patch.object(d, "run_process") as child, patch.object(d, "_balance_open") as http:
            result = self.run_case("--dry-run", code=0)
            self.assertFalse(result["invoked"])
            self.assertIsNone(result["task_success"])
            self.assertIsNone(result["actual_model"])
            self.assertEqual(result["selection"]["verification"], "PREVIEW_ONLY")
            self.assertEqual(result["plan"]["source"], "base")
            self.cli("doctor")
            self.cli("route-profiles")
            self.cli("quota-policy")
            self.assertFalse(self.path.exists())
            self.assertFalse(self.state.exists())
            child.assert_not_called()
            http.assert_not_called()

    def test_preview_cannot_invoke_or_write(self):
        for args in [("--allow-live",), ("--dry-run", "--allow-write")]:
            self.assertEqual(self.run_case(*args)["error_type"], "PREVIEW_ONLY")

    def test_no_preverified_model(self):
        for target in self.cli("models").values():
            self.assertIn(target["verification"], ("PREVIEW_ONLY", "UNVERIFIED"))
            self.assertFalse(target["write"])

    def test_route_and_override_precedence(self):
        routes = self.cli("--route-profile", "preview", "routes")
        self.assertEqual(routes["research"]["source"], "route_profile")
        result = self.run_case("--route", "research", "--dry-run", profile="preview", code=0)
        self.assertEqual(result["selection"]["source"], "route_profile")
        blocked = self.run_case("--model", "replace-builder", "--dry-run", profile="preview")
        self.assertEqual(blocked["selection"]["source"], "explicit_model")
        self.assertEqual(blocked["error_type"], "PAID_NOT_AUTHORIZED")

    def test_unknown_profile_cannot_be_bypassed_or_logged(self):
        result = self.run_case("--model", "demo", profile="private-marker")
        self.assertEqual(result["error_type"], "UNKNOWN_PROFILE")
        self.assertNotIn("private-marker", json.dumps(self.cli("history")))

    def test_unverified_and_paid_blocks(self):
        with patch.object(d, "run_process") as child:
            for args, reason in [
                (["--route", "develop"], "PAID_NOT_AUTHORIZED"),
                (["--route", "develop", "--allow-paid", "--allow-live"], "UNVERIFIED_MODEL"),
                (["--route", "research"], "UNVERIFIED_MODEL"),
                (["--model", "reviewer"], "UNVERIFIED_MODEL"),
                (["--route", "unknown", "--model", "demo"], "UNKNOWN_ROUTE")
            ]:
                for mode in ([], ["--dry-run"]):
                    r = self.run_case(*args, *mode)
                    self.assertEqual(r["error_type"], reason)
                    self.assertFalse(r["invoked"])
            child.assert_not_called()

    def test_config_validation(self):
        cases = [
            ("version = 1", "version = true"), ("version = 1", "version = 2"),
            ("auto_fallback = false", "auto_fallback = true"),
            ('plan = "demo"', 'plan = "unknown"'),
            ('id = "replace-reader"', 'id = "demo"'),
            ('id = "replace-reader"', 'id = "replace-builder"'),
            ('adapter = "codex"', 'adapter = "external"'),
            ('profile = "example"', 'profile = "../invalid"'),
            ('executable = "codex"', 'executable = "-flag"'),
            ('paid = true', 'paid = false'), ('paid = true', 'paid = 1'),
            ('api_key_env = "DEEPSEEK_API_KEY"', 'api_key_env = "PATH"'),
            ('verification = "UNVERIFIED"', 'verification = "LIVE_CLI_PASS"'),
            ('[route_profiles.preview.routes]', '[route_profiles.preview]\npaid = false\n[route_profiles.preview.routes]'),
            ('research = "demo"', 'unknown = "reader"'),
            ('write = false', 'write = true'),
            ('buckets = []', 'buckets = []\nreserve_5h = 1.1'),
            ('buckets = []', 'buckets = []\nmin_reserve_cny = nan'),
            ('buckets = []', 'buckets = []\ndaily_observation_limit_cny = -1'),
            ('models = ["builder"]', 'models = ["absent"]'),
            ('provider = "local"', 'provider = "local"\napi_key = "synthetic"')
        ]
        self.cli("init")
        for before, after in cases:
            with self.subTest(change=after):
                self.assertIn(before, self.template)
                self.path.write_text(self.template.replace(before, after, 1))
                self.assertEqual(self.cli("models", code=2)["error_type"], "INVALID_CONFIG")

    def test_invalid_config_does_not_echo_value(self):
        self.cli("init")
        self.path.write_text("bad = secret-marker")
        self.assertNotIn("secret-marker", str(self.cli("routes", code=2)))

    def test_invalid_options_cannot_abbreviate_authorization(self):
        for opt in ["--allow-l", "--allow-pai", "--allow-w"]:
            err = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
                d.main(["run", "--prompt", "private-input", opt])
            self.assertNotIn("private-input", err.getvalue())

    def test_invalid_timeout_or_scope(self):
        for opt, val, error in [("--timeout", "0", "INVALID_TIMEOUT"),
                                ("--timeout", "3601", "INVALID_TIMEOUT"),
                                ("--write-scope", ".", "WRITE_NOT_AUTHORIZED")]:
            self.assertEqual(self.run_case(opt, val)["error_type"], error)

    def test_fingerprint_is_manual_and_invalidated(self):
        self.cli("init")
        target = self.cli("fingerprint", "--model", "reader")
        self.assertFalse(target["verified_by_dispatch"])
        self.assertEqual(self.cli("models")["reader"]["verification"], "UNVERIFIED")
        self.assertEqual(self.cli("fingerprint", "--model", "demo", code=2)["error_type"],
                         "REAL_MODEL_ALIAS_REQUIRED")
        model = sample()["models"]["reader"]
        self.assertEqual(verification_status(model), "CONFIRMED")
        for key, value in [("id", "other"), ("paid", True), ("profile", "other"),
                           ("executable", "new"), ("write", True), ("provider", "new")]:
            self.assertEqual(verification_status(dict(model, **{key: value})), "STALE")

    def test_live_and_argument_consent(self):
        with patch.object(d, "load_config", return_value=sample()), patch.object(d, "run_process") as child:
            self.assertEqual(self.run_case()["error_type"], "LIVE_NOT_AUTHORIZED")
            self.assertEqual(self.run_case("--allow-live", "--route", "audit")["error_type"],
                             "PROMPT_ARGV_NOT_AUTHORIZED")
            self.assertEqual(self.run_case("--allow-live", "--route", "batch", "--allow-paid")["error_type"],
                             "NO_API_KEY")
            child.assert_not_called()

    def test_disallow_placeholder_execution(self):
        cfg = d.load_config(d.default_config())
        confirm(cfg["models"]["reader"])
        with patch.object(d, "load_config", return_value=cfg), patch.object(d, "run_process") as run:
            self.assertEqual(self.run_case("--allow-live", "--route", "research")["error_type"],
                             "PLACEHOLDER_MODEL")
            run.assert_not_called()

    def test_no_unrequested_usage(self):
        with patch.object(d, "_balance_open") as http, patch.object(d, "run_process") as child:
            for provider in ("deepseek", "antigravity"):
                r = self.cli("usage", "--provider", provider, code=2)
                self.assertEqual(r["error_type"], "NETWORK_NOT_AUTHORIZED")
            self.assertEqual(self.cli("usage", "--provider", "openai", code=2)["status"], "UNSUPPORTED")
            res = self.cli("usage", "--provider", "deepseek", "--allow-network", code=2)
            self.assertEqual(res["error_type"], "NO_API_KEY")
            http.assert_not_called()
            child.assert_not_called()

    def test_advisory_only(self):
        cfg = sample()
        cfg["quota_policy"]["groups"]["review"].update(reserve_5h=0.4)
        for fraction, expected in [(0.2, True), (0.8, None)]:
            data = [{"id": "example-5h", "remaining_fraction": fraction}]
            res = d.quota_advisory(cfg, "antigravity", data)
            self.assertIs(res["groups"]["review"]["below_reserve"], expected)
            self.assertFalse(res["auto_fallback"])
        cfg["quota_policy"]["groups"]["execution"]["min_reserve_cny"] = 10
        info = d.deepseek_balance_advisory(cfg, {"currency": "CNY", "total_balance": 5})
        self.assertTrue(info["below_min_reserve"])

    def test_quota_error_no_fallback(self):
        with patch.object(d, "load_config", return_value=sample()), patch.object(
                d, "run_process", return_value=("", "quota exhausted", 1, None)) as child:
            res = self.run_case("--allow-live")
            self.assertEqual(res["error_type"], "QUOTA_EXCEEDED")
            self.assertEqual(child.call_count, 1)

    def test_private_history_rejects_extra_fields(self):
        self.run_case()
        rec = next(self.state.glob("*.json"))
        obj = json.loads(rec.read_text())
        obj["response"] = "sensitive"
        rec.write_text(json.dumps(obj))
        self.assertEqual(self.cli("history"), [])
        rec.write_text("invalid")
        self.assertEqual(self.cli("history", "--summary")["records"], 0)

    def test_unsafe_state_does_not_chmod_or_spawn(self):
        self.state.mkdir()
        self.state.chmod(0o755)
        with patch.object(d, "load_config", return_value=sample()), patch.object(d, "run_process") as child:
            self.assertEqual(self.run_case("--allow-live")["error_type"], "UNSAFE_STATE_DIR")
            child.assert_not_called()
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o755)

    def test_missing_executable(self):
        with patch.object(d, "load_config", return_value=sample()):
            self.assertEqual(self.run_case("--allow-live")["error_type"], "FILE_OR_CLI_NOT_FOUND")

    def test_output_and_permissions(self):
        out = self.root / "response"
        with patch.object(d, "load_config", return_value=sample()), patch.object(
                d, "run_process", return_value=('{"type":"item.completed","item":{"type":"agent_message",'
                '"text":"hello"}}\n{"type":"turn.completed"}', "", 0, None)) as child:
            self.run_case("--allow-live", "--output", str(out), code=0)
            self.assertEqual(out.read_text(), "hello")
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.run_case("--allow-live", "--output", str(self.state/"copy"))["error_type"],
                             "UNSAFE_OUTPUT")
            self.assertEqual(child.call_count, 1)

    def test_synthetic_permission_and_timeout_events(self):
        for error, reason in [("permission denied", "PERMISSION_DENIED"), ("", "CLI_PRINT_TIMEOUT")]:
            step = {"event": "step_update", "step_update": {"tool_info": {"error": error}}}
            end = {"event": "result", "result": {"status": "SUCCESS", "response": "partial"}}
            if not error:
                end["result"]["finished_reason"] = "print_timeout"
            result = antigravity.parse(json.dumps(step) + "\n" + json.dumps(end), "", 0)
            self.assertEqual(result["error_type"], reason)

    def test_fake_cli_sigterm_cleanup(self):
        marker = self.root / "started"
        exe = self.root / "fake"
        exe.write_text(f"#!{sys.executable}\nimport os,time,pathlib\n"
                       f"pathlib.Path({str(marker)!r}).write_text(str(os.getpid()))\ntime.sleep(30)\n")
        exe.chmod(0o700)
        self.cli("init")
        text = self.template.replace("replace-reader", "fixture-reader").replace(
            'executable = "codex"', f'executable = "{exe}"', 1)
        self.path.write_text(text)
        fp = self.cli("fingerprint", "--model", "reader")["fingerprint"]
        before, target = text.split("[models.reader]", 1)
        self.path.write_text(before + "[models.reader]" + target.replace("UNVERIFIED", fp, 1))
        proc = subprocess.Popen([sys.executable, "-B", "-m", "starcrossing", "run", "--allow-live",
                                 "--route", "research", "--prompt", "synthetic", "--json"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            until = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < until and proc.poll() is None:
                time.sleep(0.02)
            self.assertTrue(marker.exists())
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(json.loads(out)["execution_status"], "CANCELED", err)
            self.assertFalse(Path("/proc", marker.read_text()).exists())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()

    def test_codex_error_prose_and_denial(self):
        msg = {"type": "item.completed", "item": {"type": "agent_message", "text": "Explain permission denied"}}
        end = {"type": "turn.completed"}
        for events, status in [
            ([msg, end], "SUCCESS"),
            ([msg, end, end], "PARTIAL"),
            ([end, msg], "PARTIAL"),
            ([{"type": "error", "message": "permission denied"}, msg, end], "BLOCKED"),
        ]:
            res = codex.parse("\n".join(map(json.dumps, events)), "", 0)
            self.assertEqual(res["execution_status"], status)

    def test_approval_denial_without_tool_info(self):
        events = [{"event": "step_update", "step_update": {"state": "DENIED"}},
                  {"event": "result", "result": {"status": "SUCCESS", "response": "done"}}]
        result = antigravity.parse("\n".join(map(json.dumps, events)), "", 0)
        self.assertEqual(result["error_type"], "PERMISSION_DENIED")

    def test_recursion_has_no_filesystem_effect(self):
        with patch.dict(os.environ, {"AI_DISPATCH_DEPTH": "1"}):
            self.assertEqual(self.cli("init", code=2)["error_type"], "RECURSION_BLOCKED")
            self.assertEqual(self.run_case()["error_type"], "RECURSION_BLOCKED")
        self.assertFalse(self.state.exists())
        self.assertFalse(self.path.exists())

    def test_prompt_encoding_and_size_fail_before_launch(self):
        path = self.root / "input"
        with patch.object(d, "load_config", return_value=sample()), patch.object(d, "run_process") as child:
            for raw, error in [(b"", "INVALID_PROMPT"), (b"x" * 262145, "INVALID_PROMPT"),
                               (b"\xff", "INVALID_PROMPT_ENCODING"), (b"x\x00", "INVALID_PROMPT")]:
                path.write_bytes(raw)
                result = self.cli("run", "--prompt-file", str(path), "--allow-live", "--json", code=2)
                self.assertEqual(result["error_type"], error)
            child.assert_not_called()

    def test_mocked_usage_is_separate(self):
        bucket = {"id": "example-5h", "remaining_fraction": 0.3}
        data = {"status": "SUCCESS", "command": {"data": {"groups": [{"buckets": [bucket]}]}}}
        with patch.object(d, "run_process", return_value=(json.dumps(data), "", 0, None)) as child:
            res = self.cli("usage", "--provider", "antigravity", "--allow-network")
            self.assertEqual(child.call_args.args[0], ["agy", "usage", "--json"])
            self.assertFalse(res["advisory"]["auto_fallback"])
        with patch.object(d, "deepseek_balance", return_value={"status": "SUCCESS", "balance":
                          {"currency": "CNY", "total_balance": 10}}):
            res = self.cli("usage", "--provider", "deepseek", "--allow-network")
            self.assertEqual(res["advisory"]["available_balance"], 10)
        self.assertEqual(self.cli("history"), [])

    def test_state_inside_write_scope_is_never_created(self):
        res = self.run_case("--cwd", str(self.root), "--allow-write", "--write-scope", str(self.root))
        self.assertEqual(res["error_type"], "UNSAFE_WRITE_WORKSPACE")
        self.assertFalse(self.state.exists())

    def test_fifo_input_blocked_without_open(self):
        path = self.root / "input"
        os.mkfifo(path)
        with patch.object(d, "load_config", return_value=sample()), patch.object(d, "run_process") as child:
            result = self.cli("run", "--prompt-file", str(path), "--allow-live", "--json", code=2)
            self.assertEqual(result["error_type"], "INVALID_PROMPT_FILE")
            child.assert_not_called()

    def test_confirmed_target_fake_process_and_history(self):
        exe = self.root / "fake"
        events = [{"type": "item.completed", "item": {"type": "agent_message", "text": "synthetic answer"}},
                  {"type": "turn.completed", "usage": {"input_tokens": 5}}]
        lines = "\n".join(map(json.dumps, events))
        exe.write_text(f"#!{sys.executable}\nimport sys\n"
                       f"if 'public' in sys.stdin.read(): print({lines!r})\n")
        exe.chmod(0o700)
        self.cli("init")
        text = self.template.replace("replace-reader", "synthetic-reader").replace(
            'executable = "codex"', f'executable = "{exe}"', 1)
        self.path.write_text(text)
        fp = self.cli("fingerprint", "--model", "reader")["fingerprint"]
        before, target = text.split("[models.reader]", 1)
        self.path.write_text(before + "[models.reader]" + target.replace("UNVERIFIED", fp, 1))
        res = self.run_case("--allow-live", "--route", "research", code=0)
        self.assertTrue(res["invoked"])
        self.assertIsNone(res["task_success"])
        self.assertEqual(res["response"], "synthetic answer")
        self.assertEqual(self.cli("history", "--summary")["tokens"]["input_tokens"], 5)
        self.path.write_text(self.path.read_text().replace("synthetic-reader", "other-reader"))
        self.assertEqual(self.run_case("--route", "research", "--allow-live")["error_type"], "UNVERIFIED_MODEL")
        self.assertEqual(self.cli("history", "--summary")["calls"], 1)
