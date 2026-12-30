# Operator guide

## From a route to one CLI

Global options `--config PATH`, `--state-dir DIR` and `--route-profile NAME` precede the subcommand. A trusted, explicit config takes precedence over the user file, then the bundled [example](../starcrossing/default.toml). An unreadable explicit config fails. There is no automatic loading from the task directory.

1. The caller names a task type with `--route`, defaulting to `plan`. The program does not classify natural language.
2. Resolve a known route using the base table and any explicit profile. Profiles can only remap existing routes to existing aliases.
3. A run's `--model` alias or exact ID takes precedence. Even a manual override needs a valid route and profile.
4. Check recursion, billing declaration, preview restrictions, operator confirmation and capabilities. A dry run ends here. Real launches require additional consent and available credentials where configured.
5. A real run locks the state directory, reads the prompt and prepares the adapter and isolation. One child runs with a time and output limit. The parser checks completion, denials and model mismatch. A separate process or reviewer must verify the work.

Use `routes`, `models`, `route-profiles` and `quota-policy` to inspect the effective configuration. `selection.source` is `base`, `route_profile` or `explicit_model`. A profile never grants a capability.

From the source root, use the following pinned preflight even if a user configuration exists.

```sh
python3 -m starcrossing --config starcrossing/default.toml --route-profile preview run --route research --prompt hello --dry-run --json
```

Only `--dry-run` requests preflight. It skips prompt-file contents, live credentials, process startup and history. The bundled `preview` overlay changes only `research` and `develop`. It does not affect `audit` or preempt a manual override. An exit of 0 here only proves a local plan was accepted.

## Configure a real reader

Use `starcrossing init`, then edit the generated TOML outside any delegated workspace. Keep the whole file under your control. The following are illustrative values to replace in the existing reader table. Do not append a duplicate table.

```toml
[models.reader]
id = "your-model-id"
provider = "openai"
adapter = "codex"
executable = "codex"
profile = "your-profile"
paid = false
readonly = true
write = false
verification = "UNVERIFIED"
```

1. Install and authenticate your chosen CLI separately. Confirm the executable path, billing terms, model ID and profile. Only use `paid = false` when you have confirmed that a separate per-request charge is not expected. When in doubt mark it paid and select the matching bubblewrap isolation.
2. Check your installed CLI's help against the adapter's flags. Outside StarCrossing, independently validate the precise target on a disposable, non-sensitive Git workspace, subject to your own provider permissions and costs. Check the expected read result, denial of unauthorized writes, CLI event format and reported identity if available. Review the isolation setup separately. If you cannot establish the capability, keep it unverified. A response alone cannot establish the provider's actual model.
3. Run `starcrossing --config "$HOME/.config/starcrossing/routing.toml" fingerprint --model reader`. This local command computes a StarCrossing-specific digest of every model field except verification. It does not contact a provider or perform a test. After the independent checks, copy the entire `sha256:…` string into the reader's `verification` field. `models` should show `CONFIRMED`. The digest records an operator decision. It is neither a signature nor a remote attestation.
4. Check the plan first. Only run the second command if you intend to send the task to that provider. Replace the paths with an existing scratch repository and a non-sensitive UTF-8 file.

```sh
starcrossing --config "$HOME/.config/starcrossing/routing.toml" run --route research --cwd /path/to/scratch --prompt-file /path/to/task.txt --dry-run --json
starcrossing --config "$HOME/.config/starcrossing/routing.toml" run --route research --cwd /path/to/scratch --prompt-file /path/to/task.txt --allow-live --json
```

Codex no longer receives `--ignore-rules`. Approval policy `never` keeps the CLI non-interactive. Check mandatory rules in the precise execution environment before confirming, especially with the temporary CODEX_HOME. If you cannot verify their application, leave the target unconfirmed. Earlier Codex fingerprints are stale. See [policy visibility](security.md#codex-policy-visibility).

Model table changes invalidate confirmation. Executable bytes, account selection, PATH resolution and external CLI profiles can change without changing the digest. Revoke confirmation by setting `verification = "UNVERIFIED"` and repeat independent checks after these changes. Placeholder IDs beginning with `replace-` cannot be confirmed for execution. A named model alone confers no permission.

## Adapter and capability fields

| Field | Meaning |
|---|---|
| `version` | TOML schema integer 1 |
| `id`, `provider` | Unique target ID and lowercase provider label. IDs cannot shadow other aliases. |
| `adapter` | `preview` has no executable. `codex` and `antigravity` implement subprocess protocols. |
| `executable`, `profile` | Trusted command name or absolute path, no shell expression. A Codex profile name is required. Antigravity uses its own CLI context. |
| `paid`, `api_key_env` | A paid target requires `--allow-paid` on every run, including dry runs. An optional environment variable name ending in `_API_KEY` is allowed only on paid targets. Never put its value here. |
| `readonly`, `isolation` | Read permission is explicit. Antigravity requires `bwrap-readonly-v1`. Paid Codex requires `codex-bwrap-readonly-v1`. Other Codex readers without this field use native read-only mode. |
| `write`, `write_isolation` | Default false. When true require `bwrap-workspace-v1` for Antigravity or `codex-bwrap-workspace-v1` for Codex. Remove the write isolation field when false. |
| `verification` | Unverified or the exact operator-reviewed fingerprint. Changing write capability requires fresh confirmation. |

DeepSeek uses the Codex adapter with a separately configured compatible profile. Its provider label requires paid mode. The wrapped CLI uses a temporary CODEX_HOME with selected configuration filenames only. A target requiring login material unavailable there may fail. Do not weaken isolation to work around this.

Antigravity uses plan mode for reads and accept-edits mode for writes. It requires `--allow-prompt-argv` in addition to `--allow-live` because it receives the task in arguments, including with `--prompt-file`. See [privacy](security.md).

### Controlled writes

Only enable writes after reviewing the full target and testing protection of existing Git metadata, outside files and read-only paths in a disposable environment. Use a dedicated Git scratch copy. Set the target's write fields and repeat the independent validation and fingerprint process. This preflight example assumes a confirmed paid builder with write support.

```sh
starcrossing --config "$HOME/.config/starcrossing/routing.toml" run --route develop --cwd /path/to/scratch --allow-paid --allow-write --write-scope /path/to/scratch --prompt-file /path/to/task.txt --dry-run --json
```

For an intentional real invocation remove `--dry-run` and add `--allow-live`, plus argument consent for Antigravity. The write scope is the entire root. Review diffs, tests and outside guards independently. There is no automatic rollback.

## Results and usage

`run --json` returns a structured result. Check `execution_status`, `error_type`, `invoked`, `requested_model`, `actual_model`, `usage` and `task_success`. Null values represent absent evidence. `exit_code` belongs to the child. The command exits 0 for a successful preflight or protocol response, 2 for refusals, errors, partial results, timeouts or cancellation. Invalid syntax goes to stderr. For operational failures before a run, JSON may contain only status and error type. `history --summary` counts local invocations, not provider billing events.

### What the output represents

- `invoked=true` records a local subprocess invocation. A wrapper may fail before the model CLI starts. It cannot establish a provider request or charge. `task_success` stays null. Review the work independently.
- Codex expects a single turn. A start event may be absent. If present it must precede the work. Started or updated items need an ID and a matching completion. At least one nonblank agent message and exactly one turn completion are required. After completion the only accepted event shape is `{"type":"metadata","model":"..."}` with no other fields. This legacy report envelope carries no work or output. Other trailing events cannot produce success. Explicit errors and denials remain failures.
- An item retains its type across start, updates and completion. A conflicting type, repeated start, repeated completion or reopening a completed ID yields a non-success result. Pending, queued, running or in-progress items cannot signal completion. Standalone completed messages without an ID remain supported.
- Codex errors are classified from stderr and explicit error fields in parsed events. Command arguments, successful tool output, agent prose and malformed stdout do not establish an account failure. A nonzero exit or an explicit tool failure still prevents success. A quota error is a diagnostic signal only. Check account limits independently.
- Codex `response` is the ordered text of completed agent messages joined by one newline, including intermediate remarks and blank messages. No final-message heuristic is used. Antigravity returns its trimmed result text. `--output` saves the successful response itself, without a JSON wrapper or an added newline, to an exclusive new host file. Partial text on stdout must not be treated as success.
- `requested_model` is the configured ID. Codex report evidence is limited to the event-level `model` on completed agent messages, the completed turn and the label-only trailing envelope. Antigravity accepts the terminal result object's `model` only. Initial selections, start events, tool properties, request fields and prose can echo user choices. They are not reports. Missing, empty or whitespace-only labels become null. Repeated identical labels agree. Conflicting reports fail with `MODEL_CONFLICT` and no selected actual value. A single different label on an otherwise successful response yields `MODEL_MISMATCH`. Neither case creates an output file. CLI evidence cannot authenticate the provider.
- `history --summary` includes only invoked records in token subtotals. Each of `input_tokens`, `output_tokens`, `cached_input_tokens` and `total_tokens` uses its own nonnegative integer reports. A zero is preserved. Missing components are null, and `tokens` itself is null when none of the four fields was reported. Compare each `token_coverage` count with `calls`. A smaller count means a partial subtotal or no evidence. Never add cache or reasoning figures into the total. The tool does not reconstruct charges or rewrite older records.

`quota-policy` is offline. The `usage --allow-network` permission applies only to observation queries. It does not control the network used by a live task. The following commands are separate from routing and may contact account services. They show account data on stdout. Use them only when authorized.

```sh
starcrossing usage --provider antigravity --allow-network
starcrossing usage --provider deepseek --allow-network
```

The Antigravity observer invokes `agy usage --json` using the absolute path in `observers.antigravity.executable` when set, otherwise from PATH for one-time requests. The DeepSeek observer uses `DEEPSEEK_API_KEY` for a fixed HTTPS balance query with redirects disabled, independently of model-specific key names. Read all entries in `balances` (decimal strings). The legacy `balance` and `advisory` describe entry zero only on success. Per-row `advisories` use the first matching DeepSeek policy group on full success. The OpenAI observer returns `UNSUPPORTED` until configured. See [resource reports and consent](resources.md) for the Codex account adapter. Unknown or unsupported usage exits 2. These queries do not generate tasks.

Set optional `reserve_5h` or `reserve_weekly` fractions from 0 to 1 on matching Antigravity bucket groups. Replace sample bucket names with those from your CLI. DeepSeek groups may have nonnegative `min_reserve_cny` and `daily_observation_limit_cny`. The latter is displayed only. A USD balance is never compared with a CNY reserve. There is no spending ledger, automatic quota polling, budget enforcement or fallback.

## Optional status settings

The commented example at the bottom of `starcrossing/default.toml` is disabled. Read [the authorization table](resources.md) before adding any source. Only enable this in an operator-controlled TOML outside untrusted projects. Do not use a supplied project file for persistent permission. No API key belongs in the file. Bare `status --refresh` uses existing grants only. With `--allow-network`, explicitly name one provider or all. See [the request table](resources.md) for expired replies and availability flags.

## Extending

Add models and route mappings in TOML for compatible protocols. A different protocol requires code review. Add an adapter with a command builder and conservative parser, register it in `dispatch.ADAPTERS`, extend the config validator, gate and execution branch, define its isolation and credential handling, then add synthetic success, denial and cleanup tests. The loader does not import code named by arbitrary TOML values.
