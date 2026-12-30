"""Offline end-to-end checks shared by source and installed CLI tests."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

SENTINEL = "PRIVATE_SYNTHETIC_MARKER"


def check(ok):
    if not ok:
        raise AssertionError("unexpected offline contract")


def invoke(prefix, home, *args, code=0, extra=None):
    env=dict(PATH="/usr/bin:/bin", HOME=str(home),LANG="C.UTF-8",PYTHONDONTWRITEBYTECODE="1",
             OPENAI_API_KEY=SENTINEL)
    env.update(extra or {})
    r=subprocess.run([*prefix,*args],cwd=home,env=env,capture_output=True,text=True,timeout=40)
    check(r.returncode==code and r.stderr=="")
    return json.loads(r.stdout)


def program(path,body):
    path.write_text(f"#!{sys.executable} -I\nimport os,sys,json\n"+body)
    path.chmod(0o700)


def observer(path,trace,mode="normal"):
    template="""
if sys.argv[1:] != ["app-server"] or "OPENAI_API_KEY" in os.environ:
    sys.exit(8)
if os.environ.get("STARCROSSING_DEPTH")!="1":sys.exit(9)
for expected in ("initialize","initialized","account/rateLimits/read","account/usage/read"):
    request=json.loads(input())
    if request["method"]!=expected:sys.exit(10)
    with open(TRACE,"a") as f:f.write(expected+"\\n")
    if expected=="initialized":continue
    reply={"id":request["id"],"result":{}}
    if expected=="account/rateLimits/read":
        if MODE=="bad":print("PRIVATE_SYNTHETIC_MARKER",flush=True);sys.exit()
        if MODE=="oversize":print("x"*4300000,flush=True);sys.exit()
        if MODE=="mismatch":reply["id"]=0
        pool={"primary":{"usedPercent":82,"windowDurationMins":10080}}
        reply["result"]={"rateLimits":pool,"rateLimitsByLimitId":{"PRIVATE_SYNTHETIC_MARKER":pool}}
        if MODE=="noquota":reply={"id":request["id"],"error":{"message":"PRIVATE_SYNTHETIC_MARKER"}}
    if expected=="account/usage/read":
        reply["result"]={"dailyUsageBuckets":[{"startDate":"2026-12-21","tokens":648000}]}
        if MODE=="nodaily":reply={"id":request["id"],"error":{"message":"PRIVATE_SYNTHETIC_MARKER"}}
    print(json.dumps({"method":"notice","params":{"name":"PRIVATE_SYNTHETIC_MARKER"}}),flush=True)
    print(json.dumps(reply),flush=True)
if sys.stdin.read():sys.exit(11)
"""
    program(path,template.replace("TRACE",repr(str(trace))).replace("MODE",repr(mode)))


def fake_config(home,template):
    cli=home/"codex"
    fake=home/"synthetic-reader"
    raw=template.replace('id = "replace-reader"','id = "synthetic-reader"')
    raw=raw.replace('executable = "codex"','executable = '+json.dumps(str(fake)),1)
    spec=tomllib.loads(raw)["models"]["reader"]
    del spec["verification"]
    encoded="starcrossing/codex/v2:"+json.dumps(spec,sort_keys=True,separators=(",",":"))
    stamp="sha256:"+hashlib.sha256(encoded.encode()).hexdigest()
    first,rest=raw.split("[models.reader]")
    raw=first+"[models.reader]"+rest.replace("UNVERIFIED",stamp,1)
    raw+='\n[observers.codex]\nexecutable = '+json.dumps(str(cli))+'\nreserve_weekly = 0.25\n'
    raw+='\n[projects]\nversion = 3\nroots = [{code="A",path='+json.dumps(str(home))+'}]\n'
    cfg=home/"local.toml"
    cfg.write_text(raw)
    observer(cli,home/"trace")
    program(fake,'''if not sys.stdin.read():sys.exit(7)
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"PRIVATE_SYNTHETIC_MARKER"}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":25,"output_tokens":200,"total_tokens":300}}))''')
    return cfg


def verify_html(html,snapshot):
    raw=html.read_text()
    data=re.search(r'<script type="application/json" id="snapshot">(.*?)</script>',raw,re.S)
    check(bool(data) and json.loads(data[1])==snapshot)
    check(SENTINEL not in raw and str(html.parent) not in raw and html.stat().st_mode & 0o777==0o600)


def flow(prefix,template):
    with tempfile.TemporaryDirectory() as tmp:
        home=Path(tmp)
        cfg=fake_config(home,template)
        args=[*prefix,"--config",cfg]
        trace=home/"trace"
        state=home/".local/state/starcrossing"
        status=invoke(args,home,"status","--json")
        check(not trace.exists() and not state.exists() and status["targets"]["reader"]["verification"]=="CONFIRMED")
        quota=invoke(args,home,"usage","--provider","openai","--allow-network")
        check(len(quota["windows"])==1 and quota["daily"]["tokens"]==648000)
        check(SENTINEL not in json.dumps(quota))
        check(trace.read_text().splitlines()==["initialize","initialized","account/rateLimits/read","account/usage/read"])
        zero=invoke(args,home,"report","--observe-codex","--allow-network","--json")
        check(zero["dispatch"]["records"]==0 and zero["account"]["windows"][0]["remaining_pct"]==18)
        check(zero["advice"]["below_reserve"] is True)
        run=["run","--json","--route","research","--prompt",SENTINEL]
        check(invoke(args,home,*run,"--dry-run")["invoked"] is False)
        check(not list(state.glob("*.json")))
        check(invoke(args,home,*run,"--allow-live")["invoked"] is True)
        program(home/"synthetic-reader","sys.stdin.read()\nsys.exit(4)\n")
        check(invoke(args,home,*run,"--allow-live",code=2)["execution_status"]=="FAILED")
        check(invoke(args,home,*run,code=2)["error_type"]=="LIVE_NOT_AUTHORIZED")
        original={p:p.read_bytes() for p in state.glob("*.json")}
        check(len(original)==3)
        html=home/"out.html"
        snap=invoke(args,home,"report","--period","7d","--json","--html",html)
        verify_html(html,snap)
        d=snap["dispatch"]
        check(d["records"]==3 and d["success"]==1 and d["not_started"]==1)
        check(d["mapping"]["version"]==3 and d["projects"]["A"]["attempts"]==2)
        check(d["projects"]["A"]["tokens"]["total"]==300 and d["all"]["eligible"]==0)
        check(snap["controller"]["state"]=="NOT_CONNECTED" and snap["account"]["status"]=="NOT_QUERIED")
        check("synthetic-reader" not in html.read_text())
        check(all(p.read_bytes()==b for p,b in original.items()))
        demo=home/"demo.html"
        cfg.write_text("invalid user settings")
        snap=invoke(args,home,"report","--demo","--json","--html",demo)
        verify_html(demo,snap)
        check(snap["demo"] and snap["dispatch"]["records"]==61)
        check(snap["controller"]["all"]["eligible"]==54)
