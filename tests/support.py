"""In-memory synthetic configuration. Never execute a user's CLI."""
import os
import tempfile
from unittest.mock import patch

from starcrossing import dispatch as d


def confirm(model):
    model["verification"] = d.fingerprint(model)
    return model


def sample():
    config = d.load_config(d.ROOT / "default.toml")
    models = config["models"]
    config["routes"].update(plan="reader", research="reviewer", reason="pending")
    models["pending"] = dict(models["reviewer"], id="pending-model")
    for alias in ("reader", "reviewer", "builder"):
        m = models[alias]
        m["executable"] = "/nonexistent/fixture-cli"
        m["id"] = "synthetic-" + alias
        if alias != "reader":
            prefix = "codex-" if alias == "builder" else ""
            m.update(write=True, write_isolation=prefix + "bwrap-workspace-v1")
        confirm(m)
    return config


def sandbox_fixture(case):
    # A real launch also locks predecessor paths underneath HOME.
    home = tempfile.TemporaryDirectory()
    case.addCleanup(home.cleanup)
    env = patch.dict(os.environ, {"HOME": home.name, "PATH": "/usr/bin:/bin"}, clear=True)
    env.start()
    case.addCleanup(env.stop)
    mock = patch("starcrossing.isolation.shutil.which", return_value="/fake/bwrap")
    mock.start()
    case.addCleanup(mock.stop)
