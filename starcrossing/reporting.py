"""One aggregate snapshot for all presentations. No account or history discovery here."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import shutil
from statistics import median

from . import observations
from .config import verification_status
from .metrics import ZONE, UNKNOWN, aggregate, mapping, percent, period

ASSETS = Path(__file__).with_name("assets")


def target(model, discover=True):
    return dict(adapter=model["adapter"],verification=verification_status(model),
                found=bool(shutil.which(model["executable"])) if discover and "executable" in model else None,
                paid=model["paid"], readonly=model["readonly"], write=model["write"])


def manual(config, discover=True):
    base = config["routes"].get("light")
    other = config["route_profiles"].get("conserve",{}).get("routes",{}).get("light")
    if not base or not other:
        return ["NO_CONSERVE_ROUTE"]
    model = config["models"][other]
    info = target(model, discover)
    warnings = []
    if info["verification"] != "CONFIRMED" or model["id"].startswith("replace-"):
        warnings.append("NOT_CONFIRMED")
    if not info["found"]:
        warnings.append("CLI_UNAVAILABLE")
    if info["paid"]:
        warnings.append("PAID_CONSENT_REQUIRED")
    if not info["readonly"]:
        warnings.append("READ_NOT_CONFIRMED")
    if info["adapter"] == "antigravity":
        warnings.append("ARGV_CONSENT_REQUIRED")
    groups = config["quota_policy"].get("groups",{}).values()
    same = base==other or any({base,other} <= set(g["models"]) for g in groups)
    warnings.append("SAME_GROUP" if same else "POOL_RELATION_UNKNOWN")
    return warnings


def status(config, routes, account, discover=True):
    spec = config.get("observers",{}).get("codex",{})
    profiles = config["route_profiles"]
    return dict(format="starcrossing.status.v1", targets={k:target(v, discover) for k,v in config["models"].items()},
                routes=routes, advice=advice(account), conserve=profiles.get("conserve",{}).get("routes",{}),
                warnings=manual(config, discover),account=account,
                observers={"codex":dict(configured=bool(spec),
                                         found=bool(spec and shutil.which(spec["executable"])) if discover else None),
                           "antigravity":dict(found=bool(shutil.which(config.get("observers",{}).get("antigravity",{}).get("executable","agy"))) if discover else None),
                           "deepseek":dict(credential="NOT_CHECKED")},
                next_step="先用 --dry-run 核对选定的路由。不会自动换模型。")


def dispatch_stats(rows, spec, bounds, demo=False, skipped=0):
    codes, info = mapping(spec)
    if demo:
        info = dict(version=None,method="synthetic_without_directory",unresolved=0,conflicts=0)
    attempts, lengths = [], []
    models = defaultdict(list)
    outcomes, errors, dates, routes = Counter(),Counter(),Counter(),Counter()
    excluded = dict(unreadable=skipped,invalid=0,outside=0,preview=0)
    safe_errors = {"PAID_NOT_AUTHORIZED","UNVERIFIED_MODEL","INCOMPLETE_RESPONSE","TOOL_FAILED",
                   "TIMEOUT","CLI_EXIT_NONZERO","PERMISSION_DENIED","MODEL_MISMATCH","MODEL_CONFLICT",
                   "QUOTA_EXCEEDED","LIVE_NOT_AUTHORIZED","CLI_REPORTED_FAILURE","AUTH_FAILED"}
    start,end = bounds
    for r in rows:
        try:
            t = datetime.fromisoformat(r["start_time"])
            if not t.tzinfo or type(r["invoked"]) is not bool or r["duration_seconds"] < 0:
                raise ValueError
            if not demo and type(r.get("dry_run")) is not bool:
                raise ValueError
            if r.get("dry_run"):
                excluded["preview"] += 1
                continue
            if not start <= t < end:
                excluded["outside"] += 1
                continue
        except (ValueError,OverflowError,TypeError,KeyError):
            excluded["invalid"] += 1
            continue
        if r.get("error_type"):
            errors[r["error_type"] if r["error_type"] in safe_errors else "OTHER"] += 1
        if not r["invoked"]:
            outcomes["NOT_STARTED"] += 1
            continue
        status = r["execution_status"]
        outcomes[status if status in ("SUCCESS","PARTIAL","BLOCKED","TIMEOUT","CANCELED","FAILED") else "OTHER"] += 1
        row = dict(project=codes.get(r.get("workspace_hash"),UNKNOWN),usage=r.get("usage"))
        attempts.append(row)
        # Production reports use ordinal labels. Never export caller-supplied model IDs.
        label = r.get("requested_model")
        models[label].append(status=="SUCCESS")
        lengths.append(r["duration_seconds"])
        dates[t.astimezone(start.tzinfo).date().isoformat()] += 1
        if demo:
            routes[(label,r.get("route"))] += 1
    lengths.sort()
    n = len(attempts)
    stats = aggregate(attempts)
    breakdown = []
    for i,(label,flags) in enumerate(models.items(),1):
        breakdown.append(dict(target=label if demo else f"T{i}",attempts=len(flags),success=sum(flags),
                              share_pct=percent(len(flags),n)))
    stats.update(mapping=info, excluded=excluded, records=n+outcomes["NOT_STARTED"],
                 not_started=outcomes["NOT_STARTED"], success=outcomes["SUCCESS"],
                 success_pct=percent(outcomes["SUCCESS"],n),outcomes=dict(outcomes),errors=dict(errors),
                 duration_seconds=dict(mean=round(sum(lengths)/n,2),median=round(median(lengths),2),
                                       p90=round(lengths[math.ceil(.9*n)-1],2)) if n else None,
                 models=breakdown,days=dict(sorted(dates.items())),task_acceptance=None,
                 weighting="unverified_identity",account_scope="unknown")
    return stats,routes


def advice(account):
    reserve = account.get("reserve_weekly_pct")
    windows = account.get("windows", [])
    weekly = [w for w in windows if w["minutes"] == 10080]

    def check(reason, window=None):
        return dict(weekly=window, below_reserve=None, action="CHECK_SCOPE", reason=reason)

    # A daily read can fail independently. Inspect quota coverage, not overall success.
    if not windows:
        return check("NO_WINDOWS")
    if any(w["minutes"] is None for w in windows):
        return check("UNKNOWN_DURATION")
    if any(w["remaining_pct"] is None for w in windows):
        return check("INCOMPLETE_POOLS")
    if len(weekly) != 1:
        return check("MULTIPLE_WEEKS" if weekly else "NO_WEEK")
    window = weekly[0]
    state = window["reset_state"]
    if state not in ("UNKNOWN", "FUTURE"):
        return check("RESET_" + state)
    if account.get("window_state") != "AVAILABLE":
        return check("INCOMPLETE_POOLS")
    if reserve is None:
        return check("NO_RESERVE", window)
    low = window["remaining_pct"] < reserve
    return dict(weekly=window, below_reserve=low, action="REVIEW_LIGHT" if low else "KEEP_MANUAL",
                reason="BELOW_RESERVE" if low else "AT_OR_ABOVE_RESERVE")


def build(rows, config, account, *, monday=None, now=None, skipped=0):
    now = now or datetime.now(timezone.utc)
    bounds = period(monday,now)
    stats,_ = dispatch_stats(rows,config.get("projects",{}),bounds,skipped=skipped)
    return snapshot(now,bounds,account,stats,aggregate(None),manual(config))


def snapshot(now,bounds,account,stats,controller,warnings,demo=False):
    return dict(format="starcrossing.report.v1",demo=demo,generated=now.isoformat(),
                period=dict(timezone=ZONE,start=bounds[0].isoformat(),end_exclusive=bounds[1].isoformat(),
                            dispatch_time="start_time",controller_time="observed_request_end"),
                account=account,controller=controller,dispatch=stats,advice=advice(account),
                warnings=warnings,project_subscription=None,subscription_reason="NO_PROJECT_METER",
                assumptions=dict(weight_basis="synthetic_inclusive" if demo else "unverified",
                                 dispatch_input_cache="unknown",auto_switch=False))


def demo(now=None):
    data = json.loads((ASSETS/"sample.json").read_bytes())
    bounds = period(data["start"][:10],now or datetime.now(timezone.utc))
    a = data["account_sample"]
    reset = datetime.fromisoformat(a["reset"]) if a.get("reset") else None
    w = dict(usedPercent=100-a["codex_remaining_week_pct"],windowDurationMins=10080,
             resetsAt=int(reset.timestamp()) if reset else None)
    days = [dict(startDate=(bounds[0].date()+timedelta(days=i)).isoformat(),tokens=v)
            for i,v in enumerate(a["daily_tokens_from_start"])]
    account = observations.snapshot({"rateLimits":{"primary":w}},{"dailyUsageBuckets":days},
                                    threshold=a["weekly_threshold_pct"],observed=a["observed"])
    account["daily"]["timezone"] = data["zone"]
    account["pools"] = data["pools"]
    ctl = data["controller_sample"]
    rates = dict(unit="points_per_million",version="simulation-v1",
                 prices={(k,"standard"):v for k,v in ctl["demo_rates"].items()})
    reqs = [dict(project=r["project"],reported_model=r["model"],speed=r["speed"],
                 inclusive=ctl["input_includes_cached"],usage=r["usage"]) for r in ctl["requests"]]
    stats,per_route = dispatch_stats(data["dispatch_sample"],{},bounds,demo=True)
    result = snapshot(now or datetime.now(timezone.utc),bounds,account,stats,aggregate(reqs,rates),
                      ["SIMULATION_ONLY"],demo=True)
    result["rates"] = dict(unit=rates["unit"],version=rates["version"],speed="standard",
                           order=ctl["rate_per_million"],models=ctl["demo_rates"])
    result["alternate"] = aggregate([dict(r,reported_model="demo-alternate") if r["project"]=="B" else r
                                     for r in reqs],rates)
    move = data["move"]
    source, dest = move["source"],move["target"]
    freq = {m["target"]:m["attempts"] for m in stats["models"]}
    result["shift"] = dict(**move, scenarios=[
        dict(move=n,source_count=freq[source]-n,target_count=freq[dest]+n,
             source_pct=percent(freq[source]-n,stats["all"]["attempts"]),
             target_pct=percent(freq[dest]+n,stats["all"]["attempts"]))
        for n in range(per_route[source,move["route"]]+1)])
    return result
