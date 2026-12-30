# Moving to StarCrossing

StarCrossing continues the AI Dispatch project. The public distribution, import package, command and optional Skill now use `starcrossing`. Use a new virtual environment. The installer creates no old command, import alias, short alias or global Skill. Existing scripts and the previous Skill continue to target their original tool until you deliberately update them.

| Surface | Earlier installations | StarCrossing |
|---|---|---|
| Command and package distribution | `ai-dispatch` | `starcrossing` |
| Python entry | `python3 -m ai_dispatch` in the earlier packaged candidate | `python3 -m starcrossing` |
| Controller guide | `multi-model-dispatch` for earlier installations | [skills/starcrossing/SKILL.md](skills/starcrossing/SKILL.md) in this source tree |
| Config | Earlier checkout TOML or `~/.config/ai-dispatch/routing.toml` | `~/.config/starcrossing/routing.toml` |
| History | `~/.local/state/ai-dispatch/` or `~/.local/state/ai-dispatch-public/` | `~/.local/state/starcrossing/` |
| Recursion | `AI_DISPATCH_DEPTH` | `STARCROSSING_DEPTH`, with both markers checked and propagated |

## Updating a previous StarCrossing checkout

The development version string has not changed. Build from the reviewed source in a fresh environment to avoid reusing another build. Codex now omits `--ignore-rules`. Non-interactive approval remains `never`. The Codex fingerprint domain changed from `starcrossing/v1:` to `starcrossing/codex/v2:`. Existing confirmed Codex targets, including compatible paid profiles, show `STALE` and block as `UNVERIFIED_MODEL`. Antigravity keeps the previous StarCrossing domain. Offline preview is unaffected.

Do not copy a replacement digest without rechecking the executable, billing, profile, sandbox and mandatory policies. A temporary CODEX_HOME may not see host rules. If effective loading is uncertain, stop at preflight and keep that target unconfirmed. Review the [security boundaries](docs/security.md) first.

Consumers should handle incomplete or conflicting reports as non-success. Codex `response` and successful host output files preserve all completed messages in order. Summary fields may now be null when absent. Use `token_coverage` to distinguish reported subtotals from complete coverage. History records need no rewriting. See the [result contract](docs/configuration.md#results-and-usage).

## Cutover

1. Identify the old executable, project instructions, scheduled invocations, custom state paths, CLI profiles and working directories. Stop old dispatches and wait for children to finish. Keep the previous environment intact for rollback. Avoid mixing launchers in one workspace.
2. From the new checkout install locally. Run the executable by its full path until the active environment is clear.

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install .
   .venv/bin/starcrossing --help
   .venv/bin/starcrossing --config starcrossing/default.toml doctor
   .venv/bin/starcrossing --config starcrossing/default.toml routes
   .venv/bin/starcrossing --config starcrossing/default.toml --route-profile preview run --route research --prompt-file examples/research-task.txt --dry-run --json
   ```

3. The example needs the source checkout. The wheel excludes examples and the Skill. The preview overlay changes only research and develop. Dry run skips prompt contents and never proves live readiness. For a new user file, run `.venv/bin/starcrossing init` once. Start with the new template. No previous config, verification, history, credentials or account data are imported automatically. Recreate routes and targets one at a time. The private legacy schema may be rejected. Even a structurally compatible old model stamp is stale because confirmation is now scoped to StarCrossing. Independently recheck the provider, charges, CLI, model, isolation and write permissions before following the [confirmation procedure](docs/configuration.md). Keep unverified targets blocked.
4. Test the unmodified `research` route without the overlay. With the shipped template it exits 2 with `UNVERIFIED_MODEL`. The initial `develop` route requires separate paid consent even for a dry run. Never add flags merely to pass a check.
5. After review, update scripts and controller instructions to the new command and chosen configuration. Use the source Skill only where separately approved. CLI installation does not modify the older Skill. JSON keys including `verified_by_dispatch`, error codes including `DISPATCH_BUSY`, and generic dispatcher terminology remain stable.
6. For rollback, stop all new jobs and restore the prior command and prior config together. Use the new environment's interpreter to uninstall only `starcrossing`. Keep configuration and logs private. See [cleanup](docs/installation.md).

## Coexistence and limits

Both depth variables must be absent or exactly `0`. A child receives both set to `1`. Never clear them to force nested execution. These variables depend on a cooperating launcher and environment.

Real subprocess launches take nonblocking `dispatch.lock` locks in the selected state directory and all three default directories above. Controlled writes additionally take `workspace-<hash>.lock` using the resolved workspace path. The same lock protocol covers the Antigravity usage subprocess. Lock files and private directories can be created in the legacy locations even on a clean installation. A busy or unsafe lock blocks launch. Do not delete locks while either program may be active. Normal previews do not acquire locks or create state.

History stays separate. The new CLI rejects the legacy default directories as explicit history targets. It cannot discover a legacy process using an unrelated custom state root. Coordination requires the same user, HOME and filesystem lock namespace. Two old installations do not gain mutual exclusion from the new program. The original observer or direct third-party CLI may bypass the protocol. Stop those processes before switching. Do not rely on separate environments, renamed paths, network mounts or the depth marker as a security boundary.

## Resource overview

Scripts using `status --refresh --allow-network` now receive REFRESH_SCOPE_REQUIRED (exit 2). Name one source. Use `status --refresh all --allow-network` only with explicit permission for every source. A still-expired response now waits one TTL before another ordinary read. Check the DeepSeek availability flag independently of balance.

Old TOML requires no changes and grants no persistent network access. Existing status JSON retains `starcrossing.status.v1` with additive fields. Use `sources` for per-source state and `status --offline --verbose` for the detailed inventory. Text columns have changed. Check `resource_format` before consuming new fields. Cached account data omits daily usage. Use the original explicit Codex command when an authorized fresh daily read is required. The standalone preview and exported files are not imported.

No execution history migration is required. Older builds may reject the new TOML tables. Keep the original configuration for rollback and remove only recognized caches with the new binary before uninstall if desired. See [configuration and compatibility](docs/resources.md).
