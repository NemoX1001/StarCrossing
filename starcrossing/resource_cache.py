"""Private, bounded snapshot storage. No provider operations here."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from .adapters import DispatchError

NAMES = ("codex", "antigravity", "deepseek")
DIRECTORY = "resources-v1"
FORMAT = "starcrossing.cache.v1"
LIMIT = 512 * 1024


def instant(value):
    try:
        t = datetime.fromisoformat(value)
        if t.utcoffset() is not None:
            return t.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def context(name, cfg, config_path):
    """A local scope discriminator, never an account identifier or credential hash."""
    spec = cfg.get("observers", {}).get(name, {})
    program = spec.get("executable", "agy" if name == "antigravity" else None)
    binary = None
    if program and (found := shutil.which(program)):
        path = Path(found).resolve()
        info = path.stat()
        binary = [str(path), info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size]
    home = Path.home().resolve()
    root = (Path(os.getenv("CODEX_HOME") or home / ".codex").resolve() if name == "codex"
            else (home / ".gemini/antigravity-cli").resolve() if name == "antigravity" else None)
    scope = cfg.get("resources", {}).get("contexts", {}).get(name)
    values = [name, scope, str(home), str(root), str(Path(config_path).resolve()),
              binary, spec, list(cfg.get("quota_policy", {}).get("groups", {})), cfg.get("quota_policy", {}), cfg["models"], cfg["routes"]]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def ensure(ok):
    if not ok:
        raise DispatchError("INVALID_RESOURCE_CACHE")


def unique(pairs):
    obj = dict(pairs)
    ensure(len(obj) == len(pairs))
    return obj


def directory(state, create):
    state = Path(state).absolute()
    path = state / DIRECTORY
    ensure(".git" not in path.resolve().parts)
    for p in (state, path):
        if create:
            p.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            info = p.lstat()
        except FileNotFoundError:
            return None
        ensure(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    return path


@contextmanager
def locked(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DispatchError("RESOURCE_REFRESH_BUSY") from None
        yield
    finally:
        os.close(fd)


def load(path, name):
    ensure(name in NAMES)
    if path is None:
        return None
    target = path / (name + ".json")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    ensure(stat.S_ISREG(info.st_mode))
    with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        ensure(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
               and not info.st_mode & 0o077 and info.st_size <= LIMIT)
        raw = f.read(LIMIT + 1)
    ensure(len(raw) <= LIMIT)
    try:
        row = json.loads(raw, object_pairs_hook=unique)
        ensure(set(row) == {"format", "provider", "context", "success", "attempt", "error", "data", "result"})
        ensure(row["format"] == FORMAT and row["provider"] == name and instant(row["attempt"]))
        ensure(isinstance(row["context"], str) and len(row["context"]) == 64)
        ensure(row["result"] in ("SUCCESS", "PARTIAL", "FAILED"))
        ensure(all(row[key] is None or instant(row[key]) and instant(row[key]).isoformat()==row[key]
                   for key in ("success", "attempt")))
        ensure((row["result"]=="SUCCESS") == (row["error"] is None))
        ensure((row["data"] is None and row["success"] is None and row["result"] == "FAILED")
               or (isinstance(row["data"], dict) and instant(row["success"])))
    except (AttributeError, ValueError, TypeError, RecursionError, OverflowError, KeyError):
        raise DispatchError("INVALID_RESOURCE_CACHE") from None
    return row


def store(path, row):
    ensure(row["provider"] in NAMES)
    raw = json.dumps(row, allow_nan=False, separators=(",", ":")).encode()
    ensure(len(raw) <= LIMIT)
    fd, name = tempfile.mkstemp(prefix=".snapshot-", dir=path)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path / (row["provider"] + ".json"))
    finally:
        Path(name).unlink(missing_ok=True)


def clear(state):
    path = directory(state, False)
    removed = []
    if path is not None:
        with locked(path):
            for name in NAMES:
                if load(path, name) is not None:
                    removed.append(name)
            for name in removed:
                (path / (name + ".json")).unlink()
    return removed
