"""Resource contracts. No user config, service, or external model."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from flows import fake_config, program, SENTINEL
from starcrossing import dispatch as d, observations, resource_cache as cache, resources as r, terminal
from starcrossing.adapters import DispatchError, antigravity

TEMPLATE = Path(d.ROOT, "default.toml")
CLOCK = datetime(2030, 1, 10, tzinfo=timezone.utc)


def bucket(name="a-weekly", left=.1, **extra):
    return dict(id=name, remaining_fraction=left, **extra)


def parse(*groups):
    data = dict(groups=[dict(buckets=g, name=SENTINEL) for g in groups])
    return antigravity.parse_quota(json.dumps(dict(status="SUCCESS",command=dict(data=data))), SENTINEL, 0)


def money(code="CNY", total="0.30", gift="0.1", top="0.2"):
    return dict(currency=code, total_balance=total, granted_balance=gift, topped_up_balance=top)


def http(*rows):
    return io.BytesIO(json.dumps(dict(is_available=False,balance_infos=rows)).encode())


def balance(*rows):
    with patch.object(d,"_balance_open",return_value=http(*rows)):
        return d.deepseek_balance("synthetic")


class StatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, dict(HOME=tmp.name,PATH="/usr/bin:/bin",LANG="C.UTF-8"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.path = fake_config(self.home,TEMPLATE.read_text())
        self.state = self.home / "state"
        self.files = self.state / cache.DIRECTORY
        self.cfg = d.load_config(self.path)
        self.cfg["observers"]["antigravity"] = dict(executable=str(self.home/"agy"))
        self.cfg["resources"] = dict(contexts={key:"test" for key in r.NAMES},auto_refresh=list(r.NAMES))
        self.cfg["quota_policy"]["groups"]["review"].update(buckets=["a-weekly"],reserve_weekly=.25)
        self.now = CLOCK
        self.calls = []
        self.values = dict(codex=self.quota(), antigravity=parse([bucket()]),deepseek=balance(money()))

    def quota(self, used=82, **extra):
        win = dict(usedPercent=used,windowDurationMins=10080,**extra)
        return observations.snapshot(dict(rateLimits=dict(primary=win)),dict(dailyUsageBuckets=[]),
                                     observed=self.now.isoformat(),threshold=25)

    def query(self, name, args, cfg):
        self.calls.append(name)
        val = self.values[name]
        if name=="codex" and "observed" in val:
            val = dict(val,observed=self.now.isoformat())
        return val

    def get(self,*flags,failed=False,query=None):
        args=d.parser().parse_args(["--state-dir",str(self.state),"status",*flags])
        obj, rc = r.status(args,self.cfg,self.cfg["routes"],self.path,lambda:self.now,query or self.query)
        self.assertEqual(rc,failed,obj["sources"] if rc!=failed else "")
        return obj

    def cli(self,*flags,code=0):
        out=io.StringIO()
        with redirect_stdout(out):
            rc=d.main(["--config",str(self.path),"--state-dir",str(self.state),"status","--json",*flags])
        self.assertEqual(rc,code,out.getvalue()[:300])
        return json.loads(out.getvalue())

    def test_three_sources_real_entry_fake_io(self):
        raw = dict(status="SUCCESS", command=dict(data=dict(groups=[dict(buckets=[bucket()])])))
        program(self.home/"agy",f"""
if sys.argv[1:]!=['usage','--json'] or 'DEEPSEEK_API_KEY' in os.environ:sys.exit(3)
with open({str(self.home/'ag-trace')!r}, 'a') as f:f.write('X')
print(json.dumps({raw!r}))
""")
        with self.path.open("a") as f:
            f.write(f'\n[observers.antigravity]\nexecutable = "{self.home}/agy"\n')
        with patch.dict(os.environ,DEEPSEEK_API_KEY="synthetic-only"), patch.object(
                d,"_balance_open",return_value=http(money())) as request:
            live=self.cli("--refresh","all","--allow-network")
            self.assertEqual(request.call_count,1)
            saved=self.cli("--offline")
            self.assertEqual(request.call_count,1)
        self.assertEqual((self.home/"ag-trace").read_text(),"X")
        self.assertEqual((self.home/"trace").read_text().count("account/rateLimits/read"),1)
        self.assertEqual(live["account"]["daily"]["tokens"],648000)
        self.assertEqual(saved["account"]["daily"]["state"],"NOT_CACHED")
        for name in r.NAMES:
            a,b=live["sources"][name],saved["sources"][name]
            self.assertEqual((a["origin"],b["origin"]),("LIVE","CACHE"))
            self.assertEqual(a["data"],b["data"])
        self.assertEqual(d.history(self.state),[])
        self.assertEqual(d.summary([])["calls"],0)
        self.assertNotIn(SENTINEL,json.dumps(live))

    def test_legacy_and_unconfigured(self):
        self.cfg=d.load_config(TEMPLATE)
        obj=self.get()
        self.assertEqual(obj["format"],"starcrossing.status.v1")
        self.assertEqual(obj["account"]["status"],"NOT_CONFIGURED")
        self.assertTrue(all(s["freshness"]=="EMPTY" for s in obj["sources"].values()))
        self.assertFalse(self.state.exists())
        self.assertEqual(self.get("--refresh","codex","--allow-network",failed=True)["account"]["status"],"UNSUPPORTED")
        self.assertEqual(self.calls,[])

    def test_rejected_authorization(self):
        self.cfg.pop("resources")
        for flags in (("--refresh",),("--refresh","deepseek")):
            obj=self.get(*flags,failed=True)
            self.assertEqual(obj["sources"]["deepseek"]["issue"],"NETWORK_NOT_AUTHORIZED")
        self.assertEqual(self.calls,[])
        self.assertFalse(self.state.exists())
        self.assertEqual(self.cli("--allow-network",code=2)["error_type"],"OBSERVATION_REQUIRED")
        for key in ("AI_DISPATCH_DEPTH","STARCROSSING_DEPTH"):
            with patch.dict(os.environ,{key:"1"}):
                self.assertEqual(self.cli("--refresh","deepseek","--allow-network",code=2)["error_type"],"RECURSION_BLOCKED")
        with patch.object(d,"usage",side_effect=DispatchError("DISPATCH_BUSY")):
            result=self.cli("--refresh","deepseek","--allow-network",code=2)
            self.assertEqual(result["sources"]["deepseek"]["last_error"],"DISPATCH_BUSY")

    def test_ttl_299_300_301(self):
        self.get()
        for age,count in [(299,1),(300,2),(601,3)]:
            self.now=CLOCK+timedelta(seconds=age)
            self.get()
            self.assertEqual(self.calls,list(r.NAMES)*count)

    def test_configurable_ttl(self):
        self.cfg["resources"]["ttl_seconds"]=30
        self.get()
        self.now+=timedelta(seconds=30)
        self.get()
        self.assertEqual(len(self.calls),6)

    def test_force_single_all_and_once(self):
        self.cfg["resources"]["auto_refresh"]=["antigravity","deepseek"]
        self.get("--refresh","deepseek")
        self.assertEqual(self.calls,["deepseek"])
        self.get("--refresh")
        self.assertEqual(self.calls,["deepseek","antigravity","deepseek"])
        self.get("--refresh","codex","--allow-network")
        self.assertEqual(self.calls.count("codex"),1)
        self.get("--refresh","codex",failed=True)
        self.assertEqual(len(self.calls),4)

    def test_single_success(self):
        self.cfg["resources"]["auto_refresh"]=["codex"]
        obj=self.get()
        self.assertEqual(self.calls,["codex"])
        self.assertTrue(obj["advice"]["below_reserve"])
        self.assertFalse(obj["sources"]["antigravity"]["valid"])

    def test_partial_failure_and_error_status(self):
        self.values["deepseek"]=dict(error_type="NO_API_KEY")
        obj=self.get(failed=True)["sources"]
        self.assertEqual(obj["deepseek"]["last_error"],"NO_API_KEY")
        self.assertTrue(obj["codex"]["valid"] and obj["antigravity"]["valid"])
        self.get()
        self.assertEqual(self.calls,list(r.NAMES))

    def test_failure_keeps_success_and_no_retry(self):
        before=self.get()["sources"]["codex"]
        self.now+=timedelta(seconds=5)
        self.values["codex"]=dict(error_type="TIMEOUT")
        self.get("--refresh","codex",failed=True)
        obj=self.get()
        row=obj["sources"]["codex"]
        self.assertEqual(row["freshness"],"HISTORY")
        self.assertEqual(row["last_error"],"TIMEOUT")
        self.assertNotEqual(row["last_attempt"],row["last_success"])
        self.assertEqual(row["last_success"],before["last_success"])
        self.assertEqual(row["data"]["windows"][0]["remaining_pct"],18)
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.assertEqual(self.calls.count("codex"),2)

    def test_concurrent_refresh_one_winner(self):
        entered,release=Event(),Event()
        def waiting(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return self.query(*args)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.get,"--refresh","deepseek",query=waiting)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(DispatchError) as caught:
                    self.get("--refresh","deepseek")
                self.assertEqual(caught.exception.code,"RESOURCE_REFRESH_BUSY")
                self.assertFalse(self.get("--offline")["sources"]["deepseek"]["valid"])
            finally:
                release.set()
            self.assertTrue(future.result()["sources"]["deepseek"]["valid"])
        self.assertEqual(self.calls,["deepseek"])

    def test_read_twice_without_process_or_network(self):
        self.get()
        with patch("subprocess.Popen",side_effect=AssertionError),patch("socket.socket",side_effect=AssertionError):
            for _ in range(2):
                self.now+=timedelta(seconds=301)
                obj=self.get("--offline",query=Mock(side_effect=AssertionError))
                self.assertIsNone(obj["advice"]["below_reserve"])
                self.assertEqual(obj["sources"]["codex"]["freshness"],"STALE")
            for arg in (("--offline","--allow-network"),("--offline","--observe-codex")):
                self.cli(*arg,code=2)
        self.assertEqual(self.calls,list(r.NAMES))

    def test_offline_conflicts(self):
        for option in ("--refresh","--clear-cache","--demo"):
            run=subprocess.run([sys.executable,"-B","-m","starcrossing","status","--offline",option],
                               cwd=TEMPLATE.parents[1],capture_output=True,timeout=5)
            self.assertEqual(run.returncode,2)
        self.assertFalse((self.home/".local").exists())

    def test_changed_source_and_config(self):
        self.get()
        self.cfg["resources"]["contexts"]["deepseek"]="rotated"
        self.cfg["observers"]["antigravity"]["executable"]=str(self.home/"other/agy")
        items=self.get("--offline")["sources"]
        for name in ("deepseek","antigravity"):
            self.assertEqual(items[name]["issue"],"CONTEXT_CHANGED")
            self.assertIsNone(items[name]["data"])
        self.assertTrue(items["codex"]["valid"])
        with patch.dict(os.environ,CODEX_HOME=str(self.home/"alt")):
            self.assertIsNone(self.get("--offline")["sources"]["codex"]["data"])
        self.cfg["observers"]["codex"]["reserve_weekly"]=.4
        self.assertFalse(self.get("--offline")["sources"]["codex"]["valid"])

    def test_duplicate_ids_preserved_even_with_advisory(self):
        for a,b in ((.1,.8),(.8,.1)):
            q=parse([bucket(left=a)],[bucket(left=b)])
            self.assertEqual(len(q["groups"]),2)
            group=d.quota_advisory(self.cfg,"antigravity",q["quota_remaining"])["groups"]["review"]
            self.assertIsNone(group["below_reserve"])
            self.assertEqual(group["ambiguous_buckets"],["a-weekly"])
            self.values["antigravity"]=dict(q,advisory={"secret":SENTINEL})
            obj=self.get("--refresh","antigravity")
            windows=list(r.windows(obj["sources"]["antigravity"]["data"]))
            self.assertEqual([w["remaining_fraction"] for w in windows],[a,b])
            self.assertTrue(all(w["duplicate"] and w["binding"]=="AMBIGUOUS" for w in windows))
            self.assertEqual(terminal.render(obj).count("AMBIG"),2)
            self.assertNotIn(SENTINEL,json.dumps(obj))

    def test_same_pool_one_entry(self):
        self.cfg["quota_policy"]["groups"]["review"]["models"]=["reviewer","demo"]
        obj=self.get()
        w,=r.windows(obj["sources"]["antigravity"]["data"])
        self.assertEqual(w["configured_models"],["demo","reviewer"])
        self.assertEqual(w["binding"],"USER_CONFIG")
        self.assertEqual(obj["verified_model_links"],[])
        self.assertIsNone(obj["assignment"])

    def test_clock_and_missing_zone(self):
        self.values["antigravity"]=parse([bucket(reset_time="2030-01-02T01:00:00")])
        item=self.get()["sources"]["antigravity"]
        w,=r.windows(item["data"])
        self.assertEqual((w["reset_state"],w["reset_in_seconds"],w["level"]),("NO_ZONE",None,"UNKNOWN"))
        self.now-=timedelta(seconds=1)
        obj=self.get()
        self.assertTrue(all(row["freshness"]=="CLOCK_SKEW" for row in obj["sources"].values()))
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.assertEqual(len(self.calls),3)

    def test_unrecognized_bucket_never_guesses(self):
        self.values["antigravity"]=parse([bucket("a-daily")])
        w,=r.windows(self.get()["sources"]["antigravity"]["data"])
        self.assertEqual((w["period_hint"],w["binding"],w["level"]),(None,"UNKNOWN","NEUTRAL"))

    def test_after_reset_and_cutoff(self):
        self.values["codex"]=self.quota(75,resetsAt=int(CLOCK.timestamp()+5))
        obj=self.get()
        self.assertIs(obj["advice"]["below_reserve"],False)
        self.assertEqual(obj["sources"]["codex"]["data"]["windows"][0]["level"],"NEAR")
        self.now+=timedelta(seconds=5)
        obj=self.get("--offline")
        self.assertEqual(obj["sources"]["codex"]["freshness"],"RESET")
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.values["codex"]=self.quota(90)
        self.assertTrue(self.get()["advice"]["below_reserve"])
        self.assertEqual(self.calls,list(r.NAMES)+["codex"])

    def test_reset_during_other_read(self):
        self.values["codex"]=self.quota(resetsAt=int(CLOCK.timestamp()+1))
        def slow(name,*args):
            if name=="deepseek":
                self.now+=timedelta(seconds=2)
            return self.query(name,*args)
        obj=self.get(query=slow)
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.assertFalse(obj["sources"]["codex"]["valid"])

    def test_missing_reset_and_invalid_reset(self):
        self.assertTrue(self.get()["advice"]["below_reserve"])
        self.values["codex"]=self.quota(resetsAt="bad")
        obj=self.get("--refresh","codex",failed=True)
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.assertEqual(obj["advice"]["reason"],"RESET_INVALID")
        self.assertEqual(parse([bucket(reset_time="bad")])["status"],"UNSUPPORTED_SCHEMA")

    def test_partial_pool_and_multiple_windows(self):
        quota=self.values["codex"]
        quota["windows"].append(dict(quota["windows"][0],minutes=300))
        self.assertTrue(self.get()["advice"]["below_reserve"])
        quota["windows"].append(dict(quota["windows"][0],pool=2))
        self.assertIsNone(self.get("--refresh","codex")["advice"]["below_reserve"])
        quota["windows"].pop()
        quota.update(window_state="PARTIAL",status="PARTIAL")
        self.assertIsNone(self.get("--refresh","codex",failed=True)["advice"]["below_reserve"])

    def test_zero_is_real(self):
        self.values.update(deepseek=balance(money("USD",0,0,0)),codex=self.quota(100),
                           antigravity=parse([bucket(left=0)]))
        obj=self.get()
        page=terminal.render(obj,verbose=True)
        self.assertIn("USD 0",page)
        self.assertIn("available False",page)
        self.assertEqual(page.count(" 0%"),2)

    def test_multicurrency_precision(self):
        row=money(total="9999999999999999.000000000001",gift="0.000000000001",top="9999999999999999")
        self.values["deepseek"]=balance(money("USD"),row,money())
        rows=self.get()["sources"]["deepseek"]["data"]["balances"]
        self.assertEqual([x["currency"] for x in rows],["USD","CNY","CNY"])
        self.assertEqual(rows[1]["total_balance"],row["total_balance"])
        self.assertTrue(all(x["split_matches"] for x in rows))
        for bad in ("0.0000000000001","10000000000000000",True):
            self.assertEqual(balance(money(total=bad))["status"],"UNKNOWN")

    def test_unsupported_and_split(self):
        self.values["deepseek"]=balance(money("XYZ"),money(total="10"),money(total="invalid"))
        data=self.get(failed=True)["sources"]["deepseek"]["data"]
        self.assertEqual((data["unsupported_count"],data["invalid_count"]),(1,1))
        self.assertIs(data["balances"][0]["split_matches"],False)
        self.assertEqual(balance(money("EUR"))["status"],"UNKNOWN")

    def test_malformed_fields_and_stderr_never_echoed(self):
        self.values.update(antigravity=parse([bucket("unsafe\x1b[2J")]),
                           deepseek=balance(money(total=True)),codex=self.quota(-1))
        obj=self.get(failed=True)
        self.assertNotIn("unsafe",json.dumps(obj))
        self.assertNotIn(SENTINEL,json.dumps(obj))
        self.assertIsNone(obj["advice"]["below_reserve"])
        self.assertTrue(all(item["last_result"]!="SUCCESS" for item in obj["sources"].values()))

    def test_file_safety(self):
        self.get()
        path=self.files/"antigravity.json"
        path.chmod(0o644)
        link=self.files/"deepseek.json"
        link.unlink()
        link.symlink_to(path)
        items=self.get("--offline",failed=True)["sources"]
        for name in ("antigravity","deepseek"):
            self.assertEqual(items[name]["issue"],"CACHE_CORRUPT")
        self.assertTrue(items["codex"]["valid"])

    def test_duplicate_json_keys_and_extremes(self):
        self.get()
        path=self.files/"codex.json"
        raw=path.read_text()
        for text in (raw.replace('{"format"', '{"format":null,"format"'),raw.replace('"remaining_pct":18','"remaining_pct":NaN'),
                     'x'*(cache.LIMIT+1)):
            path.write_text(text)
            self.assertEqual(self.get(failed=True)["sources"]["codex"]["issue"],"CACHE_CORRUPT")
        self.assertEqual(len(self.calls),3)

    def test_clear_only_cache_and_privacy(self):
        self.get()
        self.assertEqual(self.files.stat().st_mode&0o777,0o700)
        for path in self.files.iterdir():
            self.assertEqual(path.stat().st_mode&0o777,0o600)
            for text in [SENTINEL,"a-weekly",str(self.home),"tokens","daily","api_key","reader","reviewer"]:
                self.assertNotIn(text,path.read_text())
        for folder in (self.state,self.files):
            (folder/"keep").write_text("safe")
        self.assertEqual(self.cli("--clear-cache")["cleared"],list(r.NAMES))
        self.assertEqual(self.cli("--clear-cache")["cleared"],[])
        for folder in (self.state,self.files):
            self.assertEqual((folder/"keep").read_text(),"safe")

    def test_demo_and_private_separation(self):
        self.path.write_text("bad")
        with patch.object(cache,"directory",side_effect=AssertionError), patch("shutil.which",side_effect=AssertionError):
            demo=self.cli("--demo")
            self.assertEqual(demo,self.cli("--demo"))
            self.assertTrue(demo["demo"])
            self.cli("--demo","--allow-network",code=2)
        self.assertFalse(self.state.exists())

    def test_demo_snapshot_and_width(self):
        for scene in ("normal","low","partial","history","empty"):
            obj=r.demo(scene)
            page=terminal.render(obj,columns=80,stream=Mock(encoding="utf8",isatty=lambda:False))
            self.assertLessEqual(len(page.splitlines()),22)
            self.assertTrue(all(terminal.width(line)<=80 for line in page.splitlines()))
            self.assertNotIn("\033",page)
            self.assertEqual(page,terminal.render(json.loads(json.dumps(obj)),columns=80,
                                                  stream=Mock(encoding="utf8",isatty=lambda:False)))

    def test_color_and_narrow_long_names(self):
        obj=r.demo("low")
        obj["routes"]["x"*90]="y"*88
        stream=Mock(encoding="utf-8",isatty=lambda:True)
        text=terminal.render(obj,stream=stream)
        self.assertIn("\033[31m",text)
        self.assertIn("\033[33m",text)
        with patch.dict(os.environ,NO_COLOR=""):
            for cols in (20,40,60,80,120):
                page=terminal.render(obj,columns=cols,stream=stream,verbose=True)
                self.assertNotIn("\033",page)
                self.assertTrue(all(terminal.width(line)<=cols for line in page.splitlines()))
            self.assertTrue(terminal.render(obj,ascii_only=True,stream=stream).isascii())
            stream.encoding="ascii"
            self.assertTrue(terminal.render(obj,stream=stream).isascii())

    def test_config_schema(self):
        raw=self.path.read_text()
        for option in ("ttl_seconds = 0","ttl_seconds = true","ttl_seconds = 86401",
                       'auto_refresh=["codex"]','auto_refresh=["other"]',
                       'contexts={codex="bad value"}','unknown = "x"'):
            self.path.write_text(raw+"\n[resources]\n"+option)
            with self.assertRaises(DispatchError):
                d.load_config(self.path)
        self.path.write_text(raw+'\n[resources]\nauto_refresh=["codex"]\ncontexts={codex="v1"}')
        self.assertEqual(d.load_config(self.path)["resources"]["auto_refresh"],["codex"])

    def test_antigravity_offset_reset(self):
        self.values["antigravity"]=parse([bucket(reset_time="2030-01-10T08:00:09+08:00")])
        obj=self.get()
        w,=r.windows(obj["sources"]["antigravity"]["data"])
        self.assertEqual(w["reset_in_seconds"],9)
        self.assertEqual(w["reset"],"2030-01-10T00:00:09+00:00")
        self.now+=timedelta(seconds=10)
        self.assertEqual(self.get("--offline")["sources"]["antigravity"]["freshness"],"RESET")
        self.get()
        self.assertEqual(self.calls,list(r.NAMES)+["antigravity"])

    def test_malformed_new_data_keeps_previous(self):
        self.get()
        self.values["deepseek"]["balances"][0]["total_balance"]=True
        obj=self.get("--refresh","deepseek",failed=True)
        self.assertEqual(obj["sources"]["deepseek"]["last_error"],"INVALID_REPLY")
        self.assertEqual(obj["sources"]["deepseek"]["data"]["balances"][0]["total_balance"],"0.30")

    def test_summary_cache_terminal_consistency(self):
        self.get()
        obj=self.get("--offline")
        page=terminal.render(obj,verbose=True)
        for name in r.NAMES:
            item=obj["sources"][name]
            row=json.loads((self.files/(name+".json")).read_bytes())
            self.assertEqual(item["last_success"],row["success"])
            self.assertIn(row["success"],page)
            self.assertEqual(item["origin"],"CACHE")
        self.assertEqual(obj["account"]["windows"][0]["remaining_pct"],18)
        for value in ("18%","10%","CNY 0.30","granted 0.1","topped up 0.2"):
            self.assertIn(value,page)

    def test_persistent_cli_and_disable(self):
        raw=self.path.read_text()
        enabled=raw+'\n[resources]\nauto_refresh=["codex"]\ncontexts={codex="one"}'
        self.path.write_text(enabled)
        self.cli("--offline")
        self.assertFalse((self.home/"trace").exists())
        self.assertEqual(self.cli()["sources"]["codex"]["origin"],"LIVE")
        self.assertEqual(self.cli()["sources"]["codex"]["origin"],"CACHE")
        self.path.write_text(enabled.replace('auto_refresh=["codex"]','auto_refresh=[]'))
        self.cli("--refresh","codex",code=2)
        self.assertEqual((self.home/"trace").read_text().count("account/usage/read"),1)

    def test_no_overlap_or_secret_after_io_failure(self):
        self.get()
        with patch("os.replace",side_effect=PermissionError(SENTINEL)):
            obj=self.get("--refresh","codex",failed=True)
        self.assertEqual(obj["sources"]["codex"]["issue"],"CACHE_IO_ERROR")
        self.assertNotIn(SENTINEL,json.dumps(obj))
        self.assertTrue(self.get("--offline")["sources"]["codex"]["valid"])
        self.assertFalse(list(self.files.glob(".snapshot-*")))

    def test_split_advisories_decimal(self):
        self.cfg["quota_policy"]["groups"]["execution"]["min_reserve_cny"]=1
        args=d.parser().parse_args(["usage","--provider","deepseek","--allow-network"])
        rows=[money("USD"),money(total="0.999999999999"),money(total="1.000000000001")]
        with patch.dict(os.environ,DEEPSEEK_API_KEY="synthetic"), patch.object(
                d,"_balance_open",return_value=http(*rows)):
            val=d.usage(args,self.cfg)
        self.assertEqual([x["below_min_reserve"] for x in val["advisories"]],[None,True,False])
        self.assertEqual(val["balance"]["currency"],"USD")

    def test_cancel_stops_later_sources(self):
        with patch.object(d,"usage",return_value=dict(status="BLOCKED",error_type="CANCELED")) as query:
            self.assertEqual(self.cli("--refresh","all","--allow-network",code=2)["execution_status"],"CANCELED")
            self.assertEqual(query.call_count,1)
        self.assertFalse(list(self.files.glob("*.json")))

    def test_permission_failure_is_local(self):
        def query(name,*args):
            if name=="antigravity":
                raise PermissionError(SENTINEL)
            return self.query(name,*args)
        obj=self.get(query=query,failed=True)
        self.assertEqual(obj["sources"]["antigravity"]["last_error"],"PERMISSION_DENIED")
        self.assertEqual(self.calls,["codex","deepseek"])
        self.assertNotIn(SENTINEL,json.dumps(obj))

    def test_real_legacy_shape_and_cache_owner(self):
        self.path.write_text(self.path.read_text().split("# Optional status settings.")[0])
        self.assertEqual(self.cli()["sources"]["codex"]["authorization"],"NONE")
        self.assertFalse(self.state.exists())
        self.state.mkdir(mode=0o700)
        private=self.home/"private"
        private.mkdir(mode=0o700)
        self.files.symlink_to(private,target_is_directory=True)
        self.assertEqual(self.cli("--refresh","codex","--allow-network",code=2)["error_type"],
                         "INVALID_RESOURCE_CACHE")
        self.assertFalse(list(private.iterdir()))
        self.assertFalse((self.home/"trace").exists())

    def test_other_policy_claims_are_not_evidence(self):
        policy=self.cfg["quota_policy"]["groups"]
        policy["more"]=dict(policy["review"])
        q=self.values["antigravity"]
        advice=d.quota_advisory(self.cfg,"antigravity",q["quota_remaining"])
        self.assertTrue(all(g["below_reserve"] is None for g in advice["groups"].values()))
        w,=r.windows(self.get()["sources"]["antigravity"]["data"])
        self.assertEqual(w["binding"],"AMBIGUOUS")
        self.assertIsNone(w["reserve_pct"])

    def test_once_requires_scope_before_config_or_state(self):
        with self.assertRaises(DispatchError) as caught:
            self.get("--refresh","--allow-network")
        self.assertEqual(caught.exception.code,"REFRESH_SCOPE_REQUIRED")
        self.assertEqual(self.calls,[])
        with patch.object(d,"load_config",side_effect=AssertionError), patch.object(
                cache,"directory",side_effect=AssertionError), patch.object(d,"usage",side_effect=AssertionError):
            obj=self.cli("--allow-network","--refresh",code=2)
        self.assertEqual(obj["error_type"],"REFRESH_SCOPE_REQUIRED")
        self.assertIn("--refresh all --allow-network",obj["hint"])
        self.assertFalse(self.state.exists())

    def test_process_refresh_grammar(self):
        # Only the fake Codex is configured. A malformed grant must never reach it.
        with self.path.open("a") as f:
            f.write('\n[resources]\nauto_refresh=["codex"]\ncontexts={codex="one"}\n')
        prefix=[sys.executable,"-B",*(["-O"] if sys.flags.optimize else []),"-m","starcrossing",
                "--config",str(self.path),"--state-dir",str(self.state),"status","--json"]
        def run(*args,code):
            result=subprocess.run([*prefix,*args],cwd=TEMPLATE.parents[1],capture_output=True,timeout=10)
            self.assertEqual(result.returncode,code)
            return result.stdout
        for flags in [("--offline","--refresh","all","--allow-network"),
                      ("--refresh","--refresh","codex","--allow-network"),
                      ("--refresh","codex","--refresh","all","--allow-network"),
                      ("--observe-codex","--refresh","all","--allow-network")]:
            run(*flags,code=2)
        obj=json.loads(run("--refresh","--allow-network",code=2))
        self.assertEqual(obj["error_type"],"REFRESH_SCOPE_REQUIRED")
        trace=self.home/"trace"
        self.assertFalse(trace.exists())
        self.assertFalse(self.state.exists())
        for n,flags in enumerate([("--refresh",),("--refresh","all"),("--refresh","codex","--allow-network"),
                                  ("--observe-codex","--allow-network")],1):
            obj=json.loads(run(*flags,code=0))
            self.assertEqual([k for k,v in obj["sources"].items() if v["origin"]=="LIVE"],["codex"])
            self.assertEqual(trace.read_text().count("account/rateLimits/read"),n)

    def test_explicit_all_and_named_scope(self):
        self.cfg["resources"]["auto_refresh"]=["codex"]
        for name in r.NAMES:
            self.get("--refresh",name,"--allow-network")
        self.assertEqual(self.calls,list(r.NAMES))
        self.get("--refresh","all","--allow-network")
        self.assertEqual(self.calls,list(r.NAMES)*2)
        self.cfg["resources"]["auto_refresh"]=[]
        self.get("--refresh","all",failed=True)
        self.get("--refresh",failed=True)
        self.assertEqual(len(self.calls),6)

    def pair(self,second):
        stamp=CLOCK+timedelta(seconds=second)
        self.values["codex"]=self.quota(resetsAt=int(stamp.timestamp()))
        self.values["antigravity"]=parse([bucket(reset_time=stamp.isoformat())])

    def check_reset_pair(self,obj):
        for name in ("codex","antigravity"):
            item=obj["sources"][name]
            self.assertEqual(item["freshness"],"RESET")
            self.assertFalse(item["valid"] or item["complete"])
            self.assertTrue(all(w["level"]=="UNKNOWN" for w in r.windows(item["data"])))
        self.assertIsNone(obj["advice"]["below_reserve"])

    def test_expired_on_arrival_retry_boundary(self):
        self.pair(-1)
        for t in (0,1,2,299):
            self.now=CLOCK+timedelta(seconds=t)
            self.check_reset_pair(self.get())
            self.assertEqual(self.calls,list(r.NAMES))
        for t in (300,301,599):
            self.now=CLOCK+timedelta(seconds=t)
            self.check_reset_pair(self.get())
            self.assertEqual(self.calls,list(r.NAMES)*2)
        self.pair(700)
        self.now=CLOCK+timedelta(seconds=600)
        data=self.get()
        self.assertTrue(data["advice"]["below_reserve"])
        self.assertTrue(all(v["valid"] for v in data["sources"].values()))
        self.assertEqual(self.calls,list(r.NAMES)*3)

    def test_cross_then_expired_then_force_recovery(self):
        self.pair(5)
        self.get()
        self.now+=timedelta(seconds=5)
        self.check_reset_pair(self.get("--offline"))
        self.check_reset_pair(self.get())
        self.assertEqual(self.calls,list(r.NAMES)+["codex","antigravity"])
        self.now+=timedelta(seconds=1)
        self.pair(9)
        self.check_reset_pair(self.get())
        self.assertEqual(len(self.calls),5)
        obj=self.get("--refresh","codex","--allow-network")
        self.assertTrue(obj["sources"]["codex"]["valid"])
        self.assertFalse(obj["sources"]["antigravity"]["valid"])
        self.get("--refresh","antigravity")
        self.assertEqual(self.calls[-2:],["codex","antigravity"])
        self.now+=timedelta(seconds=3)
        self.pair(100)
        self.assertTrue(self.get()["advice"]["below_reserve"])
        self.assertEqual(len(self.calls),9)

    def test_backoff_is_per_source_and_from_last_attempt(self):
        self.pair(-1)
        self.get()
        self.now+=timedelta(seconds=10)
        self.values["antigravity"]=dict(error_type="TIMEOUT")
        self.check_reset_pair(self.get("--refresh","antigravity",failed=True))
        self.pair(700)
        self.now=CLOCK+timedelta(seconds=300)
        obj=self.get()
        self.assertEqual(self.calls,list(r.NAMES)+["antigravity","codex","deepseek"])
        self.assertEqual(obj["sources"]["antigravity"]["last_error"],"TIMEOUT")
        self.now+=timedelta(seconds=10)
        self.assertTrue(self.get()["sources"]["antigravity"]["valid"])
        self.assertEqual(self.calls.count("antigravity"),3)

    def test_reset_clock_skew_and_slow_response(self):
        self.pair(1)
        def slow(name,*args):
            if name=="codex":
                self.now+=timedelta(seconds=2)
            return self.query(name,*args)
        self.check_reset_pair(self.get(query=slow))
        self.now=CLOCK-timedelta(seconds=1)
        self.assertTrue(all(s["freshness"]=="CLOCK_SKEW" for s in self.get()["sources"].values()))
        self.now=CLOCK+timedelta(seconds=299)
        self.check_reset_pair(self.get())
        self.assertEqual(len(self.calls),3)
        self.now+=timedelta(seconds=1)
        self.check_reset_pair(self.get())
        self.assertEqual(self.calls,list(r.NAMES)+["codex"])

    def test_unavailable_balance_renderings_and_json(self):
        self.values["deepseek"]=balance(money(total="12.00",gift=0,top=12),money("USD",0,0,0),
                                        money(total="0.01",gift=0,top="0.01"))
        obj=self.get()
        item=json.loads(json.dumps(obj))["sources"]["deepseek"]
        self.assertTrue(item["valid"])
        self.assertFalse(item["data"]["is_available"])
        with patch.dict(os.environ,NO_COLOR="1"):
            for verbose in (True,False):
                for ascii_only in (True,False):
                    page=terminal.render(obj,columns=80,ascii_only=ascii_only,verbose=verbose,
                                         stream=Mock(encoding="utf8",isatty=lambda:True))
                    self.assertNotIn("\033",page)
                    for value in ("CNY 12.00","USD 0","CNY 0.01"):
                        self.assertIn(value+"  UNAVAILABLE",page)
            self.assertIn("available False",terminal.render(obj,verbose=True))

    def test_unavailable_history_and_recovery(self):
        self.get()
        self.values["deepseek"]=dict(error_type="TIMEOUT")
        obj=self.get("--refresh","deepseek",failed=True)
        self.assertIn("WAS UNAVAILABLE",terminal.render(obj))
        self.now+=timedelta(seconds=300)
        self.assertIn("WAS UNAVAILABLE",terminal.render(self.get("--offline"),ascii_only=True))
        self.values["deepseek"]=dict(balance(money()),is_available=True)
        self.assertNotIn("UNAVAILABLE",terminal.render(self.get()))
