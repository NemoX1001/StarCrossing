# Installation and offline checks

Use Python 3.11+ with venv and pip on Linux. WSL users should use a Linux filesystem. The CLI depends on POSIX process groups and file locks. Controlled writes also inspect Linux mount information. Native Windows and macOS are untested. The commands below assume a trusted source directory.

The distribution installs `starcrossing` and the `starcrossing` package, including its default TOML. It does not install a model CLI or configure an account. Use an isolated environment and its explicit executable path. Running `python3 -m starcrossing` from the source directory imports the checkout.

The installed wheel excludes examples and controller instructions. From the source root you can run `python3 -B tests/check_wheel.py` to build a temporary copy, test installation outside the source tree, check the success and refusal matrix and verify that uninstall preserves the generated configuration and a refusal record. The script requires local build tools and never downloads them.

## Offline package test

Start in a fresh unpacked source directory. The build interpreter must already have setuptools 68+ and wheel available, and venv must be able to seed pip locally. Verify local packages before using this offline recipe. The build can create local build and egg-info directories.

```sh
src="$PWD"
work="$(mktemp -d)"
export HOME="$work/home" PIP_CONFIG_FILE=/dev/null PIP_NO_INDEX=1
mkdir -p "$HOME" "$work/run"
cd "$work/run"
python3 -m venv --system-site-packages "$work/build"
"$work/build/bin/python" -m pip wheel --no-index --no-deps --no-build-isolation --no-cache-dir --wheel-dir "$work/wheels" "$src"
python3 -m venv "$work/client"
"$work/client/bin/python" -m pip install --no-index --no-deps "$work"/wheels/*.whl
cli="$work/client/bin/starcrossing"
"$cli" doctor
"$cli" init
"$cli" routes
"$cli" --config "$HOME/.config/starcrossing/routing.toml" --route-profile preview run --route research --prompt hello --dry-run --json
"$work/client/bin/python" -m pip uninstall -y starcrossing
test ! -e "$cli"
test -f "$HOME/.config/starcrossing/routing.toml"
```

Run these commands in a disposable shell so the temporary HOME does not affect future commands. The client environment is separate from the build environment. If local packaging tools are unavailable, use the source command for preview and tests.

## Cleanup

Close any running dispatch process first. Uninstall with the same interpreter used for installation. Review and remove only your own configuration and state if desired.

| Location | Contents |
|---|---|
| `~/.config/starcrossing/routing.toml` | User-edited TOML including confirmations |
| `~/.local/state/starcrossing/` | Per-run metadata, locks and optional private resources-v1/ snapshots |
| Custom `--config`, `--state-dir` and `--output` paths | Files explicitly selected by the operator |

Before uninstall, use `starcrossing status --clear-cache` to remove only recognized snapshots under the selected state root. Uninstall alone retains config, cache and history. Deleting the user config restores bundled preview defaults. Other CLIs may keep their own session data. No shell startup file or global link needs to be changed.

For interoperability, a live launch may also create lock files in two predecessor state directories. Do not remove those files or directories as part of a routine uninstall. See [migration and rollback](../MIGRATION.md).

## Resource commands in the installed package

The wheel contains the report renderer, inline artwork, stylesheet, interaction script and synthetic weekly fixture. All runtime modules use the standard library. The host needs the Asia/Shanghai time zone database. No browser is needed to generate reports. Open the output in a modern browser for optional interactions. Use a clean HOME and run from outside the checkout with the installed binary in the offline recipe above, before uninstalling.

```sh
"$cli" status --demo
"$cli" status --offline
"$cli" report --demo --html demo.html --json
"$cli" report --period 7d --json
```

For a short offline installation from the repository root on a machine with the same local build prerequisites, use a new environment.

```sh
python3 -m venv --system-site-packages .build
.build/bin/python -m pip wheel --no-index --no-deps --no-build-isolation --no-cache-dir --wheel-dir wheels .
python3 -m venv .client
.client/bin/python -m pip install --no-index --no-deps wheels/starcrossing-*.whl
.client/bin/starcrossing report --demo --html first-week.html
.client/bin/python -m pip uninstall -y starcrossing
```

Use an empty wheel directory. Never rely on a cached wheel with the same version. The standalone HTML stays at the requested path after uninstall. Existing configs are not updated by installing a wheel. See [configuration additions](resources.md).
