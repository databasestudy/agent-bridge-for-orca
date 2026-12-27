# 路由与验证

[平台范围、依赖和源码校验](release.md) · [五题离线基准与异常样本](../benchmarks/README.md)

## 1.1.0 命令行在线切换

维护包独立于源码插件。运行 `py -3.12 -I -S -B -X utf8 -m unittest discover -s maintenance -v` 覆盖基础升级、独立路由包、已绑定会话、并发读写和故障恢复。跨进程用例以管道同步真实 Windows 进程，模拟升级中断，未启动真实模型或派单。读写测试只针对临时合成目录。

在便携目录运行 `./Bridge.cmd rehearse` 可计时复核基础维护、在线切换、切换后异常撤回及会话绑定。基础包中的后续版本为合成样本。完整候选树含 `maintenance/VALIDATION.md` 和独立维护测试，核心 ZIP 只覆盖插件与通用安装器。初次接入需要停机。后续在线命令只适用于兼容路由，保持 `observe`。

## 运行条件

基础测试使用 Python 3.11+ 标准库。插件校验使用本机 `agy`。完整启动器测试面向 Windows，需有以下本机组件。

- 已安装的 Orca CLI。优先使用宿主提供的 `ORCA_CLI_COMMAND`，也可识别默认安装位置。
- 通过 npm 安装的 `@openai/codex`，需能从已登记的 npm 安装目录找到原生 `codex.exe` 和 `bin/codex.js`。Node.js 使用 Program Files 下的标准安装路径。
- 64 位 .NET Framework 4.x 的 `csc.exe`，用于从仓库里的 C# 源码编译。没有可下载的预编译依赖。

## 持续集成与验收报告

在源码根目录执行所需的一组。两组都使用临时目录，均不发起模型请求或真实派单。命令向标准输出写一份 JSON，检查退出码时请在下一条命令前读取 `$LASTEXITCODE`。

~~~powershell
python -B -X utf8 scripts/verify_ci.py offline
python -B -X utf8 scripts/verify_ci.py integration
~~~

| 入口 | 执行内容 | 运行条件 |
| --- | --- | --- |
| `offline` | Ruff 静态及格式检查、基础测试、隔离默认安装和回滚，验证原配置保留 | 本地预装 Python 3.11+ 和 Ruff 即可。完整基础测试含 Windows 专用用例，托管作业使用 Windows、Python 3.12 和 Ruff 0.16.9 |
| `integration` | agy 严格校验源码与临时安装的插件，分别核对 3 和 1 个技能、各 1 个 Hook。运行完整 Windows 套件，单独计出通过的安装包测试 | 受信的 Windows x64 环境，预装 agy 和上方列出的依赖。用本地编译、真实 CLI 配置接口和模拟 Orca 派单验证 |
| `live` | 固定为 `not_run`，原因为 `requires_authorization` | 两个入口均无启用参数，另行授权和验收 |

**如何读报告**

- `schema=1`。按 `profile` 和 `checks` 查看每项结果。所选组所有必需项通过才退出 0。任一项失败、缺依赖、零用例或有跳过都退出 1。参数无效退出 2。未选组的 `not_selected` 不影响所选组。不能用单组成功代替另一组的结果。
- `status` 取 `passed`、`failed` 或 `not_run`。未执行时 `exit_code` 为 null，查看 `reason` 和可选的 `missing`。已执行但没有取得退出码的超时或 I/O 错误记为失败。工具退出 0 但证据无效时检查项仍失败。
- `tests.run` 是已运行用例数，`passed` 只计实际成功事件。失败的子测试可能产生多条 `failures`。另列 `errors`、`skipped` 和 `expected_failures`。`package_passed` 是其中的安装包通过数，不重复相加。Windows 套件必须包含通过的安装包测试。
- 合并证据前核对 `source_sha256`。按[脚本选定的输入](../scripts/verify_ci.py)排序，将 UTF-8 相对路径、零字节和文件 SHA-256 原始摘要依次送入 SHA-256。包含工作流、未提交源码、测试、[分发清单](../scripts/source-files.txt)、许可证、仓库元数据、模板、公开文档和[中文](quickstart.md)、[英文](quickstart.en.md)快速开始。基准包含统计脚本、控制题、候选文件、技能来源、Run 及[双端预算核验](../benchmarks/README.md#preflight-budget)脚本、[计费信号、原生事件与逐笔对账](../benchmarks/README.md#preflight-meter)的辅助模块、四份合成示例、五份配对题面和三份控制题面。排除内部交接文档、销账、旧候选记录及个人运行状态。执行前后摘要不同会报告 `source_changed`。另记录平台、Python 和检测到的相关工具版本。
- JSON 不收录原始日志、个人路径或环境变量。定位失败时，在受信的隔离目录按下方[本地复验](#本地复验)运行原命令查看详细输出。保留首轮错误，另记复跑结果。

**GitHub Actions**

[工作流](../.github/workflows/ci.yml)只申请读取仓库内容，检出后不保留凭据。固定使用 [checkout](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1)、[setup-python](https://github.com/actions/setup-python/commit/6d4fd22b20465ccc0f7354476588e8df7c9ca0e0) 和 [upload-artifact](https://github.com/actions/upload-artifact/commit/cf430e030ddbb5b0abf93d22962f4752f3646cd9) 的完整提交 ID。每组只上传自己的 JSON，保留 7 天。检查失败也尝试上传。缺失报告不能视为通过。

1. 公开仓库的 PR 和 main 推送只在 GitHub 托管的 Windows 环境执行离线检查、完整清单校验与合成维护样本。公开导出测试还会从两个空目录分别复建维护包，比对 TGZ 和便携文件。打包专项核对版本、载荷白名单、加载器和三组新旧摘要映射。私有仓库的自动作业仍需启用 `BRIDGE_CI_ENABLED`。手动触发可以运行离线检查。
2. 完整集成使用独立受信的 Windows x64 环境，运行已审阅的版本。不要让外部 PR 访问本机工具、个人配置、发布凭据或自托管运行器。公开工作流没有集成或发布权限。
3. 完整源码树的 CI 摘要包含维护代码、测试与历史文本快照。仅核心 ZIP 的摘要只覆盖核心清单。两种输入应分别记录。任何跳过、零测试或缺少报告的项目均不能计作成功。

### 安装包与控制题演练

`integration` 包含[安装包回归](../tests/windows/test_package.py)。在临时用户中，先观察后启用，依次用五题双组、两道混跑题和一道检错题核对 Dispatch 摘要及本地 Codex 配置。无 Run 的反例使用独立、不含桌面通知程序的夹具。实际的主控决定、收单顺序和费用需要另行取证。[离线控制题复跑及真实验收准备](../benchmarks/README.md#controls)说明记录格式与停止条件。

在独立宿主启用前，按[候选安装和指定备份核验步骤](../benchmarks/README.md#candidate-check)复核留存清单、初始策略和受管文件。文件通过后，仍需独立核对原配置备份、唯一加载、主控 Run、计量和授权。

## 协议兼容

主控技能中的 `scripts/bridge_rules.py` 定义模型、档位、任务类型与边界，构建时向 Runtime 复制同一份代码。使用“禁止递归编排”，并继续遵守用户及项目对具体编排工具的限制。旧版“禁止激活 captain-crew”仍有效。Hook 拒绝相对路径。为兼容旧派单，结构校验可接受内联、Markdown 标题、豁免标记及带批准标记的额外档位。它们不因此获得轻量资格。批准文字不能代替真实授权。

## 判定顺序

轻量任务在执行边界第三行声明能力范围，取“本地文本”“源码”“测试”的非空子集，不得重复。旧模板缺此行、技能未配置、正文要求外部服务或工具需求不明时保留 full。关键词只用于排除明显冲突，无法理解所有自然语言，主控仍须确认任务完全本地。

判定时只忽略边界清楚的禁令，如“禁止联网。”和“不要尝试写入、联网或测试权限边界。”。额外的网络请求、双重否定和含糊条件仍按保守规则处理。禁令仍在原任务书中参与摘要校验。

| 步骤 | 需要的证据 | 不符合时 |
| --- | --- | --- |
| 校验派单 | 识别出的 Codex 命令需具备五段任务说明和验收条件，`worker-start` 还需显式模型与档位 | 拦截缺项并给出修正提示，其他工具不由本项目授权 |
| 记录意图 | 主控处于原生结构化会话，有当前 Run，命令为单条本地派单，任务类型、工具需求、技能和内容同时匹配 | 不登记轻量意图 |
| 核对身份 | 新 Worker 属于本地 Codex，宿主返回唯一活动记录，任务正文完整，Run 与正文摘要匹配 | 保留完整配置 |
| 核对兼容性 | CLI 能力和有效配置检查通过，启动前后标识一致，已有参数不冲突 | 保留完整配置并按需提示 |
| 应用策略 | 仅 `enabled` 或范围匹配的 `pilot` 生效。`observe` 记录判断，`off` 关闭分流 | 保留完整配置 |

任务说明见[五种样例](../skills/orca-codex-orchestrator/references/dispatch.md)。以 UTF-8 本地文件传入，大小不超过 128 KiB。只有精确匹配的标准派单会被精简。旧模板、未识别技能、网络和媒体相关关键词都可能触发保守回退。工具选择只影响可用工具，不能替代网络隔离或权限审批。

1. [参数脚本](../skills/orca-codex-orchestrator/scripts/pick_codex_flags.py) 加 --local-title 会生成一次性 --task-title，格式为 bridge- 后接 32 位小写十六进制字符。每个轻量候选单独生成。自定义标题、缺标题、非 current 工作树或重试命令不登记轻量意图。标题是关联信息，身份仍由宿主和前言确认。
2. PreToolUse 暂时独占该 Run 和标题的摘要，读取该 Run 的任务列表排除已用标题。意图还绑定标准化正文和主控工作目录，有效期 100 秒。首次领取时按轻量意图摘要排他创建领取记录，同时竞争的其他会话保留 full。意图文件可能在过期清理前仍存在，仅凭文件存在不能重复领取。相同正文配不同标题可以独立领取。任务标题、路径及正文不写入路由日志。
3. 启动时在共用的 720 毫秒查询时限内逐页读取 Worker，每页 100 条，最多 16 页。校验范围、总数、各页条数、游标和派单唯一性。缺页、数据冲突、超时，或旧接口恰好返回满页却没有完整性证明时保留 full。Task 必须绑定同一 Run，列表必须完整。旧接口要求 `spec_truncated=false`。Orca 1.4.322 的 `--full` 响应可省略此标志，须有匹配的 `runId`、`count` 和 `task_title`。精简仍要求任务书摘要与先前登记完全一致。重复派单、标题冲突、重试、跨目录或证据不足均保留 full。
4. 同一派单、会话、任务、终端及范围版本一致时可复用绑定，最长 8 小时。未唯一匹配时不要为获得精简而重发。命令帮助验证了标题参数，实际跨模型运行中的字段及工作目录仍需另行验收。

轻量配置关闭联网搜索、图像和浏览器相关功能及清单列出的插件。仅在目标配置已声明相应服务时关闭 `MCP_DOCKER` 和 `node_repl`，保留其他 MCP 定义。主控对模型、预算和权限的决策不会被工具预设替代。

## 本地复验

单独复验版本维护与模拟故障可执行以下命令。测试使用独立临时目录和合成版本，不读写 Orca 设置。完整 Runtime 另由下方 Windows 测试覆盖。

~~~powershell
python -B -X utf8 -m unittest discover -s tests -p test_lifecycle.py
~~~

重点核对无写入预览、同版本差异、跨版本切换、逐级恢复、卸载保留偏好及失败后原件。Windows 用本地编译的完整组合验证停用策略、回滚程序及清除旧意图的效果。自定义命令用合成文件表示，真实宿主的设置与激活须人工核对。

单独复验 [中断恢复](setup.md#中断恢复预览) 新增场景可运行以下命令。

~~~powershell
python -B -X utf8 -m unittest discover -s tests -p test_lifecycle.py -k Recovery
~~~

- **进程与文件系统实测**。在临时目录让两个 Python 安装进程都完成预检再竞争同一把锁。核对仅一方成功、只产生一份正式备份、清单和 doctor 一致。记录前和释放锁前受控强退，子进程分别退出 74 和 75。既有安装、回滚与替换测试还在移动后强退 71 或 73。
- **Windows 文件占用**。下方 Windows 验证入口包含 [安装包测试](../tests/windows/test_package.py)，实际持有临时清单的读句柄，检查卸载末次重命名返回 WinError 32，原件恢复，释放句柄后可重试。
- **模拟故障**。在文件操作边界注入 ENOSPC、截断、改写或占位，检查文件和目录快照、命令退出码与恢复指引。该验证未模拟物理断电，也未耗尽磁盘空间。

单独复验分层安装、冲突拦截和中断恢复预览时，在仓库根目录执行以下命令。该组已包含在基础回归中。

```powershell
python -B -X utf8 -m unittest discover -s tests -p test_distribution.py -k layer
```

单独复验 [doctor](setup.md#doctor) 可运行 `python -B -X utf8 -m unittest discover -s tests -p test_distribution.py -k doctor`。测试夹具会在临时目录写入合成文件，诊断命令本身保持只读。通过 Python 审计事件检测写入尝试、账户读取、启动子进程和连接，比较前后目录、修改时间及文件摘要。用哨兵检查文本、JSON 和错误输出。Windows 另测目录联接及 npm 布局。测试不证明任意宿主版本都兼容。

~~~powershell
python -B -X utf8 -m unittest discover -s tests
agy plugin validate . --strict --json
python -B -X utf8 scripts/verify_windows.py
~~~

- 基础测试覆盖派单样例、路由、过期与并发、只读约束、参数生成、隔离安装、文件冲突及回滚。
- Windows 测试临时编译启动器和模拟宿主，检查本机 Orca 的版本与四项命令帮助，读取真实 Codex 在临时用户目录下的有效配置和技能清单。分别校验没有可选 MCP 和配置两个可选 MCP 的情形。
- 安装包闭环从真实的插件脚本入口开始，在临时用户目录试装，先验证观察模式，再并发模拟轻量与完整任务，比较原生启动和两种分流的模型、审批、沙箱、权限与 Hook，最后回滚。
- 升级测试还覆盖接口变化、二进制移动、超时、缓存失效、版本回退和启动参数透传。首次验证后复用本地缓存，关键文件或版本变化时重新检查。

[Windows 验收探针](../tests/windows/probe.py)从 `config/read` 读取 `approvals_reviewer`（审批人），与 `approval_policy`（何时请求审批）分开比较。显式返回的 `null` 会原样保留。缺少审批人字段时，探针在查询技能前报错 `Missing config/read field: approvals_reviewer`。遇到该错误，请核对当前 Codex 返回的字段名和结构，不能把两次缺失当作配置一致。配置比较不证明真实审批已经触发。

以上测试没有向 Antigravity 或 Codex 模型发请求，也没有创建真实的 Orca Worker。真实派单的额度、回执、耗时和 Token 收益需要另行授权并实测。旧环境的性能数据不能视作本版的承诺。

### Windows 临时文件与子进程清理

[启动器](../runtime/Launcher.cs)把每次路由辅助程序放入独立的 Windows 作业对象（Job Object）。只有关联成功才发送固定的 Python 引导代码。决策或路径解析超时时，启动器终止这组辅助进程并限时等待退出，继续按完整配置处理。正式转发的 Codex 进程不在该组内。正常返回时不终止独立的降级通知。

[兼容性探测](../runtime/compat.py)另用自己的作业对象运行临时 app-server。读线程无法启动也会触发回收。探测进程未按时退出、关闭作业失败或读线程仍未结束时，本次探测不能产生成功认证。可用 [启动器测试](../tests/windows/test_launcher.py) 和 [探测测试](../tests/windows/test_effective.py) 核对超时降级与锁释放。

[Windows 夹具](../tests/windows/fixtures.py)只对 lab 里的 orca.exe 和迁移目录里的 codex.exe 处理短时占用。删除遇到 WinError 5 或 32 时，标准错误流先输出文件名和首错码，再间隔 10、20、40、80、160 毫秒尝试删除。持续占用以首次异常失败。其他文件和其他错误（包括 267）直接失败，保留异常链。安装、回滚和用户文件不使用该重试逻辑。

排查时直接执行上面的 `scripts/verify_windows.py` 命令。查看首次系统错误、失败的测试和是否还有残留目录。CI 的 JSON 只提供汇总，不保留原始日志。复验时用独立的临时根目录逐轮检查退出码和残留，保留失败轮次。不要按进程名批量关闭 Orca 或 Codex。[受控占用测试](../tests/windows/test_cleanup.py) 可以复现文件占用和错误链，无法认定某次历史失败的持有者。

## 日志与排查

- `logs/route-*.jsonl` 记录时间、事件、原因、匿名摘要、耗时和模式。看到 `would-local` 表示观察命中，`matched-local` 表示路由判定命中。最终生效以实际配置为准。
- Windows 在本地磁盘上按 UTC 日期保存日志。每条记录连同行尾一次追加，多个进程可同时写入。[并发测试](../tests/windows/test_downgrade.py)会核对每条事件的原因和摘要，不要求写入顺序。Hook 清理最后修改时间超过 14 天的路由日志。
- 启动时若无法写入路由记录，保留完整配置。缺少记录时先核对日志目录、写入权限和文件占用，再比对实际配置。旧日志中已丢失的记录无法通过升级补回。
- `no-local-intent` 时检查主控 Hook 是否加载、命令是否符合样例、任务正文是否变更，以及是否超过 100 秒。
- `compatibility` 或 `DEGRADED.txt` 出现时，先检查 CLI 版本、安装路径和已登记 MCP 服务。重新跑本地验证。若恢复不了，按[回滚说明](setup.md#回滚与更新)还原。
- 本机运行目录包含用户路径和临时状态。分享问题时只提供已脱敏的原因、版本和测试结论。
