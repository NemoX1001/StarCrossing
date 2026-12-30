"""Compact text renderer for the same status object exposed by --json."""
from datetime import datetime
from decimal import Decimal
import os
import shutil
import sys
import textwrap
import unicodedata

COLORS = dict(OK=32, NEAR=33, LOW=31, UNKNOWN=36, HISTORY=90)
LABEL = dict(codex="Codex", antigravity="Antigravity", deepseek="DeepSeek")


def interval(seconds):
    if seconds is None:
        return "?"
    minutes = seconds // 60
    hours = minutes // 60
    if hours >= 24:
        return f"{hours//24}d {hours%24:02}h"
    if minutes >= 60:
        return f"{hours}h {minutes%60:02}m"
    return f"{minutes}m" if minutes else f"{seconds}s"


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def render(obj, *, verbose=False, ascii_only=False, columns=None, stream=None):
    stream = stream or sys.stdout
    ascii_only = ascii_only or (stream.encoding or "").lower().replace("-","") != "utf8"
    color = stream.isatty() and "NO_COLOR" not in os.environ and os.getenv("TERM") != "dumb"
    size = max(1, columns or shutil.get_terminal_size((80,24)).columns)
    bars = 10 if size >= 60 else 5 if size >= 43 else 0
    fill, blank = ("#", "-") if ascii_only else ("█","░")
    lines = []

    def put(text, level=None):
        if ascii_only:
            text = text.encode("ascii","replace").decode()
        if width(text) > size:
            parts = textwrap.wrap(text, width=size if text.isascii() else max(1,size//2))
        else:
            parts = [text]
        for part in parts:
            if color and level in COLORS:
                part = f"\033[{COLORS[level]}m{part}\033[0m"
            lines.append(part)

    as_of = datetime.fromisoformat(obj["as_of"])
    ttl = obj["sources"]["codex"]["ttl_seconds"]
    title = "StarCrossing" + (" [DEMO]" if obj["demo"] else "")
    put(f"{title}   {as_of:%H:%M} UTC   TTL {interval(ttl)}")
    if bars:
        put(f"{'RESOURCE':<17} {'REMAINING':<{bars+10}} {'RESET':<9} STATE")
    else:
        put("RESOURCE    LEFT   RESET  STATE")
    for name, item in obj["sources"].items():
        data, fresh = item["data"], item["freshness"]
        old = fresh in ("RESET","HISTORY","STALE","CLOCK_SKEW")
        state = "NOT_QUERIED" if fresh=="EMPTY" else fresh
        age = "" if item["age_seconds"] is None else " " + interval(item["age_seconds"]) + " ago"
        origin = "" if item["origin"]=="NONE" else item["origin"]+" "
        note = f"{LABEL[name]}  {origin}{state}{age}"
        if item["last_result"] == "PARTIAL":
            note += " PARTIAL"
        for reason in (item["issue"], item["last_error"]):
            if reason:
                note += " " + reason
        put(note, "HISTORY" if old else "UNKNOWN" if not data or item["issue"] else None)
        if data and item["last_result"]=="FAILED" and not verbose:
            put("  Last success " + item["last_success"], "HISTORY")
        if verbose:
            put(f"  observed {item['last_success'] or '?'}  access {item['authorization']}")
            put(f"  attempted {item['last_attempt'] or '?'}  result {item['last_result']}")
        if not data:
            continue
        if name == "deepseek":
            warning = "" if data["is_available"] else ("  WAS UNAVAILABLE" if old else "  UNAVAILABLE")
            for row in data["balances"]:
                put(f"  Balance         {row['currency']} {row['total_balance']}{warning}",
                    "HISTORY" if old else "LOW" if warning else None)
                if verbose:
                    put(f"  granted {row['granted_balance']}  topped up {row['topped_up_balance']}"
                        f"  split matches {row['split_matches']}")
            if verbose:
                put(f"  available {data['is_available']}  unsupported {data['unsupported_count']}  invalid {data['invalid_count']}")
            continue
        if name == "codex":
            entries = [(f"P{w['pool']} " + {10080:"Weekly",300:"5h",None:"?"}.get(w["minutes"],f"{w['minutes']}m"), w)
                       for w in data["windows"]]
        else:
            entries = [(f"G{g['group']} W{w['bucket']} " + (w["period_hint"] or "?")+"*",
                        w) for g in data["groups"] for w in g["windows"]]
        for label, w in entries:
            pct = w["remaining_pct"]
            n = 0 if pct is None else int(pct*bars/100)
            bar = ("?"*bars if pct is None else fill*n+blank*(bars-n))
            value = "?" if pct is None else format(Decimal(str(pct)).normalize(), "f")+"%"
            reset = "expired" if w["reset_state"]=="EXPIRED" else interval(w["reset_in_seconds"])
            if not old and w["reset_state"] in ("NO_ZONE","INVALID","UNCOMPARABLE"):
                reset = w["reset_state"].lower()
            level = "HISTORY" if old else w["level"]
            state = "AMBIG" if w.get("ambiguous") else level
            if bars:
                put(f"  {label:<15} {bar} {value:>8}  {reset:<9} {state}", level)
            else:
                put(f"{label} {value} {reset} {state}", level)
            if verbose:
                put(f"  reset {w['reset'] or '?'} {w['reset_state']}  reserve % {w['reserve_pct'] if w['reserve_pct'] is not None else '?'}")
                if name=="antigravity":
                    put(f"  binding {w['binding']}  duplicate {w['duplicate']}  configured {w['configured_models']}")
    if obj["sources"]["antigravity"]["data"]:
        put("* ID hint only. G/W are snapshot labels, not shared pool IDs.")
    low = obj["advice"]["below_reserve"]
    if low is True:
        put("! Codex below weekly reserve. Review light tasks manually." if ascii_only
            else "! Codex 周余量低于保留线，人工复核轻任务分工。", "LOW")
    elif low is None:
        put(("Check Codex windows: " if ascii_only else "Codex 核对窗口 · ") + obj["advice"]["reason"],"UNKNOWN")
    if verbose:
        put("As of " + obj["as_of"])
        for name, spec in obj["observers"].items():
            put(f"Observer {name} {spec}")
        for label, target in obj["targets"].items():
            put(f"{label} {target['adapter']} {target['verification']} found={target['found']}"
                f" paid={target['paid']} read={target['readonly']} write={target['write']}")
        for key in ("routes", "conserve", "warnings"):
            put(f"{key} {obj[key]}")
        put("Manual review only. No automatic route changes.")
    return "\n".join(lines)
