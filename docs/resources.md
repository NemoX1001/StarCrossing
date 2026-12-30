# Local reports and resource observation

## Everyday overview

Use `starcrossing status --demo` for fixed synthetic data. Optional scenes are `normal`, `low`, `partial`, `history` and `empty`. This mode ignores personal settings, CLI discovery, history and cache. It never reads a user snapshot. Add `--json` for the same data or `--verbose` for detail. Global `--config`, `--state-dir` and `--route-profile` precede the command. A route overlay is incompatible with the synthetic demo.

| After `starcrossing` | Effect |
|---|---|
| `status --offline` | Cache only, even with persistent permission. Incompatible observation flags fail closed. |
| `status` | Read all local snapshots. Only explicitly opted-in sources can refresh on a miss, reset or expiry. |
| `status --refresh` | Force just the persistently enabled sources. Without permission this exits 2. |
| `status --refresh antigravity` | Force only this source if already authorized. All other sources stay local. |
| `status --refresh deepseek --allow-network` | Explicit single-use permission for DeepSeek. Use `codex` or `antigravity` for a different source. |
| `status --observe-codex --allow-network` | Existing one-time Codex command, equivalent to a named refresh with consent. |
| `status --refresh --allow-network` | Rejected before observation, even with persistent permissions. Specify the intended scope. |
| `status --refresh all` | Force only existing persistent grants, like the unnamed flag. |
| `status --refresh all --allow-network` | **Broad one-time grant** for all three, including PATH-based agy and the balance adapter. An unconfigured Codex is skipped. Prefer a named source. |
| `status --clear-cache` | Local removal of recognized source snapshots only. No history deletion. |

No polling, service or automatic retry. A single status command checks each selected source at most once, serially. One observation may involve multiple protocol or network requests. Explicit `usage` and `report` neither read nor populate this cache. Their own consent rules still apply. No consent follows from CLI presence or credentials. No resource command grants permission to launch a model.

### Optional trusted TOML

Merge only the tables you need. Paths are examples. Verify the real executables separately.

```toml
[observers.codex]
executable = "/opt/tools/codex"
reserve_weekly = 0.25

[observers.antigravity]
executable = "/opt/tools/agy"

[resources]
ttl_seconds = 300
auto_refresh = []
contexts = {codex="slot1", antigravity="slot1", deepseek="slot1"}
```

To explicitly opt in to future on-demand Codex reads only, set `auto_refresh = ["codex"]`. The complete list of allowed names is `codex`, `antigravity`, `deepseek`. Each enabled source requires a non-identifying context label and each CLI needs its absolute observer path. Return to `[]` to revoke persistent access. This applies to all normal status invocations using that file, including `--json` and `--verbose`. Use a separate trusted file for unattended callers. The DeepSeek adapter uses only the existing environment key at authorized query time. Never put a secret, identity, key hash or email in a label.

**Before switching a login, key or account**, change the corresponding label to a new value, clear the cache or use a different private state directory. The tool checks the declared scope, resolved home and configuration path, CLI location and file metadata, applicable observer, targets, routes and quota policy. It cannot detect an in-place account change with unchanged local scope. No login files or secret values are inspected for cache matching. Context mismatch hides the previous snapshot. One file per source is replaced on the next attempt.

### Time, privacy and errors

The default cache is `~/.local/state/starcrossing/resources-v1/` under the selected state root. Each source owns one minimal JSON file. Directory mode is 0700 and files are 0600 on local Linux storage. Temporary files are flushed before atomic replacement. Refresh and cleanup use a nonblocking directory lock. A concurrent writer gets `RESOURCE_REFRESH_BUSY`. Offline readers may see the preceding complete file. Different state roots do not share caches. Existing execution locks also protect live reads. Store no raw account payloads, daily series, group labels, credentials or task content here. Corrupt files, links and unsafe permissions are rejected. Inspect damaged files locally before manual cleanup. Uninstall does not delete state.

TTL accepts integers from 1 through 86400 seconds. Age starts at the successful reading. At age **equal to** TTL, freshness ends. Any known reset at or before display time invalidates that source even sooner. A failed attempt keeps the last usable data as history. Ordinary refresh waits one TTL from a failed attempt. Crossing a reset after capture triggers immediate refresh on the next authorized check. If the new response is already expired at capture, it stays RESET and unusable. Only that source waits one TTL from the latest attempt before ordinary refresh. An explicitly authorized forced refresh can bypass the wait. A future timestamp is unsafe. Check the system clock before a forced refresh. A partial read with usable rows replaces the projection, reports PARTIAL and exits 2 on that request. A fresh quota and failed daily query remain independently interpretable.

Read `origin`, `authorization`, `last_attempt`, `last_success`, `age_seconds`, `ttl_seconds`, `last_result`, `last_error` and `issue` for each source. Times are UTC. `freshness` distinguishes EMPTY, FAILED, FRESH, HISTORY, STALE, RESET and CLOCK_SKEW. `valid` describes time validity, `complete` also requires a successful result. Neither implies a confirmed pool or execution capability. `last_error` describes the last attempt and clears on success. `issue` can also describe a rejected request or a local storage problem. Exit 2 signals an invalid, denied, busy, failed, incomplete or damaged operation. Read remaining sources even then. An offline display or demo can exit 0 with missing or historical readings.

### Display and machine contract

Bars show **remaining** capacity. LOW (red) is strictly below a configured reserve. NEAR (yellow) spans the reserve through five percentage points above, inclusive. OK (green) is higher. The five points are a display margin only. No threshold gives NEUTRAL. UNKNOWN (cyan) and historical values (gray) are not recommendations. Unknown time is `?`. Use `--ascii` for plain characters. Non-UTF-8 terminals fall back automatically. Piped output, `NO_COLOR` and dumb terminals disable color. Verbose mode includes observed and attempted instants, absolute UTC resets, balances, configured model aliases, paths' discovery status, routes and permissions. A narrow screen wraps detail.

The existing `starcrossing.status.v1` object adds `resource_format = starcrossing.resources.v1`, `sources`, `as_of`, `demo`, `verified_model_links`, `assignment` and `automatic_routing`. Controllers should request `status --offline --json`, check each source separately and never interpret cached results as live. `account` remains the Codex view. An explicit read exposes the current account response, including daily fields when available. Cached readings expose `daily.state=NOT_CACHED` and historical readings use `account.status=HISTORICAL`. When a fresh observation fails, the previous usable rows can still be found under `sources.codex.data`. `advice` concerns Codex only. A stale snapshot can produce `STALE_SNAPSHOT`. A controller may discuss a manual option on request. No model or account is changed.

- Codex P numbers denote response-local pools. Durations are minutes. The window checks below apply.
- Antigravity `usage` keeps the flat `quota_remaining` array and adds `groups[].buckets[]`. Status uses `sources.antigravity.data.groups[].windows[]`. G identifies a supplier group in that snapshot only. W identifies equal bucket IDs in the snapshot. The same W can occur more than once. Neither proves a shared pool. The asterisk marks a suffix hint only. No stable model binding is established. `binding` is USER_CONFIG, UNKNOWN or AMBIGUOUS. Ambiguous IDs yield no reserve conclusion. Never add rows or multiply one allowance by the number of aliases.
- DeepSeek `data.balances` retains separate CNY and USD rows. Amounts use nonnegative decimals with up to 16 integer and 12 fractional places, with no rounding. Strings must use ordinary decimal notation. Unsupported and invalid rows are counted. Mixed results are partial. No supported rows gives UNKNOWN on usage. `split_matches` compares gift plus top-up with total exactly. UNAVAILABLE flags a false provider availability flag even with a positive balance. WAS UNAVAILABLE describes the last historical observation only. FRESH describes the reading age. Balance does not indicate weekly spend or ability to run. The legacy numeric first-row field can lose precision.

### 中文速查

`status --demo` 只用合成数据。`status --offline --json` 适合主控读取旧快照。进度条指剩余量，灰色历史值不能作为实时分工依据。逐来源看时间与错误。G 和 W 只在当前快照内有效，星号表示周期来自后缀提示。没有模型归属证据时不要推断共享池。低于保留线显示 LOW，从保留线至高出五个百分点显示 NEAR。余额按币种分列。

默认缓存 300 秒，到点或任一明确重置时刻即失效。仅在有明确授权的主动查询时刷新。单次指定来源可用 `status --refresh codex --allow-network`。省略来源再加网络授权将被拒绝。仅在明确授权全部来源时使用 `status --refresh all --allow-network`。新响应已经过期时仍为 RESET，普通查看从最近尝试起等待一个 TTL，授权手动强刷可提前。DeepSeek 不可用时保留各币种余额并显示 UNAVAILABLE，历史值显示 WAS UNAVAILABLE。长期授权需明确填写 auto_refresh 列表、对应的 contexts 代号和适用的绝对程序路径。改回空列表即可停用。更换登录或密钥前，更新代号、切换独立状态目录或用 `status --clear-cache` 清理。程序不会检查凭据变化。卸载保留数据。

## Offline commands

`starcrossing status --offline --verbose` inspects configured targets, declared billing, PATH discovery and route selection. PATH discovery does not run the listed program. Add `--json` for structured output. `starcrossing --route-profile conserve status --offline --verbose` shows effective routes for that overlay. Existing configurations need to add the section below manually, with a known target and existing route.

```toml
[route_profiles.conserve.routes]
light = "reviewer"
```

First compare the two light preflights in the [README](../README.md). Do not grant paid, live, task argument or write permission merely to pass preflight. A shared group or unknown pool relationship cannot establish savings. The bundled reviewer is unconfirmed. Antigravity also needs argument consent before a real run. Use the separate [operator procedure](configuration.md) for confirmation.

`starcrossing report` uses the last 168 hours, equivalent to `--period 7d`. Alternatively select a Monday with `--week YYYY-MM-DD`. The Asia/Shanghai bounds include the start and exclude the end. Use `--state-dir` before the subcommand to select an explicit metadata directory. Missing history is read as empty. `report --demo` instead uses a fixed fictional week without loading local history or account settings. Do not combine a demo with observation flags.

Add `--html new-file.html` to create a new private file and `--json` to print the same snapshot. A file that already exists is refused. The page uses only local styles, inline art and optional view controls. Static readers can review the baseline without executing scripts. No live update occurs. Period boundaries, generation time and account observation time have distinct meanings. Avoid sharing real reports without review.

## Project mapping

Add the following optional table to the trusted TOML, replacing paths with explicitly chosen complete, existing directories. Use short, non-identifying aliases of up to 24 letters, digits, underscores, dots or hyphens. The key unassigned is reserved. Increase the positive integer version after any mapping change.

```toml
[projects]
version = 1
roots = [
  {code = "A", path = "/example/root"},
  {code = "A", path = "/example/root/subdirectory"},
  {code = "B", path = "/example/worktree"}
]
```

Each resolved path is hashed as in the existing history writer, then compared for exact equality. No search, parent inference or content inspection. A link resolves to its target. Conflicts or missing matches stay unassigned. Unresolvable roots are counted. Register subdirectories and worktrees separately. The selected mapping is applied to the whole report period. It cannot reconstruct moved directories or establish which files were actually worked on.

## Optional Codex account source

This independent source needs no corresponding Codex execution target. Keep the other required route and model tables. Use only a trusted, separately verified absolute path to the official codex executable in the intended login environment. Replace this placeholder before use. The optional weekly reserve is a fraction from 0 to 1.

```toml
[observers.codex]
executable = "/example/bin/codex"
reserve_weekly = 0.25
```

The next examples **may contact an account service**. They are outside the offline walkthrough. Choose one only after separate authorization. Each invocation requests a fresh observation. There is no background collector.

```sh
starcrossing usage --provider openai --allow-network
starcrossing status --observe-codex --allow-network --json
starcrossing report --observe-codex --allow-network --html observed.html --json
```

The adapter starts one app-server in a temporary working directory using the operator's CLI home. After initialization it requests account/rateLimits/read and account/usage/read over stdio. It requests no threads, tasks, reset or account changes. No API key is explicitly passed. The CLI can read its own settings and credentials, refresh authentication and log locally. Use a trusted HOME, PATH, proxy and profile. Observation does not constrain another command's network access. The current integrated build was exercised with synthetic responses. It may fail on real versions or accounts.

A nonempty limit map takes precedence over the compatibility view. Pool numbers are local to a response. Only a single identifiable weekly window drives the weekly message. Percentages, known durations and optional reset times are independent observations. Unknown reset times remain unknown. Below means strictly below the threshold. A failed or incomplete observation can exit 2 with useful partial data. Inspect window_state, daily.state and errors separately. Missing days, invalid dates and duplicate dates never become zero. The observer keeps validated source days separate from the report period. It does not assume the provider's time zone, draw a weekly curve from an isolated day or reconcile the account series with task records. The demo explicitly defines its own time zone.

Antigravity and DeepSeek also retain separate opt-in usage commands. The HTML does not import their balances. Additional pools and assignment simulations appear only in the demo.

### When a weekly comparison is possible

Status and report share the Codex comparison rules. Status also checks cache age, failed refreshes and resets at display time. One 10080-minute window and a complete pool view are required. A known five-hour window can coexist. Empty pools, unknown durations, invalid measurements and competing weeks suppress the weekly reading and comparison. Check `advice.reason` and the normalized `account.windows` details, even on exit 0. A successful read may contain an expired window.

The observer compares the reset instant to the timezone-aware `account.observed` instant. Report generation time and calendar boundaries do not enter the decision. Each window carries `reset_state`:

| Value | Interpretation |
|---|---|
| FUTURE | Reset after observation |
| UNKNOWN | Field absent. No timer or expiry claim. An otherwise valid window remains eligible |
| EXPIRED | Reset at or before observation. This reading is for review only |
| INVALID | Explicit value is not a supported positive integer Unix timestamp in seconds, including explicit null |
| UNCOMPARABLE | A reset was supplied but the observation time is missing, invalid or lacks a UTC offset |

When the scope is uncertain, `weekly` and `below_reserve` are null and the action is `CHECK_SCOPE`. A missing threshold alone keeps an identifiable reading with reason `NO_RESERVE` and no comparison. Partial quota data can exit 2 with details. A daily failure alone can also exit 2 but leaves an independent valid comparison intact. The action never invokes a target.

## Reading the snapshot

- The version is `starcrossing.report.v1`. Controller, dispatch and account are independent. A controller with no verified feed is NOT_CONNECTED. No Hook is registered or enabled. Dispatch with no observed attempts is NO_EVENTS. NO_USAGE and UNASSIGNED_USAGE distinguish missing measurements from missing attribution. For attributed usage, aggregate PARTIAL means fewer attempts qualify for weighting than were made. All four displayed fields can be present. Check execution outcomes separately.
- Dispatch uses local start time. Records include non-starts, while attempts include only invoked processes, even when a wrapper failed. Protocol success is not project acceptance. The mean, median and nearest-rank P90 include failed attempts. Previews, invalid candidates and events outside the period are counted separately when visible to the reader. Missing logs cannot be counted. Actual request targets use ordinal labels within the snapshot. Controller attempts in the example belong to the supplied fixed week.
- Coverage counts and subtotals are independent per field. The terminal lists input, cached input, output and total for each project and the overall group. Each fraction counts attempts reporting that field over attempts in the group. A partial subtotal includes only reporting attempts. Missing values are null and appear as 未上报. A reported zero counts toward coverage. Cached input is shown separately and never added to input. A missing total stays missing. Each share includes unassigned projects in the corresponding denominator. If the denominator is zero, the share is null. The sample rate version, speed, unit and model table apply only to fictional requests. Each eligible request contributes (uncached input × input rate + cached input × cache rate + output × output rate) / 1,000,000. Decimal points are serialized as strings. Shares are percentages. Calculations precede grouping and display rounding. Total tokens and reasoning tokens are not charged again. Contradictory sample counters are excluded from token and weight totals.
- The report checks the alternative `conserve / light` route for target confirmation, permission requirements and pool relationships. These warnings describe that option even when the recorded task used the base route.
- Existing history lacks verified model identity, speed and cache conventions. It cannot produce weights or uncached input by subtraction. No project-level subscription meter is available. Never multiply a weight share by account depletion. Assignment trials only change the displayed scenario. They cannot predict quality, charges or remaining time.

## 中文操作要点

在本机可信 TOML 中单独增加 projects 或 observers.codex 表。项目代号会出现在报告中，请使用无个人含义的短代号。每个完整工作目录均需登记，不能用父目录覆盖旧记录。修改映射时递增版本号。周一零时至下一周一零时按北京时间左闭右开，滚动窗口为最近 168 小时。

日常只读缓存用 `status --offline`。普通 `status` 默认离线，若主动配置了 auto_refresh 则按来源检查时效并可能联网。手动观察前核实官方程序和登录环境。本版尚未验证真实账户。不要为通过检查追加付费或执行授权。报告缺项保留为空，项目权重只在合成示例中可用。切换模型和分工滑块只显示预计算场景，不会改写配置。

终端分别展示合计及各项目的输入、缓存输入、输出和总量。覆盖数按各项上报次数除以组内尝试次数展示，部分覆盖只列已报小计。缓存输入单列，缺少总量时保持空值。已归属用量的汇总状态 PARTIAL 表示计权条件未全部满足，即使四项都齐全也可能出现。协议成功与独立验收分开判断。备选路由 conserve / light 的提醒只针对该分工方案。

仅在周窗口唯一且资源池信息完整时比较保留线。重置时刻早于或等于账户观察时刻，读数仅供复核。缺少重置字段显示未知，明确传入空值或非法值则按无效处理。未设置保留线时保留有效余量，不判断高低。退出 0 仍需查看 advice.reason，退出 2 时分开查看额度和日用量。
