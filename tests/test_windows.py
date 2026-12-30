"""Offline checks for the boundary between observation and a routing suggestion."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from flows import fake_config, program, verify_html, SENTINEL
from starcrossing import dispatch, observations, reporting, views

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "starcrossing/default.toml"
OBSERVED = datetime.fromisoformat("2026-12-28T00:00:00+08:00")
STAMP = int(OBSERVED.timestamp())
WEEK = dict(usedPercent=82, windowDurationMins=10080)
CURRENT = dict(WEEK, resetsAt=STAMP + 1)
VALID = dict(primary=CURRENT)


def quota(first=VALID, **others):
    return {"rateLimitsByLimitId": {"one": first, **others}}


class WindowTests(unittest.TestCase):
    def compare(self, source, reason, *, observed=OBSERVED.isoformat(), threshold=25,
                partial=False):
        days = [{"startDate": "2026-12-27", "tokens": 17}]
        if partial:
            days.append({})
        account = observations.snapshot(source, {"dailyUsageBuckets": days},
                                        threshold=threshold, observed=observed)
        if partial:
            account["status"] = "PARTIAL"
        config = dispatch.load_config(TEMPLATE)
        status = reporting.status(config, config["routes"], account)
        # The report clock and week are deliberately after the observation.
        report = reporting.build([], config, account, monday="2027-02-01",
                                 now=OBSERVED + timedelta(days=100))
        advice = status["advice"]
        self.assertEqual(advice, report["advice"])
        self.assertEqual(advice["reason"], reason)
        self.assertEqual(json.loads(json.dumps(report))["advice"], advice)
        hero, page = views.hero(report), views.html(report)
        low = {"BELOW_RESERVE": True, "AT_OR_ABOVE_RESERVE": False}.get(reason)
        self.assertIs(advice["below_reserve"], low)
        self.assertEqual(advice["action"], {True: "REVIEW_LIGHT", False: "KEEP_MANUAL",
                                           None: "CHECK_SCOPE"}[low])
        for obj in status, report:
            self.assertEqual("周余量低于保留线" in views.text(obj), low is True)
            if low is None:
                self.assertIn("核对窗口", views.text(obj))
        self.assertEqual("优先复核轻任务分工" in page, low is True)
        if low is None and reason != "NO_RESERVE":
            self.assertIsNone(advice["weekly"])
            self.assertIn("核对窗口", hero)
            self.assertNotIn('class="meterbar"', hero)
            self.assertNotIn("<span>%</span>", hero)
            if account["windows"]:
                self.assertIn("仅供复核", page)
        else:
            self.assertIn('class="meterbar"', hero)
            self.assertEqual(advice["weekly"], account["windows"][0])
        return report

    def test_valid_observation_independent_of_generation(self):
        self.compare(quota(), "BELOW_RESERVE")
        self.assertEqual(reporting.demo(OBSERVED + timedelta(days=500))["advice"]["action"],
                         "REVIEW_LIGHT")

    def test_at_reserve(self):
        self.compare(quota({"primary": dict(CURRENT, usedPercent=75)}), "AT_OR_ABOVE_RESERVE")

    def test_expired_keeps_detail(self):
        obj = self.compare(quota({"primary": dict(WEEK, resetsAt=STAMP-1)}), "RESET_EXPIRED")
        detail = obj["account"]["windows"][0]
        self.assertEqual(detail["remaining_pct"], 18)
        self.assertEqual(detail["reset"], "2026-12-27T15:59:59+00:00")
        self.assertIn("已到期", views.text(obj))
        self.assertIn("已到期", views.accounts(obj))

    def test_equal_instant_with_different_offsets(self):
        for timestamp in (OBSERVED.isoformat(), "2026-12-27T11:00:00-05:00", "2026-12-27T16:00:00Z"):
            self.compare(quota({"primary": dict(WEEK, resetsAt=STAMP)}),
                         "RESET_EXPIRED", observed=timestamp)

    def test_incomplete_pool_does_not_fall_back_to_compatibility(self):
        for other in ({}, None, 1, {"secondary": False}, {"primary": dict(CURRENT, usedPercent=101)}):
            source = dict(quota(two=other), rateLimits=VALID)
            self.compare(source, "INCOMPLETE_POOLS")

    def test_unclassified_window(self):
        for mins in (None, True, "300", 0, -1):
            self.compare(quota(dict(VALID, secondary=dict(usedPercent=1, windowDurationMins=mins))),
                         "UNKNOWN_DURATION")
        self.compare(quota(two={"primary": {"usedPercent": 70}}), "UNKNOWN_DURATION")

    def test_two_weekly_windows_even_if_one_expired(self):
        for other in (CURRENT, dict(WEEK, resetsAt=STAMP-1)):
            self.compare(quota(two={"secondary": other}), "MULTIPLE_WEEKS")

    def test_known_five_hours(self):
        five = {"primary": dict(CURRENT, windowDurationMins=300)}
        self.compare(quota(two=five), "BELOW_RESERVE")
        self.compare(quota(five), "NO_WEEK")

    def test_partial_daily_keeps_week(self):
        self.compare(quota(), "BELOW_RESERVE", partial=True)

    def test_absent_reset_is_unknown(self):
        obj = self.compare(quota({"primary": WEEK}), "BELOW_RESERVE")
        self.assertEqual(obj["advice"]["weekly"]["reset_state"], "UNKNOWN")
        self.assertIn("重置 未知", views.text(obj))
        self.assertIn("重置时间　未知", views.hero(obj))
        self.assertNotIn("倒计时", views.html(obj))

    def test_explicit_invalid_reset(self):
        for value in (None, False, -1, 0, 1.5, "bad", 253402300800, {}):
            with self.subTest(value=value):
                obj = self.compare(quota({"primary": dict(WEEK, resetsAt=value)}), "RESET_INVALID")
                self.assertIn("重置 无效", views.accounts(obj))
                self.assertIsNone(obj["account"]["windows"][0]["reset"])

    def test_unusable_observation_instant(self):
        for value in (None, 0, "bad", "2026-12-28T00:00:00"):
            self.compare(quota(), "RESET_UNCOMPARABLE", observed=value)

    def test_no_reserve(self):
        obj = self.compare(quota(), "NO_RESERVE", threshold=None)
        self.assertIn("未设置保留线", views.hero(obj))


class ObserverCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = fake_config(self.home, TEMPLATE.read_text())

    def check_cli(self, source, reason, code, *, online=True, fail_daily=False):
        # All protocol traffic terminates in this disposable script.
        if online:
            replies = [dict(result={}), None,
                       dict(result=source) if source else dict(error={"message": SENTINEL}),
                       dict(error={"message": SENTINEL}) if fail_daily else
                       dict(result={"dailyUsageBuckets": []})]
            program(self.home / "codex", f"""
if sys.argv[1:] != ["app-server"]: sys.exit(3)
for method, reply in zip(["initialize","initialized","account/rateLimits/read","account/usage/read"],
                         {replies!r}):
    request=json.loads(input())
    if method != request["method"]: sys.exit(4)
    if reply: print(json.dumps(dict(reply, id=request["id"])),flush=True)
if sys.stdin.read(): sys.exit(5)
""")
        dest = self.home / "sample.html"
        for command in ("status", "report"):
            args = [sys.executable, "-B", *(["-O"] if sys.flags.optimize else []),
                    "-m", "starcrossing", "--config", self.cfg,
                    "--state-dir", self.home / "state", command]
            if online:
                args.extend(["--observe-codex", "--allow-network"])
            for structured in (True, False):
                opts = ["--json"] if structured else []
                if command == "report" and structured:
                    opts.extend(["--html", dest])
                run = subprocess.run(args + opts, cwd=self.home, capture_output=True, text=True,
                                     timeout=12, env=dict(HOME=str(self.home), PATH="/usr/bin:/bin",
                                     LANG="C.UTF-8", PYTHONPATH=str(ROOT)))
                self.assertEqual((run.returncode, run.stderr), (code, ""))
                self.assertNotIn(SENTINEL, run.stdout)
                if not structured:
                    phrase = "周余量低于保留线" if reason == "BELOW_RESERVE" else "核对窗口"
                    self.assertIn(phrase, run.stdout)
                    continue
                obj = json.loads(run.stdout)
                self.assertEqual(obj["advice"]["reason"], reason)
                if command == "report":
                    verify_html(dest, obj)
                    self.assertEqual(obj["dispatch"]["records"], 0)
                    self.assertEqual("优先复核轻任务分工" in dest.read_text(), reason == "BELOW_RESERVE")
        if not online:
            self.assertFalse((self.home / "trace").exists())

    def test_offline(self):
        self.check_cli(None, "NO_WINDOWS", 0, online=False)

    def test_read_failure(self):
        self.check_cli(None, "NO_WINDOWS", 2)

    def test_incomplete(self):
        self.check_cli(quota({"primary": WEEK}, two={}), "INCOMPLETE_POOLS", 2)

    def test_old_window(self):
        self.check_cli(quota({"primary": dict(WEEK, resetsAt=1)}), "RESET_EXPIRED", 0)

    def test_bad_time(self):
        self.check_cli(quota({"primary": dict(WEEK, resetsAt="bad")}), "RESET_INVALID", 2)

    def test_good_window(self):
        self.check_cli(quota({"primary": WEEK}), "BELOW_RESERVE", 0)

    def test_daily_failure(self):
        self.check_cli(quota({"primary": WEEK}), "BELOW_RESERVE", 2, fail_daily=True)
