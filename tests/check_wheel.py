"""Optional offline packaging check. Requires local setuptools, wheel and venv."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from test_examples import ROOT, checked, check_matrix
from flows import flow, fake_config


def verify(work, wheels):
    home, cwd = work / "home", work / "outside"
    home.mkdir()
    cwd.mkdir()
    env = dict(PATH="/usr/bin:/bin", HOME=str(home), LANG="C.UTF-8",
               PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull,
               PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1")

    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=cwd, env=env, timeout=120)

    src = work / "source"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(
        ".git", ".venv", "__pycache__", "build", "dist", "*.egg-info"))
    build = work / "build"
    client = work / "client"
    run(sys.executable, "-m", "venv", "--system-site-packages", build)
    run(build / "bin/python", "-m", "pip", "wheel", "--no-index", "--no-deps",
        "--no-build-isolation", "--no-cache-dir", "--wheel-dir", wheels, src)
    wheel, = wheels.glob("starcrossing-*.whl")
    with zipfile.ZipFile(wheel) as archive:
        if archive.testzip() or "starcrossing/default.toml" not in archive.namelist():
            raise AssertionError("invalid wheel or missing template")
        if any(not n.startswith(("starcrossing/", wheel.name.split("-py")[0] + ".dist-info/"))
               for n in archive.namelist()):
            raise AssertionError("unexpected package member")
        for filename in ("LICENSE", "NOTICE", "LICENSE-BRAND.md"):
            matches = [name for name in archive.namelist()
                       if ".dist-info/" in name and name.rsplit("/", 1)[-1] == filename]
            if len(matches) != 1 or archive.read(matches[0]) != (ROOT / filename).read_bytes():
                raise AssertionError(f"Missing or changed license file: {filename}")

    run(sys.executable, "-m", "venv", client)
    py = client / "bin/python"
    cli = client / "bin/starcrossing"
    run(py, "-m", "pip", "install", "--no-index", "--no-deps", wheel)
    checked([cli, "doctor"], cwd, home)
    flow([cli], (ROOT / "starcrossing/default.toml").read_text())
    checked([cli, "init"], cwd, home)
    cfg = home / ".config/starcrossing/routing.toml"
    if cfg.read_bytes() != (ROOT / "starcrossing/default.toml").read_bytes():
        raise AssertionError("installed config differs from source")
    prefix = [cli, "--config", cfg]
    check_matrix(prefix, cwd, home)
    # An unconfirmed refusal makes a metadata record without launching an agent.
    refusal = checked([*prefix, "run", "--route", "research", "--prompt", "sample",
                       "--json"], cwd, home, 2)
    if refusal["invoked"] is not False or refusal["error_type"] != "UNVERIFIED_MODEL":
        raise AssertionError("unexpected invocation or refusal")
    state = home / ".local/state/starcrossing"
    record, = state.glob("*.json")
    demo = checked([cli, "status", "--demo", "--json"], cwd, home)
    if not demo["demo"] or len(demo["sources"]) != 3:
        raise AssertionError("missing resource demo")
    synthetic = fake_config(home, cfg.read_text())
    cmd = [cli, "--config", synthetic, "status", "--json"]
    fresh = checked([*cmd, "--refresh", "codex", "--allow-network"], cwd, home)
    cached = checked([*cmd, "--offline"], cwd, home)
    file = state / "resources-v1/codex.json"
    if (fresh["sources"]["codex"]["origin"] != "LIVE" or
            cached["sources"]["codex"]["origin"] != "CACHE" or
            cached["sources"]["codex"]["data"] != fresh["sources"]["codex"]["data"] or
            len((home / "trace").read_text().splitlines()) != 4):
        raise AssertionError("installed fake observation or cache read failed")
    before = (cfg.read_bytes(), record.read_bytes(), file.read_bytes())
    run(py, "-m", "pip", "uninstall", "-y", "starcrossing")
    run(py, "-I", "-c", 'import importlib.util,sys; sys.exit(importlib.util.find_spec("starcrossing") is not None)')
    if cli.exists() or before != (cfg.read_bytes(), record.read_bytes(), file.read_bytes()):
        raise AssertionError("entry point removal or data retention failed")
    print("PASS: installed CLI outside checkout, route matrix, refusal, status demo, fake Codex, offline cache, uninstall and config/history/cache retention")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path, help="New directory for retaining the tested wheel")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        wheels = args.wheel_dir.absolute() if args.wheel_dir else work / "wheels"
        wheels.mkdir()
        verify(work, wheels)
