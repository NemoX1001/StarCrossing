"""Project statistics. Match and weight each request before grouping."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from .adapters import DispatchError
from .observations import natural

ZONE = "Asia/Shanghai"
UNKNOWN = "unassigned"
FIELDS = ("input", "uncached_input", "cached_input", "output", "total")
METER = ("uncached_input", "cached_input", "output")


def period(monday, now):
    tz = ZoneInfo(ZONE)
    if now.tzinfo is None:
        raise ValueError
    if monday is None:
        end = now.astimezone(tz)
        start = (now.astimezone(timezone.utc)-timedelta(days=7)).astimezone(tz)
    else:
        try:
            day = date.fromisoformat(monday)
            if day.weekday() or day.isoformat() != monday:
                raise ValueError
            start = datetime.combine(day,datetime.min.time(),tzinfo=tz)
            end = start + timedelta(days=7)
        except (ValueError,OverflowError):
            raise DispatchError("INVALID_WEEK") from None
    return start,end


def directory(value):
    try:
        path = Path(value)
        if path.is_absolute():
            real = path.resolve(strict=True)
            if real.is_dir():
                return real
    except (OSError,ValueError,RuntimeError):
        pass
    return None


def mapping(spec):
    codes = defaultdict(set)
    missing = 0
    for root in spec.get("roots", []):
        path = directory(root["path"])
        if path is None:
            missing += 1
        else:
            codes[sha256(str(path).encode()).hexdigest()].add(root["code"])
    unique = {k:next(iter(v)) for k,v in codes.items() if len(v)==1}
    info = dict(version=spec.get("version"), unresolved=missing, conflicts=len(codes)-len(unique),
                method="exact_resolved_workspace")
    return unique,info


def percent(n, d):
    return round(100*n/d,6) if n is not None and d else None


def measure(row, rates):
    """Return normalized fields, Decimal points or None, and a reason code."""
    usage = row.get("usage") or {}
    def read(key):
        value = usage.get(key)
        return value if natural(value) else None
    i,c,o,t = map(read,("input_tokens","cached_input_tokens","output_tokens","total_tokens"))
    fields = dict(input=i, cached_input=c, uncached_input=None, output=o, total=t)
    inclusive = row.get("inclusive") is True
    if inclusive and t is not None and any(v is not None and v > t for v in (c,o)):
        return dict.fromkeys(FIELDS),None,"INCONSISTENT_USAGE"
    if inclusive and i is not None:
        if c is not None and c > i:
            return dict.fromkeys(FIELDS),None,"INCONSISTENT_USAGE"
        if c is not None:
            fields["uncached_input"] = i-c
        if t is not None and (t < i or (o is not None and t != i+o)):
            return dict.fromkeys(FIELDS),None,"INCONSISTENT_USAGE"
    if not usage:
        return fields,None,"NO_USAGE"
    if any(k in usage and usage[k] is not None and read(k) is None
           for k in ("input_tokens","cached_input_tokens","output_tokens","total_tokens")):
        return fields,None,"INVALID_COUNTER"
    if not row.get("reported_model"):
        return fields,None,"UNVERIFIED_MODEL_ID"
    if not inclusive:
        return fields,None,"UNKNOWN_CACHE_BASIS"
    if not row.get("speed"):
        return fields,None,"UNKNOWN_SPEED"
    if any(fields[k] is None for k in METER):
        return fields,None,"MISSING_COMPONENT"
    if not rates or not rates.get("version") or rates.get("unit") != "points_per_million":
        return fields,None,"UNKNOWN_RATE_BASIS"
    rate = rates["prices"].get((row["reported_model"],row["speed"]))
    if not rate or len(rate)!=3:
        return fields,None,"UNKNOWN_RATE"
    prices = [Decimal(str(v)) for v in rate]
    if any(not x.is_finite() or x < 0 for x in prices):
        return fields,None,"INVALID_RATE"
    return fields,sum(fields[k]*v for k,v in zip(METER,prices))/Decimal(1000000),None


def subtotal(items):
    coverage = {k:sum(fields[k] is not None for fields,_,_ in items) for k in FIELDS}
    tokens = {k:sum(x[k] for x,_,_ in items if x[k] is not None) if coverage[k] else None
              for k in FIELDS}
    points = [v for _,v,_ in items if v is not None]
    return dict(attempts=len(items),tokens=tokens,coverage=coverage,eligible=len(points),
                points=sum(points) if points else None,
                reasons=dict(Counter(reason for _,_,reason in items if reason)))


def aggregate(rows, rates=None):
    if rows is None:
        return dict(state="NOT_CONNECTED", all=None, projects=None)
    with localcontext() as ctx:
        ctx.prec = 60
        groups = defaultdict(list)
        for row in rows:
            groups[row.get("project") or UNKNOWN].append(measure(row,rates))
        overall = subtotal([item for items in groups.values() for item in items])
        projects = {}
        for code,items in sorted(groups.items()):
            result = subtotal(items)
            result["share_pct"] = {k:percent(result["tokens"][k],overall["tokens"][k]) for k in FIELDS}
            result["share_pct"]["attempts"] = percent(len(items),overall["attempts"])
            if result["points"] is not None and overall["points"]:
                result["share_pct"]["points"] = float(round(100*result["points"]/overall["points"],6))
            else:
                result["share_pct"]["points"] = None
            projects[code] = result
        for result in [overall,*projects.values()]:
            if result["points"] is not None:
                result["points"] = format(result["points"].normalize(),"f")
        if not overall["attempts"]:
            state = "NO_EVENTS"
        elif not any(overall["coverage"].values()):
            state = "NO_USAGE"
        elif not any(k != UNKNOWN and any(v["coverage"].values()) for k,v in projects.items()):
            state = "UNASSIGNED_USAGE"
        elif overall["eligible"] != overall["attempts"]:
            state = "PARTIAL"
        else:
            state = "REPORTED"
        return dict(state=state,all=overall,projects=projects)
