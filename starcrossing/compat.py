"""Compatibility with earlier launchers. Never discover or import their settings."""
import os
from pathlib import Path

DEPTH_KEYS = ("STARCROSSING_DEPTH", "AI_DISPATCH_DEPTH")


def nested():
    # Missing or exactly "0" is safe. A conflicting or malformed marker blocks.
    return any(os.environ.get(key, "0") != "0" for key in DEPTH_KEYS)


def default_state():
    return Path.home() / ".local" / "state" / "starcrossing"


def legacy_states():
    base = Path.home() / ".local" / "state"
    return (base / "ai-dispatch", base / "ai-dispatch-public")


def lock_roots(state):
    # Always include the shared default, even with a custom history directory.
    return (Path(state), default_state(), *legacy_states())


def protected_dirs():
    config = Path.home() / ".config"
    return (config / "starcrossing", config / "ai-dispatch", default_state(), *legacy_states())
