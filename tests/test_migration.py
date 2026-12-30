"""Offline compatibility tests. Every state directory is under a temporary HOME."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from starcrossing import compat, dispatch as d, isolation
from starcrossing.adapters import DispatchError
from support import sample


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": tmp.name, "PATH": "/usr/bin:/bin"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.home / "scratch"
        (self.repo / ".git").mkdir(parents=True)
        self.state = self.home / "custom"

    def run_target(self, write=False):
        extra = ["--model", "reviewer", "--allow-write", "--allow-prompt-argv",
                 "--write-scope", str(self.repo)] if write else []
        args = d.parser().parse_args(["--state-dir", str(self.state), "run", "--prompt", "sample",
                                      "--cwd", str(self.repo), "--allow-live", *extra])
        with patch.object(d, "run_process") as child:
            result = d.execute(args, sample())
            child.assert_not_called()
        return result["error_type"]

    def test_cli_help_and_no_short_alias(self):
        result = subprocess.run([sys.executable, "-B", "-m", "starcrossing", "--help"],
                                capture_output=True, text=True, check=True)
        self.assertIn("usage: starcrossing", result.stdout)
        self.assertIn("StarCrossing", result.stdout)
        self.assertNotIn("ai-dispatch", result.stdout)

    def test_both_markers_propagate(self):
        child = d.child_env({})
        for key in ("STARCROSSING_DEPTH", "AI_DISPATCH_DEPTH"):
            self.assertEqual(child[key], "1")

    def test_recursion_old_new_and_conflicting(self):
        for a, b in [("1", "0"), ("0", "1"), ("", "0"), ("0", "bad"), ("1", "1")]:
            with self.subTest(new=a, old=b), patch.dict(os.environ, {
                    "STARCROSSING_DEPTH": a, "AI_DISPATCH_DEPTH": b}):
                self.assertEqual(self.run_target(), "RECURSION_BLOCKED")
                for args in (["init"], ["usage", "--provider", "antigravity", "--allow-network"],
                             ["usage", "--provider", "deepseek", "--allow-network"]):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out), patch.object(d, "run_process") as child, \
                            patch.object(d, "_balance_open") as net:
                        self.assertEqual(d.main(args), 2)
                        self.assertEqual(json.loads(out.getvalue())["error_type"], "RECURSION_BLOCKED")
                        child.assert_not_called()
                        net.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_old_config_and_history_ignored(self):
        old = self.home / ".config/ai-dispatch/routing.toml"
        old.parent.mkdir(parents=True)
        old.write_text("old = invalid")
        self.assertEqual(d.default_config(), d.ROOT / "default.toml")
        self.assertEqual(d.user_config(), self.home / ".config/starcrossing/routing.toml")
        self.assertEqual(compat.default_state(), self.home / ".local/state/starcrossing")
        d.initialize(d.user_config())
        self.assertEqual(old.read_text(), "old = invalid")
        for path in compat.legacy_states():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(d.main(["--state-dir", str(path), "history"]), 2)
            self.assertEqual(json.loads(out.getvalue())["error_type"], "LEGACY_STATE_DIR")
            self.assertFalse(path.exists())

    def test_old_confirmation_is_stale(self):
        import hashlib
        target = sample()["models"]["reader"]
        spec = {k: v for k, v in target.items() if k != "verification"}
        previous = json.dumps(spec, sort_keys=True, separators=(",", ":"))
        target["verification"] = "sha256:" + hashlib.sha256(previous.encode()).hexdigest()
        self.assertEqual(d.verification_status(target), "STALE")
        args = d.parser().parse_args(["run", "--dry-run", "--prompt", "hello"])
        with self.assertRaisesRegex(DispatchError, "UNVERIFIED_MODEL"):
            d.gate(args, target)

    def test_lock_from_either_predecessor_blocks_new_process(self):
        for root in compat.legacy_states():
            with self.subTest(name=root.name), d.lock(d.private_state(root), "dispatch.lock"):
                self.assertEqual(self.run_target(), "DISPATCH_BUSY")
                self.assertEqual(self.run_target(write=True), "DISPATCH_BUSY")

    def test_writer_uses_canonical_path_and_legacy_workspace_locks(self):
        alias = self.home / "alias"
        alias.symlink_to(self.repo)
        key = "workspace-" + d.digest(alias.resolve()) + ".lock"
        for root in compat.legacy_states():
            with self.subTest(name=root.name), d.lock(d.private_state(root), key):
                self.assertEqual(self.run_target(write=True), "WORKSPACE_BUSY")

    def test_new_process_holds_each_predecessor_lock(self):
        with d.execution_locks(self.state, self.repo):
            for root in compat.legacy_states():
                for key in ("dispatch.lock", "workspace-" + d.digest(self.repo) + ".lock"):
                    with self.assertRaisesRegex(DispatchError, "BUSY"), d.lock(root, key):
                        self.fail("a second launch obtained the same lock")
                self.assertFalse(list(root.glob("*.json")))
        with d.execution_locks(self.state, self.repo):
            pass

    def test_different_custom_directories_still_serialize(self):
        with d.execution_locks(self.home / "another"):
            self.assertEqual(self.run_target(), "DISPATCH_BUSY")

    def test_failure_releases_earlier_locks_and_rejects_symlink(self):
        legacy = compat.legacy_states()[-1]
        legacy.parent.mkdir(parents=True)
        legacy.symlink_to(self.repo)
        self.assertEqual(self.run_target(), "UNSAFE_STATE_DIR")
        with d.lock(self.state, "dispatch.lock"):
            self.assertFalse((self.repo / "dispatch.lock").exists())

    def test_protect_legacy_and_new_state_and_config(self):
        for path in compat.protected_dirs():
            (path / ".git").mkdir(parents=True)
            with self.assertRaisesRegex(DispatchError, "UNSAFE_WRITE_WORKSPACE"):
                isolation.validate_write_workspace(path)

    def test_legacy_lock_blocks_usage_process(self):
        with d.lock(d.private_state(compat.legacy_states()[0]), "dispatch.lock"), \
                patch.object(d, "run_process") as child, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(d.main(["usage", "--provider", "antigravity", "--allow-network"]), 2)
            child.assert_not_called()
