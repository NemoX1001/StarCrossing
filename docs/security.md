# Trust and privacy boundaries

Use only trusted configuration, CLI binaries, search paths, proxy settings and accounts. Keep the configuration and state directory outside delegated workspaces. An editable config selects executable code and declares billing and permissions. Someone who can change it can also recompute a fingerprint. The application cannot verify your account, price, provider-side model identity or subscription terms.

## What the process enforces

- A preview target cannot start a CLI. An unconfirmed or stale real target is blocked even during preflight. A dry run never proves that an executable, credential, prompt file, real sandbox or network connection works.
- Execution requires explicit live permission and additional paid, argument or write permission where applicable. No automatic retry, fallback, privilege escalation or recursive model scheduling. Children inherit both current and legacy recursion markers. Nonblocking locks cover the configured state path and all three default roots. Writes also use workspace locks. See [migration](../MIGRATION.md) for custom legacy paths and coordination limits.
- Controlled writes require matching explicit workspace and scope paths, a Git marker, and bubblewrap. Existing hard links, nested mounts, special files and symlinked Git metadata are rejected. The marker check does not validate repository integrity. The launcher mounts the root read-only and binds the whole authorized workspace writable, overlaying existing Git metadata read-only. Some runtime paths are private writable mounts. Antigravity also denies command, MCP and URL tools through session settings. A native Codex reader relies on its CLI sandbox.
- Mount controls limit writes. Other readable host paths may remain visible, including original CLI homes. There is no network isolation, guaranteed read confidentiality, rollback or protection against hostile concurrent host modifications. Do not use production data. Use a dedicated, unprivileged environment containing only acceptable data.
- Timeout is 1–3600 seconds, default 120. The subprocess output limit is approximately 8 MiB combined. Cleanup targets the process group. Local input and filesystem operations are outside the subprocess timer. Only supply ordinary files and trusted output directories. An adapter or provider can impose lower limits.

## Codex policy visibility

The native and wrapped commands omit `--ignore-rules` and still set approval policy `never`. A non-interactive command cannot demonstrate that any user, project or organization execpolicy rule has loaded. In a wrapped invocation CODEX_HOME is temporary. Only regular, non-symlink `config.toml`, `<profile>.config.toml` and `models.json` files are selectively bound into it when present. No rules directory or login file is copied or bound into that temporary home. The host root remains read-only mounted, which does not hide readable files. Never put secrets in those configuration files.

Command tests check argument construction only. Independently verify required policy behavior with the installed CLI in its exact environment. Otherwise keep the target unconfirmed. Prior Codex confirmations must be reviewed again. Never relax the sandbox or add policy bypasses to make a target work.

From a source checkout, pin demonstrations with `--config starcrossing/default.toml`. The `preview` profile changes just `research` and `develop`. Use `--dry-run` for every preflight. It does not read task files. `usage --allow-network` permits an observation query only. It cannot prohibit network use by live children.

## Where data goes

| Channel | Exposure and precautions |
|---|---|
| Input | `--prompt` appears in shell history and process arguments. Prefer `--prompt-file`. UTF-8 input is limited to 256 KiB. Codex receives stdin. Antigravity uses `--print`, exposing the augmented task to process inspection even for file input. Its augmented argument is capped at 120 KiB. Task IDs are part of the prompt. |
| Child | Selected environment values include HOME, PATH, CLI home, locale, proxy and certificate settings. Only a declared paid API key variable is forwarded as a model key. Proxy URLs can contain credentials. Native CLIs can use their own accounts, logs and network services. |
| Output | stdout may include raw responses, task IDs, paths or balances. Treat it as sensitive and untrusted. Do not execute generated text. A successful `--output` writes a new file exclusively with mode 0600, relative to the caller. It is a separate host action outside the child's write scope. The file contains the full response, including all completed Codex agent messages. A conflict, mismatch or incomplete stream never authorizes a successful response file. |
| State | Real runs, including many refusals, store metadata in a private directory. Prompt, response, raw stderr and environment values are omitted. Task and workspace use unsalted SHA-256. Hashes can still correlate activity. Directory permissions must exclude group and others. Records and locks are private. Monitor `logging_error` separately. |
| Provider | A request may consume quota or money even if the CLI fails or times out. Never paste secrets, personal records or sensitive repository contents into prompts. Service retention and client telemetry are outside StarCrossing's control. |

`invoked` can reflect the wrapper alone. `actual_model` is CLI evidence only, never provider authentication. Even a successful protocol response leaves `task_success=null`. Review requested versus reported model, explicit tool failures, any changed files, and independent tests. When a CLI changes, keep its target unverified until its flags and event schema have been checked.

## Local reports

Reports contain aggregates, configured project codes and time boundaries. Even an alias or activity pattern can identify work. An explicitly requested account observation can expose percentages, reset times and daily totals. No raw events or monetary balances are included in the report. The embedded data is readable regardless of which tab is active. Keep the file private, check the destination directory and redact before sharing. A nested launch cannot create an HTML file or start an observer. Use trusted configuration outside the reviewed workspace. [Resource adapters and limitations](resources.md) describes the optional, unverified Codex observer.

## Private status data

Normal status can contact only sources explicitly enabled in trusted local configuration. Use `status --offline --json` for local controller reads. One-time refresh authorization requires exactly one explicit scope. The all scope can contact multiple services. Omission with --allow-network fails closed. An expired reply stays invalid during its TTL cooldown. Never treat balance, availability or cache freshness as authorization. Treat TOML as executable policy. A configured observer can run a program with the user's permissions. Validate the binary and its parent directories. A real observation may refresh login state or write vendor logs. No task consent follows from observation consent.

Protect the state directory on a local Linux filesystem. Snapshots contain resource levels, amounts, times and a local context digest. They are private plaintext. Owner-only permissions, size checks, directory locking and atomic replacement limit accidental damage. They cannot prevent modification by the same user or an administrator. Do not sync, publish or use these files to authorize work. Rotate the per-source context or clear before changing accounts. A changed credential under an unchanged profile is invisible to this tool. See [resource management](resources.md).
