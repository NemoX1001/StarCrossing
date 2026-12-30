"""One status operation. No polling, no inference, no credential discovery."""
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from . import compat, reporting, resource_cache as cache
from .adapters import DispatchError

NAMES = cache.NAMES
ERRORS = set("""
AUTH_FAILED BALANCE_QUERY_FAILED BLOCKED CAPTURE_FAILED CLI_EXIT_NONZERO
CLI_REPORTED_FAILURE DISPATCH_BUSY ELIGIBILITY_FAILED FAILED FILE_OR_CLI_NOT_FOUND
INCOMPLETE_BALANCES INVALID_REPLY LOCAL_IO_OR_DATA_ERROR NETWORK_NOT_AUTHORIZED
NO_API_KEY OBSERVER_NOT_CONFIGURED OUTPUT_LIMIT PERMISSION_DENIED QUOTA_EXCEEDED
RECURSION_BLOCKED REDIRECT_BLOCKED TIMEOUT UNKNOWN_SCHEMA UNSUPPORTED_SCHEMA
CLI_IO_ERROR EARLY_EXIT RPC_ERROR UNEXPECTED_REPLY INITIALIZATION_REJECTED
UNSAFE_LOCK UNSAFE_STATE_DIR INCOMPLETE_RESPONSE RESOURCE_REFRESH_BUSY
INVALID_RESOURCE_CACHE CACHE_IO_ERROR CACHE_CORRUPT
""".split())


def utcnow():
    return datetime.now(timezone.utc)


def error_code(value):
    return value if isinstance(value, str) and value in ERRORS else "INCOMPLETE_RESPONSE"


def period(identifier):
    if identifier.endswith("-weekly"):
        return "weekly"
    if identifier.endswith("-5h"):
        return "5h"
    return None


def antigravity_groups(groups, policy):
    """Discard external labels. Keep local ordinals, equality and explicit rules."""
    counts = Counter(b["id"] for g in groups for b in g["buckets"])
    ids, bindings = {}, {}
    for i, rule in enumerate(policy.values()):
        if rule.get("usage_provider") == "antigravity":
            for identifier in rule.get("buckets", ()):
                bindings.setdefault(identifier, []).append(i)
    result = []
    for index, group in enumerate(groups, 1):
        windows = []
        for b in group["buckets"]:
            identifier = b["id"]
            number = ids.setdefault(identifier, len(ids)+1)
            hint = period(identifier)
            matches = bindings.get(identifier, [])
            ambiguous = counts[identifier] > 1 or len(matches) > 1
            limit = None
            if not ambiguous and matches and hint:
                rule = list(policy.values())[matches[0]]
                value = rule.get("reserve_" + hint)
                if value is not None:
                    limit = float(Decimal(str(value)) * 100)
            stamp = b.get("reset_time")
            reset = cache.instant(stamp)
            windows.append(dict(bucket=number, duplicate=counts[identifier] > 1,
                                period_hint=hint, remaining_fraction=b["remaining_fraction"],
                                reset=reset.isoformat() if reset else None,
                                reset_state="KNOWN" if reset else "NO_ZONE" if stamp else "UNKNOWN",
                                reserve_pct=limit, rules=matches, ambiguous=ambiguous))
        result.append(dict(group=index, windows=windows))
    return result


def project(name, raw, cfg):
    if name == "codex":
        return dict(windows=[{k: w[k] for k in ("pool", "minutes", "remaining_pct", "reset", "reset_state")}
                             for w in raw["windows"]], window_state=raw["window_state"],
                    view=raw["view"], reserve_weekly_pct=raw.get("reserve_weekly_pct"))
    if name == "antigravity":
        policy = cfg.get("quota_policy", {}).get("groups", {})
        return dict(groups=antigravity_groups(raw["groups"], policy))
    return dict(balances=[dict(row) for row in raw["balances"]], is_available=raw["is_available"],
                unsupported_count=raw["unsupported_count"], invalid_count=raw["invalid_count"])


def valid_percent(x):
    return x is None or (type(x) in (int,float) and 0 <= x <= 100)


def safe_time(value):
    parsed = cache.instant(value)
    return parsed and parsed.isoformat() == value


def validate(name, data, cfg):
    """Check the complete projection before using a cached file for display."""
    ok = cache.ensure
    if name == "deepseek":
        ok(set(data) == {"is_available","balances","unsupported_count","invalid_count"})
        ok(type(data["is_available"]) is bool and type(data["balances"]) is list and data["balances"])
        for k in ("unsupported_count","invalid_count"):
            ok(type(data[k]) is int and data[k] >= 0)
        for row in data["balances"]:
            ok(set(row) == {"currency","total_balance","granted_balance","topped_up_balance"})
            ok(row["currency"] in ("CNY","USD"))
            for key in ("total_balance","granted_balance","topped_up_balance"):
                ok(re.fullmatch(r"[0-9]{1,16}(?:[.][0-9]{1,12})?", row[key]))
        return
    if name == "codex":
        ok(set(data) == {"windows","window_state","view","reserve_weekly_pct"})
        ok(data["view"] in ("map","compatibility") and data["window_state"] in ("AVAILABLE","PARTIAL"))
        ok(valid_percent(data["reserve_weekly_pct"]) and isinstance(data["windows"], list) and data["windows"])
        for w in data["windows"]:
            ok(set(w) == {"pool","minutes","remaining_pct","reset","reset_state"})
            ok(type(w["pool"]) is int and w["pool"] > 0)
            ok(w["minutes"] is None or type(w["minutes"]) is int and w["minutes"] > 0)
            ok(valid_percent(w["remaining_pct"]))
            ok(w["reset_state"] in ("UNKNOWN","FUTURE","INVALID","UNCOMPARABLE","EXPIRED"))
            ok(w["reset"] is None or safe_time(w["reset"]))
            ok((w["reset_state"] in ("UNKNOWN","INVALID")) == (w["reset"] is None))
        return
    ok(set(data) == {"groups"} and isinstance(data["groups"], list) and data["groups"])
    for i, g in enumerate(data["groups"], 1):
        ok(set(g) == {"group","windows"} and g["group"] == i and isinstance(g["windows"], list))
        for w in g["windows"]:
            ok(set(w) == {"bucket","duplicate","period_hint","remaining_fraction","reset",
                          "reset_state","reserve_pct","rules","ambiguous"})
            ok(type(w["bucket"]) is int and w["bucket"] > 0)
            ok(w["period_hint"] in ("weekly","5h",None))
            ok(type(w["duplicate"]) is bool and type(w["ambiguous"]) is bool)
            ok(type(w["remaining_fraction"]) in (int,float) and 0 <= w["remaining_fraction"] <= 1)
            ok(w["reset_state"] in ("KNOWN","NO_ZONE","UNKNOWN"))
            ok(w["reset"] is None or safe_time(w["reset"]))
            ok((w["reset_state"]=="KNOWN") == (w["reset"] is not None))
            ok(valid_percent(w["reserve_pct"]) and type(w["rules"]) is list)
            ok(all(type(k) is int and 0 <= k < len(cfg["quota_policy"].get("groups", {})) for k in w["rules"]))
            ok(not w["duplicate"] or w["ambiguous"])


def windows(data):
    yield from data.get("windows", [])
    for group in data.get("groups", []):
        yield from group["windows"]


def freshness(row, now, ttl):
    if not row:
        return "EMPTY", None
    last, observed = cache.instant(row["attempt"]), cache.instant(row.get("success"))
    if last > now or observed and (observed > now or row["result"] != "FAILED" and observed < last):
        return "CLOCK_SKEW", None
    if not observed:
        return "FAILED", None
    age = int((now - observed).total_seconds())
    for w in windows(row["data"]):
        if w["reset"] and cache.instant(w["reset"]) <= now:
            return "RESET", age
    if age >= ttl:
        return "STALE", age
    return ("HISTORY" if row["result"] == "FAILED" else "FRESH"), age


def level(left, limit, usable):
    if not usable or left is None:
        return "UNKNOWN"
    if limit is None:
        return "NEUTRAL"
    value, reserve = Decimal(str(left)), Decimal(str(limit))
    return "LOW" if value < reserve else "NEAR" if value <= reserve+5 else "OK"


def enrich(name, item, cfg, now):
    data = item["data"]
    if not data:
        return
    usable = item["freshness"] == "FRESH"
    if name == "codex":
        account = dict(data, observed=item["last_success"])
        advice = reporting.advice(account)
        for w in data["windows"]:
            w["reserve_pct"] = data["reserve_weekly_pct"] if w["minutes"] == 10080 else None
            w["level"] = level(w["remaining_pct"], w["reserve_pct"],
                               usable and (w["minutes"] != 10080 or advice["weekly"] is not None))
    elif name == "antigravity":
        rules = list(cfg.get("quota_policy",{}).get("groups",{}).values())
        for w in windows(data):
            w["remaining_pct"] = float(Decimal(str(w["remaining_fraction"]))*100)
            w["level"] = level(w["remaining_pct"], w["reserve_pct"],
                               usable and not w["ambiguous"] and w["reset_state"] != "NO_ZONE")
            w["configured_models"] = sorted({alias for k in w.pop("rules") for alias in rules[k]["models"]})
            w["binding"] = "AMBIGUOUS" if w["ambiguous"] else (
                "USER_CONFIG" if w["configured_models"] else "UNKNOWN")
    else:
        for balance in data["balances"]:
            balance["split_matches"] = Decimal(balance["total_balance"]) == (
                Decimal(balance["granted_balance"]) + Decimal(balance["topped_up_balance"]))
    for w in windows(data):
        reset = cache.instant(w["reset"])
        w["reset_in_seconds"] = None
        if reset and item["freshness"] != "CLOCK_SKEW":
            seconds = (reset-now).total_seconds()
            if seconds <= 0:
                w["reset_state"] = "EXPIRED"
            else:
                w["reset_in_seconds"] = int(seconds)


def present(name, row, now, ttl, origin, access, issue=None):
    fresh, age = freshness(row, now, ttl)
    row = row or {}
    return dict(provider=name, origin=origin, authorization=access, issue=issue,
                last_attempt=row.get("attempt"), last_success=row.get("success"),
                last_result=row.get("result","NEVER"), last_error=row.get("error"),
                freshness=fresh, age_seconds=age, ttl_seconds=ttl, data=row.get("data"))


def record(name, value, context, previous, cfg, started, finished):
    status = value.get("status")
    partial = status == "PARTIAL"
    relevant = (name == "codex" and value.get("windows")
                or name == "deepseek" and value.get("balances"))
    ok = status == "SUCCESS" or partial and relevant
    error = value.get("error_type") or next(iter(value.get("errors",{}).values()), status)
    made = dict(format=cache.FORMAT, provider=name, context=context, attempt=started.isoformat(),
                success=(previous or {}).get("success"), data=(previous or {}).get("data"),
                result=("PARTIAL" if partial else "SUCCESS") if ok else "FAILED",
                error=None if status=="SUCCESS" else error_code(error))
    if ok:
        snapshot = project(name, value, cfg)
        validate(name, snapshot, cfg)
        stamp = cache.instant(value.get("observed")) if name == "codex" else finished
        made.update(data=snapshot, success=(stamp or finished).isoformat())
    return made


def observe(name, args, cfg):
    from . import dispatch
    from types import SimpleNamespace
    request = SimpleNamespace(provider="openai" if name=="codex" else name,
                              state_dir=args.state_dir, allow_network=True)
    if name == "deepseek":
        with dispatch.execution_locks(args.state_dir):
            return dispatch.usage(request,cfg)
    return dispatch.usage(request,cfg)


def refresh(name, args, cfg, context, previous, start, now, query):
    """One provider operation. Keep transport failures separate from disk failures."""
    try:
        value = query(name, args, cfg)
    except DispatchError as exc:
        value = {"error_type": exc.code}
    except PermissionError:
        value = {"error_type": "PERMISSION_DENIED"}
    except FileNotFoundError:
        value = {"error_type": "FILE_OR_CLI_NOT_FOUND"}
    except (OSError, ValueError, OverflowError, TypeError, RecursionError):
        value = {"error_type": "LOCAL_IO_OR_DATA_ERROR"}
    if isinstance(value, dict) and value.get("error_type") == "CANCELED":
        # The CLI process wrapper already cleaned up its children. Stop the command.
        raise KeyboardInterrupt
    finished = now()
    try:
        row = record(name, value, context, previous, cfg, start, finished)
    except (DispatchError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        value = dict(error_type="INVALID_REPLY")
        row = record(name, value, context, previous, cfg, start, finished)
    return value, row


def check_scope(args):
    # True is the flag without an operand. Only a literal name grants one-shot access.
    if args.allow_network and args.refresh is True:
        raise DispatchError("REFRESH_SCOPE_REQUIRED")


def refresh_due(row, state, now, ttl):
    if state in ("CLOCK_SKEW", "FRESH"):
        return False
    if row is None:
        return True
    # A reset crossed after capture is immediately due. A new response that
    # was already expired at capture must stay invalid during the cooldown.
    expired_on_arrival = state == "RESET" and any(
        w["reset"] and cache.instant(w["reset"]) <= cache.instant(row["success"])
        for w in windows(row["data"]))
    if row["result"] == "FAILED" or expired_on_arrival:
        return (now - cache.instant(row["attempt"])).total_seconds() >= ttl
    return True


def collect(args, cfg, path, now, query):
    check_scope(args)
    opts = cfg.get("resources", {})
    ttl = opts.get("ttl_seconds", 300)
    auto = opts.get("auto_refresh", [])
    forced = "codex" if args.observe_codex else args.refresh
    if forced is True:
        forced = "all"  # Only persistent grants can reach this branch.
    permitted = set(auto)
    if args.allow_network and forced:
        permitted = set(NAMES if forced == "all" else [forced])
    selected = permitted if forced in (None, "all") else {forced} & permitted
    if args.offline:
        selected = set()
    result, live, failed = {}, None, bool(forced and not selected)
    if selected and compat.nested():
        raise DispatchError("RECURSION_BLOCKED")
    directory = cache.directory(args.state_dir, bool(selected))
    with cache.locked(directory) if selected else nullcontext():
        for name in NAMES:
            start = now()
            access = ("OFFLINE" if args.offline else "ONCE" if args.allow_network and name in selected
                      else "CONFIG" if name in auto else "NONE")
            wanted = name in selected
            configured = name != "codex" or name in cfg.get("observers",{})
            denied = (forced == name or forced == "all" and not selected) and not wanted
            issue = "NETWORK_NOT_AUTHORIZED" if denied else "NOT_CONFIGURED" if not configured else None
            if wanted and not configured and forced == name:
                failed = True
                live = dict(status="UNSUPPORTED", error_type="OBSERVER_NOT_CONFIGURED",
                            quota_remaining=None, cost=None)
            try:
                context = cache.context(name, cfg, path)
                previous = cache.load(directory, name)
                if previous and previous["context"] != context:
                    previous, issue = None, issue or "CONTEXT_CHANGED"
                if previous:
                    if previous["data"]:
                        validate(name,previous["data"],cfg)
                    cache.ensure(previous["error"] is None or previous["error"] in ERRORS)
                row = previous
                origin = "CACHE" if previous and previous["data"] else "NONE"
                state, _ = freshness(row, start, ttl)
                due = refresh_due(row, state, start, ttl)
                if wanted and configured and (forced or due):
                    value, row = refresh(name, args, cfg, context, previous, start, now, query)
                    if name == "codex":
                        live = value
                    issue = None
                    failed |= row["result"] != "SUCCESS"
                    origin = "LIVE" if row["result"] != "FAILED" else "CACHE" if row["data"] else "NONE"
                    try:
                        cache.store(directory,row)
                    except (DispatchError,OSError,ValueError):
                        failed, issue = True, "CACHE_IO_ERROR"
                result[name] = present(name,row,now(),ttl,origin,access,issue)
            except (DispatchError, OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RuntimeError):
                result[name] = present(name,None,start,ttl,"NONE",access,"CACHE_CORRUPT")
                failed = True
    return result, live, failed


def assemble(cfg, routes, sources, now, live=None, demo=False):
    # All renderers and comparisons share one instant, including after slow reads.
    for item in sources.values():
        if item["last_attempt"]:
            row = dict(attempt=item["last_attempt"], success=item["last_success"],
                       result=item["last_result"], data=item["data"])
            item["freshness"], item["age_seconds"] = freshness(row, now, item["ttl_seconds"])
    codex = sources["codex"]
    configured = "codex" in cfg.get("observers",{})
    account = {"status":"NOT_QUERIED" if configured else "NOT_CONFIGURED"}
    if live and "status" in live:
        account = live
    elif codex["data"]:
        account = dict(codex["data"], observed=codex["last_success"],
                       status=codex["last_result"] if codex["freshness"]=="FRESH" else "HISTORICAL",
                       errors={}, daily={"state":"NOT_CACHED","days":[],"tokens":None,"rejected":0,"timezone":None})
    obj = reporting.status(cfg,routes,account,discover=not demo)
    if (codex["data"] and codex["freshness"] != "FRESH"
            and obj["advice"]["reason"] != "RESET_EXPIRED" and not (live and not live.get("windows"))):
        obj["advice"] = dict(weekly=None,below_reserve=None,action="CHECK_SCOPE",reason="STALE_SNAPSHOT")
    for name, item in sources.items():
        item["valid"] = item["freshness"] == "FRESH"
        item["complete"] = item["valid"] and item["last_result"] == "SUCCESS"
        enrich(name,item,cfg,now)
    obj.update(verified_model_links=[], assignment=None, resource_format="starcrossing.resources.v1", sources=sources,
               as_of=now.isoformat(), demo=demo, automatic_routing=False)
    return obj


def status(args, cfg, routes, config_path, now=utcnow, query=observe):
    sources, live, failed = collect(args,cfg,config_path,now,query)
    return assemble(cfg,routes,sources,now(),live), failed


def demo(scene):
    """Fixed, synthetic inputs. Use the same projection and presentation as status."""
    from pathlib import Path
    from .config import load_config
    cfg = load_config(Path(__file__).with_name("default.toml"))
    cfg["observers"] = {"codex": {"reserve_weekly": .25}}
    cfg["quota_policy"]["groups"]["review"].update(
        buckets=["a-weekly","a-5h"], reserve_weekly=.25, reserve_5h=.2)
    now = datetime(2030, 1, 7, 14, 35, tzinfo=timezone.utc)

    def after(hours):
        return (now+timedelta(hours=hours)).isoformat()

    def bucket(label, value, reset):
        return dict(id=label, remaining_fraction=value, reset_time=reset)

    low = scene == "low"
    samples = {
        "codex": dict(status="SUCCESS", window_state="AVAILABLE", view="map",
                      reserve_weekly_pct=25, windows=[dict(pool=1, minutes=10080,
                      remaining_pct=16 if low else 72, reset=after(84), reset_state="FUTURE")]),
        "antigravity": dict(status="SUCCESS", groups=[
            dict(buckets=[bucket("a-weekly", .18 if low else .51, after(128)),
                          bucket("a-5h", .23, after(2.25))]),
            dict(buckets=[bucket("b-weekly", .43, after(30)), bucket("b-5h", .64, None)])]),
        "deepseek": dict(status="SUCCESS", balances=[dict(currency="CNY", total_balance="86.32",
                         granted_balance="6.32", topped_up_balance="80.00")],
                         is_available=True, unsupported_count=0, invalid_count=0)}
    sources = {}
    for name, seconds in zip(NAMES, (120, 46, 7)):
        previous = now-timedelta(seconds=seconds)
        row = record(name,samples[name],"demo",None,cfg,previous,previous)
        if scene == "partial" and name == "antigravity":
            row = record(name,dict(error_type="TIMEOUT"),"demo",None,cfg,now,now)
        if scene == "history" and name == "codex":
            row = record(name,dict(error_type="CLI_IO_ERROR"),"demo",row,cfg,now,now)
        if scene == "history" and name == "deepseek":
            row["success"] = row["attempt"] = after(-1)
        sources[name] = present(name,None if scene=="empty" else row,now,300,"DEMO","OFFLINE")
    return assemble(cfg,cfg["routes"],sources,now,demo=True)
