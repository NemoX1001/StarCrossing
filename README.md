<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/wide-dark.svg">
    <img src="docs/brand/wide-light.svg" width="236" alt="StarCrossing">
  </picture>
</p>

English · [简体中文](README.zh-CN.md)

StarCrossing provides a single command-line interface for Codex and Antigravity.

- `status` shows remaining quotas and reset times for Codex and Antigravity, plus your DeepSeek balance.
- `run` routes a task to Codex or Antigravity using local rules, one tool per invocation.
- `report` groups reported token usage by project and exports weekly reports as JSON or HTML.

## Quick start

On Linux or WSL with Python 3.11+, run the demo from the repository root. It runs offline with synthetic data and requires no installation or sign-in.

```sh
python3 -m starcrossing status --demo low --ascii
```

```text
StarCrossing [DEMO]   14:35 UTC   TTL 5m
RESOURCE          REMAINING            RESET     STATE
Codex  DEMO FRESH 2m ago
  P1 Weekly       #---------      16%  3d 12h    LOW
Antigravity  DEMO FRESH 46s ago
  G1 W1 weekly*   #---------      18%  5d 08h    LOW
  G1 W2 5h*       ##--------      23%  2h 15m    NEAR
  G2 W3 weekly*   ####------      43%  1d 06h    NEUTRAL
  G2 W4 5h*       ######----      64%  ?         NEUTRAL
DeepSeek  DEMO FRESH 7s ago
  Balance         CNY 86.32
```

This excerpt shows remaining quota. Windows marked `*` may share a quota pool.

## Installation and configuration

Install the development preview from the repository root.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
starcrossing init
```

`init` creates `~/.config/starcrossing/routing.toml` without overwriting an existing file. The [bundled configuration](starcrossing/default.toml) only supports previews. To run live tasks, install and sign in to the relevant CLI separately, then [verify the model and permissions](docs/configuration.md#configure-a-real-reader).

To check account quotas, [configure your data sources](docs/resources.md). For offline builds, see [installation](docs/installation.md).

## Usage

### Preview a task

`--dry-run` checks routing and permissions without launching a tool or writing history. Both examples use the repository's configuration file.

The `preview` profile maps `research` to the `demo` target. The command exits with code 0. The output below shows the relevant fields.

```sh
python3 -m starcrossing --config starcrossing/default.toml --route-profile preview run --route research --prompt "Find the entry point" --dry-run --json
```

```json
{"execution_status":"SUCCESS","invoked":false,"task_success":null}
```

Without `--route-profile preview`, `research` selects the unverified `reader` target. Expect `UNVERIFIED_MODEL` and exit code 2.

```sh
python3 -m starcrossing --config starcrossing/default.toml run --route research --prompt "Find the entry point" --dry-run --json
```

### Quotas and weekly reports

<!-- offline-check -->

The first command reads the local cache only. The second displays a sample week and requires `Asia/Shanghai` time zone data on the host.

```sh
python3 -m starcrossing status --offline --json
python3 -m starcrossing report --demo
```

Save the sample report as `demo.html` and print the same data as JSON. Choose a new filename if the file already exists.

```sh
python3 -m starcrossing report --demo --html demo.html --json
```

<details>
<summary>Compare two profiles for the light route</summary>

With the default configuration unchanged, `light` selects `demo` and passes preflight.

```sh
python3 -m starcrossing run --route light --prompt hello --dry-run
```

The `conserve` profile selects the unverified `reviewer` target. Expect `UNVERIFIED_MODEL` and exit code 2.

```sh
python3 -m starcrossing --route-profile conserve run --route light --prompt hello --dry-run
```

</details>

<!-- offline-check -->

### Usage by project

[Map your project directories](docs/resources.md#project-mapping), then run `starcrossing report --period 7d` to review the last seven days. Paths must match exactly. Register subdirectories and worktrees separately.

Totals include only usage reported for tasks dispatched through StarCrossing. They exclude the controller's own requests. Weighted shares in the demo do not measure actual charges.

## Limitations

- The caller chooses the route. Low quotas and failed tasks never trigger automatic model switching.
- Live runs require `--allow-live`. Paid targets also require `--allow-paid`. StarCrossing does not enforce a spending cap.
- Writes are disabled by default. Some isolation modes require bubblewrap. Antigravity exposes prompts in process arguments. See [security boundaries](docs/security.md).

## Development

Run the offline tests from the repository root with Git installed.

```sh
python3 -m unittest discover -s tests -v
python3 -O -m unittest discover -s tests -v
```

[Contributing](CONTRIBUTING.md) · [Migration](MIGRATION.md) · [Report a security issue](SECURITY.md)

## License

Code and documentation · [Apache-2.0](LICENSE) · [NOTICE](NOTICE)

[Separate terms for the logo and artwork](LICENSE-BRAND.md)
