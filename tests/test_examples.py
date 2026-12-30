"""Exercise public commands in a clean process against a deliberately bad user config."""
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("plan", False, [], "demo", "base", None),
    ("research", True, [], "demo", "route_profile", None),
    ("research", False, [], "reader", "base", "UNVERIFIED_MODEL"),
    ("develop", False, [], "builder", "base", "PAID_NOT_AUTHORIZED"),
    ("develop", False, ["--allow-paid"], "builder", "base", "UNVERIFIED_MODEL"),
    ("research", True, ["--model", "reader"], "reader", "explicit_model", "UNVERIFIED_MODEL"),
    ("audit", True, [], "reviewer", "base", "UNVERIFIED_MODEL"),
    ("develop", True, [], "demo", "route_profile", None),
    ("unknown", True, ["--model", "demo"], None, None, "UNKNOWN_ROUTE"),
]


def checked(cmd, cwd, home, code=0):
    env = dict(HOME=str(home), PATH="/usr/bin:/bin", LANG="C.UTF-8", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=20)
    if result.returncode != code:
        raise AssertionError(f"expected exit {code}, got {result.returncode}")
    return json.loads(result.stdout)


def check_matrix(prefix, cwd, home):
    for route, preview, extra, alias, source, error in CASES:
        opts = ["--route-profile", "preview"] if preview else []
        cmd = [*prefix, *opts, "run", "--route", route, *extra, "--prompt", "hello", "--dry-run", "--json"]
        result = checked(cmd, cwd, home, 2 if error else 0)
        status = "BLOCKED" if error else "SUCCESS"
        selection = result.get("selection", {})
        if (result["execution_status"], result["error_type"], selection.get("alias"),
                selection.get("source")) != (status, error, alias, source):
            raise AssertionError(f"unexpected route or result for {route}, profile={preview}, options={extra}")
        if result["invoked"] is not False or result["task_success"] is not None or result["dry_run"] is not True:
            raise AssertionError("preview launched work or claimed acceptance")
        if (home / ".local/state").exists():
            raise AssertionError("dry run created state")


class ExampleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        user = self.home / ".config/starcrossing/routing.toml"
        user.parent.mkdir(parents=True)
        user.write_text("not valid TOML")
        self.prefix = [sys.executable, "-B", "-m", "starcrossing", "--config", "starcrossing/default.toml"]

    def test_routes_with_conflicting_user_configuration(self):
        check_matrix(self.prefix, ROOT, self.home)
        cmd = [*self.prefix, "--route-profile", "preview", "run", "--route", "research",
               "--prompt-file", str(self.home / "absent"), "--dry-run", "--json"]
        res = checked(cmd, ROOT, self.home)
        self.assertEqual(res["execution_status"], "SUCCESS")
        self.assertFalse(res["invoked"])
        self.assertIsNone(res["task_success"])
        self.assertFalse((self.home / ".local/state").exists())

    def test_bilingual_preview_examples(self):
        for name in ("README.md", "README.zh-CN.md"):
            doc = (ROOT / name).read_text(encoding="utf-8")
            commands = re.findall(r"^python3 -m starcrossing .* --dry-run --json$", doc, re.M)
            self.assertEqual(len(commands), 2)
            excerpt = json.loads(re.search(r"```json\n(.*?)\n```", doc, re.S).group(1))
            for line, code in zip(commands, (0, 2)):
                args = shlex.split(line)
                self.assertEqual(args[:5], ["python3", "-m", "starcrossing", "--config", "starcrossing/default.toml"])
                self.assertNotIn("--allow-live", args)
                cmd = [sys.executable, "-B", *args[1:]]
                result = checked(cmd, ROOT, self.home, code)
                self.assertFalse(result["invoked"])
                self.assertIsNone(result["task_success"])
                if code == 0:
                    self.assertEqual({k: result[k] for k in excerpt}, excerpt)
                else:
                    self.assertEqual(result["error_type"], "UNVERIFIED_MODEL")
            self.assertFalse((self.home / ".local/state").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
