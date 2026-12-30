import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

from starcrossing import dispatch, observations, reporting
from flows import fake_config, flow, invoke, observer, program, SENTINEL

ROOT=Path(__file__).resolve().parents[1]
PREFIX=[sys.executable,"-B",*(["-O"] if sys.flags.optimize else []),"-m","starcrossing"]
TEMPLATE=(ROOT/"starcrossing/default.toml").read_text()


class Resources(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.cfg=fake_config(self.home,TEMPLATE)
        self.trace=self.home/"trace"
        self.prefix=[*PREFIX,"--config",self.cfg]

    def call(self,*args,code=0,extra=None):
        result=invoke(self.prefix,self.home,*args,code=code,extra={"PYTHONPATH":str(ROOT),**(extra or {})})
        self.assertNotIn(SENTINEL,json.dumps(result))
        return result

    def test_offline_no_state(self):
        s=self.call("status","--json")
        self.assertEqual(s["account"]["status"],"NOT_QUERIED")
        self.assertEqual(self.call("report","--json")["dispatch"]["records"],0)
        self.assertFalse((self.home/".local").exists())
        self.assertFalse(self.trace.exists())

    def test_observation_requires_consent(self):
        for cmd in (["usage","--provider","openai"],["status","--observe-codex"],["report","--observe-codex"]):
            self.assertEqual(self.call(*cmd,code=2)["error_type"],"NETWORK_NOT_AUTHORIZED")
        self.assertEqual(self.call("report","--allow-network",code=2)["error_type"],"OBSERVATION_REQUIRED")
        self.assertFalse(self.trace.exists())

    def test_observation_recursion_lock(self):
        cmd=["usage","--provider","openai","--allow-network"]
        self.assertEqual(self.call(*cmd,extra={"STARCROSSING_DEPTH":"1"},code=2)["error_type"],"RECURSION_BLOCKED")
        state=self.home/".local/state/starcrossing"
        with dispatch.lock(dispatch.private_state(state),"dispatch.lock"):
            self.assertEqual(self.call(*cmd,code=2)["error_type"],"DISPATCH_BUSY")
        self.assertFalse(self.trace.exists())

    def test_readonly_rpc(self):
        s=self.call("status","--observe-codex","--allow-network","--json")
        self.assertEqual(s["account"]["status"],"SUCCESS")
        self.assertEqual(s["account"]["daily"]["tokens"],648000)
        self.assertEqual(len(self.trace.read_text().splitlines()),4)
        self.assertTrue(s["advice"]["below_reserve"])

    def test_invalid_rpc(self):
        for key in ("bad","oversize","mismatch"):
            observer(self.home/"codex",self.trace,key)
            s=self.call("usage","--provider","openai","--allow-network",code=2)
            self.assertEqual(s["status"],"UNAVAILABLE")
            self.assertTrue(s["errors"])

    def test_rpc_partial_failure(self):
        for key in ("noquota","nodaily"):
            observer(self.home/"codex",self.trace,key)
            s=self.call("report","--observe-codex","--allow-network","--json",code=2)
            self.assertEqual(s["account"]["status"],"PARTIAL")
            self.assertEqual(bool(s["account"]["windows"]),key=="nodaily")
            self.assertEqual(bool(s["account"]["daily"]["days"]),key=="noquota")

    def test_private_timeout(self):
        cli=self.home/"codex"
        program(cli,"import time\ntime.sleep(4)")
        result=observations.observe(dict(executable=str(cli)),{"HOME":str(self.home)},dispatch.stop_group,timeout=.08)
        self.assertEqual(result["errors"]["initialize"],"TIMEOUT")

    def test_export_guards(self):
        dest=self.home/"file"
        dest.write_text(SENTINEL)
        link=self.home/"link"
        link.symlink_to(dest)
        for p in (dest,link,self.home/".local/state/starcrossing/x"):
            self.assertEqual(self.call("report","--html",p,code=2)["error_type"],"UNSAFE_OUTPUT")
        self.assertEqual(dest.read_text(),SENTINEL)
        self.assertEqual(self.call("report","--demo","--observe-codex","--allow-network",code=2)["error_type"],"DEMO_OFFLINE_ONLY")
        self.assertFalse(self.trace.exists())

    def test_conflicting_dates(self):
        for opts in (["--week","2026-12-21","--period","7d"],["--week","bad"],["--period","7d","--demo"]):
            p=subprocess.run([*self.prefix,"report",*opts],cwd=ROOT,env={"HOME":str(self.home),"PATH":"/usr/bin:/bin"},capture_output=True,timeout=10)
            self.assertEqual(p.returncode,2)

    def test_invalid_resource_config(self):
        raw=self.cfg.read_text()
        for s in [raw.replace("version = 3","version = true"),raw.replace('code="A"','code="<tag>"'),
                  raw.replace(str(self.home/"codex"),"codex"),raw.replace("0.25","1.25")]:
            self.cfg.write_text(s)
            self.assertEqual(self.call("status",code=2)["error_type"],"INVALID_CONFIG")

    def test_same_group_and_paid_advice(self):
        c=dispatch.load_config(self.cfg)
        c["route_profiles"]["conserve"]["routes"]["light"]="builder"
        c["quota_policy"]["groups"]["execution"]["models"].append("demo")
        warnings=reporting.manual(c)
        self.assertIn("SAME_GROUP",warnings)
        self.assertIn("PAID_CONSENT_REQUIRED",warnings)

    def test_unreadable_record_counted(self):
        state=self.home/".local/state/starcrossing"
        state.mkdir(mode=0o700,parents=True)
        path=state/("a"*32+".json")
        path.write_text("raw private data")
        self.assertEqual(self.call("report","--json")["dispatch"]["excluded"]["unreadable"],1)

    def test_full_flow(self):
        flow([sys.executable,"-B",*(["-O"] if sys.flags.optimize else []),"-c",
              "import sys;sys.path.insert(0,sys.argv.pop(1));from starcrossing.dispatch import entrypoint;sys.exit(entrypoint())",str(ROOT)],TEMPLATE)

    def test_documented_commands(self):
        for name in ("README.md","README.zh-CN.md"):
            doc=(ROOT/name).read_text()
            block=doc.split("<!-- offline-check -->")[1]
            lines=[s for s in block.splitlines() if s.startswith("python3 ")]
            self.assertEqual(len(lines),5)
            for line,expected in zip(lines,[0,0,0,0,2]):
                args=shlex.split(line)
                self.assertFalse({"--allow-network","--allow-live"} & set(args))
                with tempfile.TemporaryDirectory() as home:
                    p=subprocess.run([*PREFIX,*args[3:]],env=dict(HOME=home,PATH="/usr/bin:/bin",PYTHONPATH=str(ROOT)),
                                     cwd=home,capture_output=True,timeout=12,text=True)
                    self.assertEqual(p.returncode,expected)
                    if "--html" in args:
                        self.assertTrue((Path(home)/"demo.html").is_file())
                        self.assertEqual(json.loads(p.stdout)["controller"]["all"]["eligible"],54)
                    if expected:
                        self.assertIn("UNVERIFIED_MODEL",p.stdout)

    def test_nested_export_blocked(self):
        dest=self.home/"nested.html"
        self.assertEqual(self.call("report","--demo","--html",dest,code=2,
                                   extra={"STARCROSSING_DEPTH":"1"})["error_type"],"RECURSION_BLOCKED")
        self.assertFalse(dest.exists())

    def test_observer_does_not_require_execution_target(self):
        self.cfg.write_text(self.cfg.read_text().replace('provider = "openai"','provider = "custom"'))
        data=self.call("usage","--provider","openai","--allow-network")
        self.assertEqual(data["status"],"SUCCESS")
        self.assertEqual(data["windows"][0]["remaining_pct"],18)
