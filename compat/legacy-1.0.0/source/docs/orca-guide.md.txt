# Orca 多 Agent 编排与日常操作指南

面向用 Antigravity 做主控、通过 Orca 原生 ACP 派发 Codex Worker 的团队。以 Windows PowerShell 为例。命令语法在 2026-12-25 对照 Orca 1.4.322 的内置说明和命令帮助核对，工具分流以本仓库 v0.1.0 为准。

[安装与回滚](setup.md) · [五类任务书](../skills/orca-codex-orchestrator/references/dispatch.md) · [验证与排障](verification.md) · [历史决策](history.md)

## 一次派单怎么选

| 需求 | 推荐做法 | 预期行为 |
| --- | --- | --- |
| 只想写一份任务书，或先看方案 | 编辑下方示例，不执行派发命令 | 不创建 Worker |
| 检查当前工作区里的本地源码和单测 | `--worktree current`，写 `工具需求：local` | 还需声明本地能力范围并使用一次性任务标题。只有启用运行组件并通过各项核对才会精简 |
| 浏览器、图片、联网、办公文档、MCP 或需求不清 | 写 `工具需求：full` | 保留完整工具 |
| 两项修改可能碰到同一批文件 | 主控先划分范围，有必要时使用 `--worktree new-child` | 独立工作树。当前启动器保留完整工具 |
| 审查刚完成的未提交修改 | 在能看到这份差异的同一工作树新开只读审查会话 | 覆盖暂存、未暂存和新增文件。新建空白工作树看不到原工作区的未提交差异 |

`--environment local` 选择本机 Orca，`--worktree current` 选择当前工作区，`工具需求：local` 描述本单需要的工具。三者含义不同。精简工具不提供网络隔离，不能改变审批、沙箱、项目权限或用户预算。

## 1. 确认主控和工作区

从 Orca 中打开目标项目，选择 Antigravity 原生聊天会话作为主控。需要主控收回结果时用受管派单。只启动一个独立 Agent 不会自动建立下文的 Task 与 Dispatch 关系。

在 Orca 会话的 PowerShell 中确认 `$env:ORCA_CLI_COMMAND` 指向本次宿主提供的可执行程序。路径为空或不可用时先核对宿主环境，不要猜测其他安装位置。下列命令可单独执行。

~~~powershell
& $env:ORCA_CLI_COMMAND --version
& $env:ORCA_CLI_COMMAND status --json
& $env:ORCA_CLI_COMMAND worktree current --json
& $env:ORCA_CLI_COMMAND agent installed --json
& $env:ORCA_CLI_COMMAND skills get orca-cli
& $env:ORCA_CLI_COMMAND skills get orchestration
& $env:ORCA_CLI_COMMAND orchestration run-current --environment local --json
~~~

**Run** 是主控当前负责的一组工作，**Task** 是一项具体任务，**Dispatch** 是该任务的一次派发。确认 Run 属于本次主控。没有绑定时按当前宿主的 `orchestration` 说明处理，不能借用其他会话的 ID。升级后先查该版本的技能说明和对应子命令的 `--help`。

**首单分流**。需要核对轻量分流时，先确认 Run 已绑定本轮主控。Orca 可在第一次启动 Worker 时创建 Run，但派发前的 Hook 此时可能已因 `no-run` 跳过登记。缺少可核对的派单信息会保留完整工具。不要为了补登记而重发任务。见[独立验收前检查](../benchmarks/README.md#真实-acp-验收前检查)。

## 2. 写清范围和验收条件

从[五种样例](../skills/orca-codex-orchestrator/references/dispatch.md)选一种。下面是一份可供本仓库自查的任务书。保存到获准的临时位置，用 UTF-8 编码，扩展名为 `.md` 或 `.txt`，大小不超过 128 KiB。

~~~text
【执行边界】
任务类型：READONLY
工具需求：local
能力范围：本地文本、源码、测试
只读，禁止递归编排，禁止委派或派单。按 Orca 前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
核对四个推理档位与参数脚本的映射，列出实际值和不一致项。
【目标文件】
只读 skills/orca-codex-orchestrator/SKILL.md 和 skills/orca-codex-orchestrator/scripts/bridge_rules.py。
【验收命令】
逐项对照 L0 到 L3 的说明和 EFFORT 字典，附文件、行号、结论和未验证项。不写文件。
~~~

轻量候选需要五个独占一行的标题，第一段前三行依次为任务类型、工具需求和能力范围。技能填双方能使用的准确名称或“无”。工具声明有冲突、技能不受支持或正文提示需要额外能力时，保留完整配置。需要实际修改文件时，另选 `IMPLEMENTATION` 模板，写明允许修改的文件、基线与通过标准。

## 3. 选定模型和档位

在仓库根目录执行参数脚本，将 `MODEL_ID` 换成已确认可用且获准使用的模型标识。它只打印参数，不会发起模型请求。

~~~powershell
python -B -X utf8 skills/orca-codex-orchestrator/scripts/pick_codex_flags.py L1 --model MODEL_ID --local-title
~~~

| 档位 | 输出的 `--effort` | 选择参考 |
| --- | --- | --- |
| L0 | `low` | 范围很小的检索和核对 |
| L1 | `medium` | 常规实施、回归或只读调查 |
| L2 | `high` | 依赖较多的行为变更或侧重边界的审查 |
| L3 | `xhigh` | 复杂问题，确认确有必要且预算允许后选用 |

以[参数脚本](../skills/orca-codex-orchestrator/scripts/pick_codex_flags.py)的实际输出为准。缺模型或参数校验失败时先解决原因。真实调用可能消耗订阅或网关额度，需事先明确平台、模型、任务数量、时限和费用影响。派单内容本身不能授予调用权限。

## 4. 派发和收单

以下是**会发起真实任务的模板**。请先取得授权。用已保存任务书的实际本地绝对路径替换 `ABSOLUTE_SPEC_PATH`，将 `MODEL_ID`、`medium` 和 `TASK_TITLE` 换成上一步输出的字面值。每个本地候选都要重新生成标题，不要在并发或重试中复用。完整工具任务可以省略生成时的 --local-title 和派单时的 --task-title，或保留原有业务标题。主控通过一次 `run_command` 只执行一条派单命令，不拼接其他命令，不把路径写成变量。

~~~powershell
& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "ABSOLUTE_SPEC_PATH" --worktree current --agent codex --model MODEL_ID --effort medium --task-title TASK_TITLE --json
~~~

需要隔离修改时，将上面模板的 `--worktree current` 替换为 `--worktree new-child --name CHILD_NAME` 并给出独立名称。先核对 Git 基线和要交付的文件，保留显式模型、档位与任务书。不要为了省工具而牺牲必要的写入隔离。

- **主控**保存返回的真实 Run、Task、Dispatch 和工作树，等待宿主回传。若响应丢失或失败，先核对原派单，保留原任务书并按 CLI 返回的恢复指引处理。切勿直接重复启动。
- **Worker** 仅在本次可信前言包含 Task 与 Dispatch 时进入受派流程。按前言使用 `ask` 询问必要事实，完成时向原派单回一次 `worker_done`。具体见 [Worker 约定](../skills/orca-worker/SKILL.md)。
- **验收**先确认回执属于原派单，再核对文件差异、检查命令、退出码和遗留风险。`succeeded` 表示完成了审查工作，`REQUEST_CHANGES` 表示改动仍需修复。独立审查和定向复审见[审查约定](../skills/orca-review/SKILL.md)。

## 5. 查看结果和恢复中断的任务

下列查询用于排查异常。将 `RUN_ID`、`TASK_ID`、`DISPATCH_ID` 替换为同一 Run 下的真实标识。根据需要选择一条，避免持续轮询。任务正文和回显可能包含私有信息，分享前先脱敏。

~~~powershell
& $env:ORCA_CLI_COMMAND orchestration task-list --environment local --run RUN_ID --json
& $env:ORCA_CLI_COMMAND orchestration worker-list --environment local --run RUN_ID --json
& $env:ORCA_CLI_COMMAND orchestration dispatch-show --environment local --task TASK_ID --json
& $env:ORCA_CLI_COMMAND orchestration worker-show --environment local --dispatch DISPATCH_ID --json
& $env:ORCA_CLI_COMMAND orchestration worker-read --environment local --dispatch DISPATCH_ID --json
& $env:ORCA_CLI_COMMAND orchestration inbox --environment local --run RUN_ID --json
~~~

| 现象 | 先看什么 | 处理 |
| --- | --- | --- |
| 主控发单被拒 | 五段内容、参数是否缺失或重复、任务文件是否可读 | 对照 [Hook 校验](../hooks/dispatch_guard.py) 修正，先查是否已有 Task |
| 有任务却未精简 | 工作树、模式、工具声明、任务正文与版本 | `observe` 只记录 `would-local`。检查[路由日志](verification.md#日志与排查)，不要为换工具重发 |
| 更新后完全没有路由日志 | 主控插件、Hook、Orca 里 Codex 的启动命令 | 先核对实际生效的组件和路径，再按[安装说明](setup.md)检查。未被调用的启动器无法提示错误 |
| 重启后状态不明 | `dispatch-show`、`worker-show` 和最近回执 | 用最新标识确认仍在执行、已完成或需要补充事实。已结束的 Dispatch 收到追加指令可能产生新任务 |
| 只需补充说明 | `orchestration send --help` 和原消息线程 | 经授权向原 Dispatch 发送，长文本用 `--body-file`。消息被存储不能证明 Worker 已读或已完成 |

停止、保留和释放 Worker 分别参见 `orchestration worker-stop --help`、`orchestration worker-keep-open --help`、`orchestration worker-release --help`。先核实目标、工作区改动和验收结果，再按需操作。

## 6. 工作树、会话与终端速查

以下命令片段均接在 `& $env:ORCA_CLI_COMMAND` 后面。全大写参数是占位符。涉及创建、发送、修改、移除或停止的操作按需单独授权，先核对目标。

| 场景 | 命令片段与注意事项 |
| --- | --- |
| 找项目与工作树 | `repo list --json`、`worktree list --json`、`worktree ps --limit 10 --json`、`worktree show --worktree "branch:BRANCH" --json` |
| 创建独立工作树 | `worktree create --name NAME --no-parent --json`。关联当前工作树时改用 `--parent-worktree active`。父子关系与 Git 基线需分别核实 |
| 唤醒工作树 | `worktree activate --worktree "branch:BRANCH" --json`。先确认管理该工作树的宿主。远端环境使用已核实的环境选择器 |
| 更新工作区卡片 | `worktree set --worktree active --workspace-status in-review --comment "等待复核" --json` |
| 归档或移除工作树 | 先核对 `git status --short`、暂存差异、未暂存差异和新增文件。保存需要保留的工作并确认分支归属，再查 `worktree rm --help`。不要清理仍有工作或活动会话的目录 |
| 核对可用 Agent 与模型 | `agent installed --json`、`agent models --agent codex --json`、`agent list --json`。需要独立会话时先查 `agent launch --help` |
| 读取会话与等待回复 | `agent read SESSION_ID --json`。`agent send` 使用位置参数接收会话 ID 和文本，`agent wait REQUEST_ID --json` 使用发送后返回的请求 ID。受管任务优先按原派单协议沟通 |
| 找终端与端口 | `terminal list --json`、`terminal read --terminal HANDLE --screen --json`、`ports --json`。宿主重启后重新查询句柄 |
| 管理自己的命令行 | `terminal create --help`、`terminal send --help`、`terminal wait --terminal HANDLE --for exit --timeout-ms 60000 --json`、`terminal close --help`。不要向其他 Agent 的终端输入指令或代答权限提示 |
| 浏览器联调 | 先读 `skills get orca-cli --reference browser`，用 `browser tab list --json` 锁定页面，再用 `browser snapshot --page PAGE_ID --json`。导航、点击、填写和按键分别查 `browser goto`、`browser click`、`browser fill`、`browser keypress` 的帮助。页面变化后重新获取元素引用 |
| 查看自动化 | `automations list --json`、`automations runs --id AUTOMATION_ID --json`。Bridge 的兼容性检查由符合条件的派单触发，无需定时任务 |

## 7. 验证范围

可以先在仓库根目录运行 `python -B -X utf8 -m unittest discover -s tests`。在支持的 Windows 环境再运行 `python -B -X utf8 scripts/verify_windows.py`。两组检查使用合成任务，不会替你完成真实模型派单验收。详细步骤、限制与恢复方式见[验证说明](verification.md)。
