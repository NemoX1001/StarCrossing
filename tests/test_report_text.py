"""Offline report checks using synthetic metadata and a fixed clock."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from starcrossing import dispatch, reporting, views
from support import confirm
from test_metrics import NOW, WEEK, embedded, history


class ReportTextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = dispatch.load_config(dispatch.ROOT / "default.toml")
        self.config["routes"]["light"] = "reader"
        reader = self.config["models"]["reader"]
        reader.update(id="synthetic-reader", executable="fixture-reader")
        confirm(reader)
        self.config["projects"] = dict(version=1, roots=[])
        for code in ("A", "B"):
            path = self.root / code
            path.mkdir()
            self.config["projects"]["roots"].append(dict(code=code, path=str(path)))
        self.rows = []

    def add(self, usage, code="A", **changes):
        row = history(usage=usage, workspace_hash=dispatch.digest(self.root / code),
                      route="light", route_profile=None, requested_model="synthetic-reader")
        self.rows.append(dict(row, **changes))

    def report(self):
        page = self.root / "report.html"
        args = ["--state-dir", str(self.root / "state"), "report", "--week", WEEK]
        with patch.object(dispatch, "load_config", return_value=self.config), \
                patch.object(dispatch, "history", return_value=self.rows), \
                patch.object(reporting, "datetime", wraps=datetime) as clock, \
                patch.object(reporting.shutil, "which", return_value=None):
            clock.now.return_value = NOW
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(dispatch.main([*args, "--html", str(page), "--json"]), 0)
            snapshot = json.loads(output.getvalue())
            self.assertEqual(embedded(page.read_text()), snapshot)
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(dispatch.main(args), 0)
            text = output.getvalue()
            self.assertEqual(text, views.text(snapshot) + "\n")
        self.assertIsNone(snapshot["dispatch"]["task_acceptance"])
        self.assertNotIn("synthetic-reader", text)
        return snapshot, text

    def test_components_without_total_and_alternative_warnings(self):
        self.add(dict(input_tokens=1200, cached_input_tokens=900, output_tokens=42))
        snapshot, text = self.report()
        data = snapshot["dispatch"]
        self.assertEqual(data["state"], "PARTIAL")
        self.assertEqual(data["success"], 1)
        self.assertIn("任务执行  记录 1  未启动 0  协议成功 1  成功率 100.0%  任务验收另行判断", text)
        for name, row in (("合计", data["all"]), ("项目 A", data["projects"]["A"])):
            self.assertEqual(row["tokens"], dict(input=1200, cached_input=900, output=42,
                                                  total=None, uncached_input=None))
            self.assertEqual(row["coverage"]["total"], 0)
            self.assertIn(name + "  1 次派发  输入 1,200  缓存输入 900  输出 42  总量未上报", text)
        self.assertIn("用量覆盖  输入 1/1  缓存输入 1/1  输出 1/1  总量 0/1", text)
        self.assertEqual(self.config["routes"]["light"], "reader")
        self.assertEqual(self.config["route_profiles"]["conserve"]["routes"]["light"], "reviewer")
        self.assertEqual(snapshot["warnings"], ["NOT_CONFIRMED", "CLI_UNAVAILABLE",
                                                "ARGV_CONSENT_REQUIRED", "POOL_RELATION_UNKNOWN"])
        for code in snapshot["warnings"]:
            self.assertIn("备选路由 conserve / light  " + views.WARN[code], text)

    def test_complete_zero_counters_without_weighting(self):
        self.add(dict(input_tokens=0, cached_input_tokens=0, output_tokens=0, total_tokens=0))
        snapshot, text = self.report()
        data = snapshot["dispatch"]
        self.assertEqual(data["state"], "PARTIAL")
        self.assertEqual(data["all"]["reasons"], {"UNVERIFIED_MODEL_ID": 1})
        self.assertIsNone(data["all"]["points"])
        self.assertIn("输入 0  缓存输入 0  输出 0  总量 0", text)
        self.assertIn("用量覆盖  输入 1/1  缓存输入 1/1  输出 1/1  总量 1/1", text)
        self.assertIn("计权条件  满足 0/1  实际模型未确认 1 次", text)
        self.assertNotIn("部分字段可用", text)

    def test_no_usage_and_no_alternative(self):
        self.config["route_profiles"].pop("conserve")
        self.add(None)
        snapshot, text = self.report()
        self.assertEqual(snapshot["warnings"], ["NO_CONSERVE_ROUTE"])
        self.assertEqual(snapshot["dispatch"]["state"], "NO_USAGE")
        self.assertIn("输入未上报  缓存输入未上报  输出未上报  总量未上报", text)
        self.assertIn("用量覆盖  输入 0/1  缓存输入 0/1  输出 0/1  总量 0/1", text)
        self.assertIn("计权条件  满足 0/1  无用量 1 次", text)
        self.assertIn("备选路由 conserve / light  未配置", text)

    def test_partial_subtotals_and_total_only_across_projects(self):
        self.add(dict(input_tokens=10, cached_input_tokens=3, output_tokens=2))
        self.add(dict(input_tokens=7, output_tokens=0), execution_status="FAILED")
        self.add(dict(total_tokens=55), "B")
        self.add(None, invoked=False)
        snapshot, text = self.report()
        data = snapshot["dispatch"]
        self.assertEqual(data["all"]["tokens"], dict(input=17, cached_input=3, output=2,
                                                      total=55, uncached_input=None))
        self.assertEqual(data["all"]["coverage"], dict(input=2, cached_input=1, output=2,
                                                        total=1, uncached_input=0))
        self.assertIn("任务执行  记录 4  未启动 1  协议成功 2", text)
        self.assertIn("合计  3 次派发  输入小计 17  缓存输入小计 3  输出小计 2  总量小计 55", text)
        self.assertIn("用量覆盖  输入 2/3  缓存输入 1/3  输出 2/3  总量 1/3", text)
        self.assertIn("项目 A  2 次派发  输入 17  缓存输入小计 3  输出 2  总量未上报", text)
        self.assertIn("用量覆盖  输入 2/2  缓存输入 1/2  输出 2/2  总量 0/2", text)
        self.assertIn("项目 B  1 次派发  输入未上报  缓存输入未上报  输出未上报  总量 55", text)
        self.assertIn("用量覆盖  输入 0/1  缓存输入 0/1  输出 0/1  总量 1/1", text)
