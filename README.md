# Orca Agent Bridge

**Windows x64**　[中文快速开始](docs/quickstart.md) · [English quick start](docs/quickstart.en.md)

**Antigravity 做主控，Orca 负责派单，Codex 执行和独立审查。** 这个本地项目把协作约定、派单检查和可选的 Windows 启动器放在一起。复制源码不会改变正在运行的环境。

**获取与参与**　[源码与校验](docs/release.md) · [变更记录](CHANGELOG.md) · [贡献指南](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [协作流程演进记录](docs/history.md)

**使用项目**　[Orca 多 Agent 编排指南](docs/orca-guide.md) · [五种派单样例](skills/orca-codex-orchestrator/references/dispatch.md) · [安装与回滚](docs/setup.md) · [路由与验证](docs/verification.md)

## 选择使用方式

| 需要什么 | 使用哪部分 |
| --- | --- |
| 约定范围、验收和回执 | 主控读 [orca-codex-orchestrator](skills/orca-codex-orchestrator/SKILL.md)，Worker 读 [orca-worker](skills/orca-worker/SKILL.md)，审查另用 [orca-review](skills/orca-review/SKILL.md) |
| 派发前发现漏项 | Antigravity 的 `PreToolUse` Hook 检查派单内容、显式模型和推理档位 |
| 给纯本地任务精简工具 | 可选的 Windows 启动器验证会话、派单和兼容性，默认 `observe`，保留完整工具 |

## 先选入口

**Windows x64 维护 CLI [v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) 已发布。** [下载便携 ZIP](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-win-x64.zip) · [校验下载和选择升级方式](docs/release.md#windows-维护包与发布验收)

1.1.1 修复守护进程启动链诊断漏报和旧版深路径升级故障，并改进目录短暂占用时的恢复处理。基础和随包路由仍为 **1.1.0**，插件清单为 0.1.0，默认策略为 `observe`。请手动下载并核验，工具不会自动更新。

| 当前环境 | 建议从这里开始 |
| --- | --- |
| 全新试用 | [临时目录试装](docs/quickstart.md)与[安装范围](docs/release.md#选择组件) |
| 已用通用安装器 | [诊断、预览和回退](docs/setup.md) |
| 已有固定入口和维护记录 | 在核验过的便携目录运行 `.\Bridge.cmd status`。只用新诊断时无需更新基础或退出应用 |
| 维护工具开发者 | 选择[完整公开源码](docs/release.md#完整公开源码)，另看其中的 `docs/installation.md` 和 `maintenance/CLI-PACK.md` |

仅核心源码 ZIP 不含 Windows 维护工具。完整树另提供 `README.en.md`、组件架构、兼容矩阵及恢复指南。避免用两套安装器管理同一套文件。

## 先在本地验证

从仓库根目录运行。基础检查需要 Python 3.11 或以上版本，只使用标准库。

~~~powershell
python -B -X utf8 -m unittest discover -s tests
~~~

有 Antigravity CLI 时可校验插件。具备 Windows 环境和本地依赖时可额外验证启动器。

~~~powershell
agy plugin validate . --strict --json
python -B -X utf8 scripts/verify_windows.py
~~~

Windows 测试使用临时用户目录、模拟的 Orca 派单和真实 Codex 本地配置接口。不会创建模型会话或发出真实派单。完整依赖和检查范围见[验证说明](docs/verification.md)。

需要机器可读报告时，用 `python -B -X utf8 scripts/verify_ci.py offline` 执行 Ruff、基础测试和隔离安装回滚。插件与完整 Windows 回归使用独立的 `integration` 入口。详见[持续集成与验收报告](docs/verification.md#持续集成与验收报告)。

要核对统计口径，可用 `python -B -X utf8 benchmarks/report.py benchmarks/example.json` 离线复算[五题配对基准](benchmarks/README.md)。示例为合成数据，仅演示缓存、并发等待、回执及正确率的计算。

## 先诊断，再预览安装

在仓库根目录运行只读检查。它不会启动宿主、加载账户、写缓存或尝试修复。

~~~powershell
python -B -X utf8 bridge.py doctor --home "$HOME"
~~~

退出码 1 表示存在阻塞或检查失败。已有旧启动器、个人 Hook 或同名技能时，保留现用配置，先看[诊断与排障](docs/setup.md#doctor)。宿主是否已启用仍需人工核对。安装预览与 doctor 共用所选组件的冲突检查。

~~~powershell
python -B -X utf8 bridge.py install --home "$HOME"
~~~

不带 `--apply` 只预览。可选 `--skills` 仅装三份技能，`--plugin` 仅装主控插件，`--with-runtime` 选择完整组合。安装器将主控插件与 Worker 技能分开部署，默认不构建启动器。已有同类 Hook、共享技能或自定义 Codex 启动命令的环境，请先看[冲突处理](docs/setup.md#已有协作配置)。不建议在同一主控中加载两套相同的派单规则。

[模型和技能配置](docs/setup.md#模型与配置)使用可选的 [TOML 示例](examples/config.example.toml)。默认不指定模型。

已有受管安装可用 `upgrade`、`rollback` 和 `uninstall` 维护。默认只预览。**没有上一版时，回滚会归档并移除当前安装。** 操作前请看[升级、回滚与卸载](docs/setup.md#回滚与更新)。

## 一次派单的过程

1. 主控确定范围、模型预算和验收条件，选择调查、方案、实施、独立审查或复审模板。
2. 明确只需本地文本和测试时写 `工具需求：local`，按模板声明能力范围，并用参数脚本的 `--local-title` 为每单生成独立标题。涉及联网、图片、浏览器、外部工具或需求不明时写 `工具需求：full`。
3. Hook 校验派单。开启可选组件后，启动器再核对 Orca 的任务、会话和工具兼容性。缺证据时保持完整配置。
4. Worker 按真实 Task 与 Dispatch 回执，分别报告执行状态和审查结论。主控检查证据并最终验收。

## 项目边界

本地测试覆盖安装、回滚、模拟派单和配置读取。此次发布未进行真实跨模型复验，项目没有承诺特定的 Token 或耗时收益。

代码、文档和图标采用 [MIT](LICENSE) 许可证，署名 databasestudy and contributors。重新分发源码或其中的实质部分时，请保留版权和许可声明。宿主程序、模型和服务遵循各自条款。项目不捆绑账号、访问令牌、业务代码、运行记录或预编译程序。部署时仍使用各工具自己的授权、审批、沙箱和项目规则。真实调用前先确认模型、额度和费用。

插件目录布局参考 [Antigravity 插件开发说明](https://antigravity.google/docs/build-plugins/)。本项目是独立的本地集成。
