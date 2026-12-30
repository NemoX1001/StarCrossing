<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/wide-dark.svg">
    <img src="docs/brand/wide-light.svg" width="236" alt="StarCrossing">
  </picture>
</p>

[English](README.md) · 简体中文

StarCrossing 为 Codex 和 Antigravity 提供统一的命令行入口。

- `status` 查看 Codex、Antigravity 的剩余额度和重置时间，以及 DeepSeek 余额。
- `run` 按本地配置将任务交给 Codex 或 Antigravity 执行，每次调用一个工具。
- `report` 按项目汇总工具上报的 Token 用量，可导出 JSON 或 HTML 周报。

## 快速体验

运行环境为 Linux 或 WSL，需 Python 3.11 或更高版本。在源码根目录运行以下命令即可查看模拟数据，无需安装、登录或联网。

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

以上为输出节选。进度条表示剩余额度。标有 `*` 的窗口可能共用额度。

## 安装与配置

当前为开发预览版。从源码根目录安装。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
starcrossing init
```

`init` 创建 `~/.config/starcrossing/routing.toml`，不会覆盖已有文件。[默认配置](starcrossing/default.toml)仅供预演。实际执行前，需单独安装并登录相应的 CLI，按[配置指南](docs/configuration.md#configure-a-real-reader)核验模型和权限。

查询账户额度前，请先[配置数据源](docs/resources.md)。离线安装见[安装说明](docs/installation.md)。

## 使用示例

### 预演任务分派

`--dry-run` 检查路由和权限，不启动外部工具，也不写入派发历史。以下两条命令均使用仓库中的默认配置文件。

`preview` 配置组将 `research` 指向演示目标 `demo`。预检通过后退出码为 0，以下仅列出部分返回字段。

```sh
python3 -m starcrossing --config starcrossing/default.toml --route-profile preview run --route research --prompt "Find the entry point" --dry-run --json
```

```json
{"execution_status":"SUCCESS","invoked":false,"task_success":null}
```

去掉 `--route-profile preview` 后，`research` 指向尚未核验的 `reader`。预期返回 `UNVERIFIED_MODEL`，退出码为 2。

```sh
python3 -m starcrossing --config starcrossing/default.toml run --route research --prompt "Find the entry point" --dry-run --json
```

### 查看额度与周报

<!-- offline-check -->

第一条命令只读取本地缓存。第二条命令展示一份模拟周报，需要系统提供 `Asia/Shanghai` 时区数据。

```sh
python3 -m starcrossing status --offline --json
python3 -m starcrossing report --demo
```

以下命令将模拟周报保存为 `demo.html` 并输出 JSON。文件已存在时请换用新文件名。

```sh
python3 -m starcrossing report --demo --html demo.html --json
```

<details>
<summary>比较 light 路由在两种配置下的结果</summary>

使用未修改的默认配置时，`light` 指向 `demo`，预检通过。

```sh
python3 -m starcrossing run --route light --prompt hello --dry-run
```

切换到 `conserve` 后，目标变为尚未核验的 `reviewer`。预期返回 `UNVERIFIED_MODEL`，退出码为 2。

```sh
python3 -m starcrossing --route-profile conserve run --route light --prompt hello --dry-run
```

</details>

<!-- offline-check -->

### 项目用量

在配置文件中[登记项目目录](docs/resources.md#project-mapping)，运行 `starcrossing report --period 7d` 查看最近七天的用量。工作目录必须精确匹配，子目录和工作树需单独登记。

项目用量仅汇总经 StarCrossing 分派的任务所上报的 Token 数，不含主控模型自身的请求。模拟周报中的加权占比不能用于推算实际扣费。

## 使用限制

- 调用方指定路由。额度不足或任务失败时，程序不会自动切换模型。
- 真实调用需要 `--allow-live`，付费目标还需要 `--allow-paid`。程序不强制执行预算上限。
- 默认禁用写入。部分隔离模式依赖 bubblewrap。Antigravity 的任务内容会出现在进程参数中。详见[安全边界](docs/security.md)。

## 开发与测试

安装 Git 后，在源码根目录运行离线测试。

```sh
python3 -m unittest discover -s tests -v
python3 -O -m unittest discover -s tests -v
```

[贡献指南](CONTRIBUTING.md) · [迁移说明](MIGRATION.md) · [报告安全问题](SECURITY.md)

## 许可证

代码和文档采用 [Apache-2.0](LICENSE) 许可。另见 [NOTICE](NOTICE)。

标志和插图适用[单独的授权条款](LICENSE-BRAND.md)。
