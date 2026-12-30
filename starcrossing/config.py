"""Strict validation of a trusted, operator-owned configuration."""
import hashlib
import json
import math
from pathlib import Path
import re
import tomllib

from .adapters import DispatchError


def require(ok):
    if not ok:
        raise DispatchError("INVALID_CONFIG")


def name(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}", value)


def fingerprint(model):
    """Bind manual review to the declared target, including its capabilities."""
    spec = {k: v for k, v in model.items() if k != "verification"}
    # Codex no longer opts out of CLI rule loading. Require a new review.
    domain = "starcrossing/codex/v2:" if model["adapter"] == "codex" else "starcrossing/v1:"
    payload = domain + json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode()).hexdigest()


def verification_status(model):
    if model["adapter"] == "preview":
        return "PREVIEW_ONLY"
    if model["verification"] == "UNVERIFIED":
        return "UNVERIFIED"
    return "CONFIRMED" if model["verification"] == fingerprint(model) else "STALE"


def validate_model(m):
    common = {"id", "provider", "adapter", "paid", "readonly", "write", "verification"}
    require(isinstance(m, dict) and common <= m.keys())
    require(set(m) <= common | {"executable", "profile", "isolation", "write_isolation", "api_key_env"})
    require(all(type(m[k]) is bool for k in ("paid", "readonly", "write")))
    require(name(m["provider"]) and m["provider"] == m["provider"].lower())
    require(isinstance(m["id"], str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/+@-]{0,159}", m["id"]))
    require(m["adapter"] in ("preview", "codex", "antigravity"))
    require(isinstance(m["verification"], str) and
            re.fullmatch(r"UNVERIFIED|sha256:[0-9a-f]{64}", m["verification"]))
    if m["adapter"] == "preview":
        require(set(m) == common and m["provider"] == "local" and not m["paid"]
                and m["readonly"] and not m["write"] and m["verification"] == "UNVERIFIED")
        return
    exe = m.get("executable")
    require(isinstance(exe, str) and (name(exe) or (Path(exe).is_absolute()
            and not any(ord(c) < 32 for c in exe))))
    if "api_key_env" in m:
        require(m["paid"] and isinstance(m["api_key_env"], str) and
                re.fullmatch(r"[A-Z][A-Z0-9_]*_API_KEY", m["api_key_env"]))
    codex = m["adapter"] == "codex"
    require(name(m.get("profile")) if codex else "profile" not in m)
    prefix = "codex-" if codex else ""
    if m["provider"] == "deepseek":
        require(codex and m["paid"])
    if not codex or m["paid"] or "isolation" in m:
        require(m.get("isolation") == prefix + "bwrap-readonly-v1")
    if m["write"]:
        require(m.get("write_isolation") == prefix + "bwrap-workspace-v1")
    else:
        require("write_isolation" not in m)


def validate_quota(policy, models):
    require(isinstance(policy, dict) and set(policy) <= {"strategy", "auto_fallback", "groups"})
    require(policy.get("auto_fallback", False) is False)
    require(name(policy.get("strategy", "manual")))
    groups = policy.get("groups", {})
    require(isinstance(groups, dict))
    for key, group in groups.items():
        require(name(key) and isinstance(group, dict))
        require(set(group) <= {"usage_provider", "models", "buckets", "reserve_5h", "reserve_weekly",
                               "reserve_for", "daily_observation_limit_cny", "min_reserve_cny", "observation"})
        require(group.get("usage_provider") in ("antigravity", "openai", "deepseek"))
        refs = group.get("models")
        require(isinstance(refs, list) and refs and all(name(m) and m in models for m in refs))
        buckets = group.get("buckets", [])
        require(isinstance(buckets, list) and all(name(b) for b in buckets))
        for k in ("reserve_for", "observation"):
            require(isinstance(group.get(k, ""), str))
        for k in ("reserve_5h", "reserve_weekly", "daily_observation_limit_cny", "min_reserve_cny"):
            if k in group:
                x = group[k]
                require(type(x) in (float, int) and math.isfinite(x) and x >= 0)
                if k.startswith("reserve_"):
                    require(x <= 1)
                else:
                    require(group["usage_provider"] == "deepseek")


def validate_resources(data):
    observers = data.get("observers", {})
    require(isinstance(observers, dict) and set(observers) <= {"codex", "antigravity"})
    if "antigravity" in observers:
        item = observers["antigravity"]
        require(isinstance(item, dict) and set(item) == {"executable"})
        path = item["executable"]
        require(isinstance(path, str) and Path(path).is_absolute() and Path(path).name == "agy"
                and not any(ord(c) < 32 for c in path))
    settings = data.get("resources", {})
    require(isinstance(settings, dict) and set(settings) <= {"ttl_seconds", "auto_refresh", "contexts"})
    ttl = settings.get("ttl_seconds", 300)
    require(type(ttl) is int and 1 <= ttl <= 86400)
    sources = {"codex", "antigravity", "deepseek"}
    auto = settings.get("auto_refresh", [])
    contexts = settings.get("contexts", {})
    require(isinstance(contexts, dict) and set(contexts) <= sources and all(name(v) for v in contexts.values()))
    require(isinstance(auto, list) and all(isinstance(k, str) and k in sources for k in auto))
    require(len(auto) == len(set(auto)) and set(auto) <= set(contexts))
    require(all(k == "deepseek" or k in observers for k in auto))
    if "codex" in observers:
        cfg = observers["codex"]
        require(isinstance(cfg, dict) and set(cfg) <= {"executable", "reserve_weekly"})
        exe = cfg.get("executable")
        require(isinstance(exe, str) and Path(exe).is_absolute() and Path(exe).name == "codex"
                and not any(ord(c) < 32 for c in exe))
        reserve = cfg.get("reserve_weekly", 0)
        require(type(reserve) in (float, int) and 0 <= reserve <= 1)
    if "projects" in data:
        spec = data["projects"]
        require(isinstance(spec, dict) and set(spec) == {"version", "roots"})
        require(type(spec["version"]) is int and 1 <= spec["version"] <= 2147483647)
        require(isinstance(spec["roots"], list) and len(spec["roots"]) <= 512)
        for entry in spec["roots"]:
            require(isinstance(entry, dict) and set(entry) == {"code", "path"})
            alias = entry["code"]
            require(isinstance(alias, str) and re.fullmatch(r"[\w.-]{1,24}", alias)
                    and alias != "unassigned")
            path = entry["path"]
            require(isinstance(path, str) and Path(path).is_absolute() and len(path) <= 4096
                    and not any(ord(c) < 32 for c in path))


def load_config(path):
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        require(set(data) <= {"version", "models", "routes", "route_profiles", "quota_policy", "observers", "projects", "resources"})
        validate_resources(data)
        require(type(data.get("version")) is int and data["version"] == 1)
        models, routes = data["models"], data["routes"]
        require(isinstance(models, dict) and models and isinstance(routes, dict) and routes)
        ids = set()
        for key, m in models.items():
            require(name(key))
            validate_model(m)
            require(m["id"] not in ids and (m["id"] == key or m["id"] not in models))
            ids.add(m["id"])
        require(all(name(k) and name(v) and v in models for k, v in routes.items()))
        profiles = data.setdefault("route_profiles", {})
        require(isinstance(profiles, dict))
        for key, p in profiles.items():
            require(name(key) and isinstance(p, dict) and set(p) <= {"description", "routes"})
            require(isinstance(p.get("description", ""), str))
            changes = p["routes"]
            require(isinstance(changes, dict) and changes)
            require(all(k in routes and name(v) and v in models for k, v in changes.items()))
        validate_quota(data.setdefault("quota_policy", {}), models)
        return data
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise DispatchError("INVALID_CONFIG") from None
    except OSError:
        raise DispatchError("CONFIG_UNREADABLE") from None
