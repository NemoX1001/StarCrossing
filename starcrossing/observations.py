"""One explicit, bounded Codex account read. No thread or inference requests."""
from collections import Counter
from datetime import date, datetime, timezone
import json
import os
import selectors
import subprocess
import tempfile
import time

from .adapters import DispatchError


def natural(x):
    return type(x) is int and 0 <= x <= 2**53 - 1


def daily(data):
    days = data.get("dailyUsageBuckets") if isinstance(data, dict) else None
    valid, seen = {}, Counter()
    if isinstance(days, list):
        for day in days:
            if not isinstance(day, dict):
                continue
            label = day.get("startDate")
            try:
                if not isinstance(label, str) or date.fromisoformat(label).isoformat() != label:
                    continue
            except ValueError:
                continue
            seen[label] += 1
            if natural(day.get("tokens")):
                valid[label] = day["tokens"]
    series = [{"date": k, "tokens": valid[k]} for k in sorted(valid) if seen[k] == 1]
    rejected = len(days)-len(series) if isinstance(days, list) else 0
    state = ("UNAVAILABLE" if not isinstance(days, list) else "EMPTY" if not days else
             "PARTIAL" if rejected else "AVAILABLE")
    return dict(state=state, days=series, rejected=rejected, timezone=None,
                tokens=sum(d["tokens"] for d in series) if series else None)


def reset_time(win, observed):
    """Compare instants at observation time, never at report generation time."""
    if "resetsAt" not in win:
        return None, "UNKNOWN"
    seconds = win["resetsAt"]
    if not natural(seconds) or not 0 < seconds < 253402300800:
        return None, "INVALID"
    reset = datetime.fromtimestamp(seconds, timezone.utc)
    try:
        instant = datetime.fromisoformat(observed)
        if instant.utcoffset() is None:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return reset.isoformat(), "UNCOMPARABLE"
    return reset.isoformat(), "EXPIRED" if reset <= instant else "FUTURE"


def windows(data, *, observed=None):
    if not isinstance(data, dict):
        return [], "UNAVAILABLE", None
    many = data.get("rateLimitsByLimitId")
    if many is not None and not isinstance(many, dict):
        return [], "INVALID_SCHEMA", None
    pools = list(many.values()) if many else [data.get("rateLimits")]
    result = []
    incomplete = False
    for i, pool in enumerate(pools, 1):
        before = len(result)
        for name in ("primary", "secondary"):
            win = pool.get(name) if isinstance(pool, dict) else None
            if win is None:
                continue
            if not isinstance(win, dict):
                incomplete = True
                continue
            used, mins = win.get("usedPercent"), win.get("windowDurationMins")
            remaining = 100-used if natural(used) and used <= 100 else None
            minutes = mins if natural(mins) and mins else None
            reset, state = reset_time(win, observed)
            if remaining is None or minutes is None or state in ("INVALID", "UNCOMPARABLE"):
                incomplete = True
            result.append(dict(pool=i, minutes=minutes, remaining_pct=remaining,
                               reset=reset, reset_state=state))
        if before == len(result):
            incomplete = True
    state = "NO_WINDOW" if not result else "PARTIAL" if incomplete else "AVAILABLE"
    return result, state, "map" if many else "compatibility"


def snapshot(quota=None, activity=None, *, threshold=None, observed=None):
    items, state, view = windows(quota, observed=observed)
    status = "SUCCESS" if state == "AVAILABLE" else "PARTIAL" if items else "UNAVAILABLE"
    return dict(status=status,
                observed=observed, window_state=state, view=view, windows=items,
                daily=daily(activity), reserve_weekly_pct=threshold, errors={})


class RPC:
    def __init__(self, proc, timeout):
        self.proc = proc
        self.end = time.monotonic() + timeout
        self.buf = bytearray()
        self.remaining = 4 * 1024 * 1024
        self.seq = 0

    def send(self, data):
        self.proc.stdin.write((json.dumps(data)+"\n").encode())
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self.seq += 1
        req = {"id":self.seq, "method":method}
        if params is not None:
            req["params"] = params
        self.send(req)
        with selectors.DefaultSelector() as sel:
            sel.register(self.proc.stdout, selectors.EVENT_READ)
            while True:
                wait = self.end-time.monotonic()
                if wait <= 0:
                    raise DispatchError("TIMEOUT")
                if b"\n" not in self.buf:
                    if not sel.select(wait):
                        raise DispatchError("TIMEOUT")
                    part = os.read(self.proc.stdout.fileno(),65536)
                    if not part:
                        raise DispatchError("EARLY_EXIT")
                    self.remaining -= len(part)
                    if self.remaining < 0:
                        raise DispatchError("OUTPUT_LIMIT")
                    self.buf.extend(part)
                    continue
                line, _, self.buf = self.buf.partition(b"\n")
                reply = json.loads(line)
                if not isinstance(reply,dict):
                    raise DispatchError("INVALID_REPLY")
                if "method" in reply and "id" not in reply:
                    continue
                if ("method" in reply or type(reply.get("id")) is not int
                        or reply["id"] != self.seq):
                    raise DispatchError("UNEXPECTED_REPLY")
                if "error" in reply:
                    return None
                if not isinstance(reply.get("result"),dict):
                    raise DispatchError("INVALID_REPLY")
                return reply["result"]


def observe(spec, env, cleanup, timeout=25):
    """Isolate the working directory and discard stderr and unrecognized fields."""
    parts, errors = {}, {}
    stage = "initialize"
    try:
        with tempfile.TemporaryDirectory() as cwd:
            proc = subprocess.Popen([spec["executable"],"app-server"], cwd=cwd, env=env,
                                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,start_new_session=True)
            try:
                rpc = RPC(proc, timeout)
                init = {"clientInfo":{"name":"starcrossing","title":"StarCrossing","version":"0.1.0"}}
                if rpc.request("initialize",init) is None:
                    raise DispatchError("INITIALIZATION_REJECTED")
                rpc.send({"method":"initialized","params":{}})
                for stage, method in (("quota","account/rateLimits/read"),("daily","account/usage/read")):
                    parts[stage] = rpc.request(method)
                    if parts[stage] is None:
                        errors[stage] = "RPC_ERROR"
                stage = "shutdown"
                proc.stdin.close()
                if proc.wait(timeout=max(0, rpc.end-time.monotonic())):
                    errors[stage] = "CLI_EXIT_NONZERO"
            finally:
                cleanup(proc)
                proc.stdin.close()
                proc.stdout.close()
    except DispatchError as exc:
        errors[stage] = exc.code
    except subprocess.TimeoutExpired:
        errors[stage] = "TIMEOUT"
    except (ValueError,RecursionError,OverflowError):
        errors[stage] = "INVALID_REPLY"
    except OSError:
        errors[stage] = "CLI_IO_ERROR"
    reserve = spec.get("reserve_weekly")
    data = snapshot(parts.get("quota"),parts.get("daily"),
                    threshold=round(100*reserve,6) if reserve is not None else None,
                    observed=datetime.now(timezone.utc).isoformat())
    data["errors"] = errors
    if errors or data["daily"]["state"] == "PARTIAL":
        data["status"] = "PARTIAL" if data["windows"] or data["daily"]["days"] else "UNAVAILABLE"
    return data
