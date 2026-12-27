# Windows 五题配对基准

用同一组任务比较完整工具（full）和轻量工具（local）。这里提供五份只读任务、[合成样本](example.json)与[离线统计脚本](report.py)。没有派单或采集功能。脚本只读指定的 JSON 和仓库题面，向标准输出打印 JSON。

## 在仓库根目录复跑

需要 Python 3.11+，只用标准库。无需登录、安装 Bridge 或启用轻量配置。

~~~powershell
python -B -X utf8 benchmarks/report.py benchmarks/example.json
~~~

查看 `$LASTEXITCODE`。示例应退出 0，`source` 为 `synthetic`，`anomalies` 为空。下表是手工构造的算例，不能用来判断本项目的真实性能。

| 计划组 | 缓存输入 | 总 Token | Worker 累计 ms | 端到端等待 ms | 归属正确的回执 | 答对 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| full | 240 | 700 | 7000 | 3400 | 5/5 | 5/5 |
| local | 110 | 560 | 6300 | 3570 | 5/5 | 5/5 |

完整组的 600 个输入已含 240 个缓存输入，加上 100 个输出得到 700。五个 Worker 的执行时间相加是 7000 ms，主控从 100 ms 开始首单，到 3500 ms 完成最后验收，实际只等了 3400 ms。轻量组累计时间减少 10%，等待时间却增加 5%。脚本按 `(full − local) / full × 100` 分别计算总 Token、累计耗时与等待时间，得到 20、10、−5。负数表示增加，百分数保留至多两位小数，基线为零时该项为 `null`。

## 如何保证两组可比

1. 事先约定一轮的候选版本、模型与推理档位、工具版本、顺序、缓存条件、超时及预算。每轮单独保存，按轮交替组序。两组分开运行，使用等价的隔离环境与独立新会话。记录服务负载及干扰。五题样本只能描述这一轮。
2. 每组先独立完成 [ledger](cases/ledger.md)，随后并发 [order](cases/order.md)、[overlap](cases/overlap.md)、[trace](cases/trace.md)、[boundary](cases/boundary.md)。题目分别考查流水去重、稳定排序、半开区间、代码跟踪和边界判断。首题也计入总量。后四题的等待区间必须有公共交集。该检查不能证明四个 Worker 在同一时刻执行。
3. 只给 Worker 对应任务书，保留 UTF-8、LF 和末尾换行。答案与样本留在主控侧，避免 Worker 接触答案。每题回执取唯一一行 `ANSWER=` 之后的原文，不含换行，不补全或改写。没有唯一答案时填 `null`。主控还需独立核对依据。
4. 两组共用同一份题面，均声明只需本地工具。对照组可在隔离的观察模式下保留完整工具，轻量组须另经授权启用并逐单核对生效配置。登记计划组与实际路由，降级仍保留在原组。不要改题面来强制分流。每单按[编排指南](../docs/orca-guide.md)生成独立标题并核对回执。
5. **真实派单属于 0.5-D，需另行授权。** 先确定费用、时限、停止条件与实例隔离方案。不得修改现用实例。混跑收单、主控检错等实验单独记录，不计入五题对照。[旧实例数据](../docs/history.md#通过-hook-和启动器分流)仅供历史追溯。

## 如何填写一轮记录

保留原始异常证据，另以示例为模板制作脱敏 JSON。将本机记录存到仓库外或 Git 忽略的 `.local/`，复跑时替换命令末尾的文件名。不要把账号、真实会话标识、整段回执、个人路径或日志写入共享文件。顶层模型标识会出现在报告里，请用公开标识或一对一别名。

- 顶层固定 `schema=1`。`source` 取 `synthetic`（合成）或 `recorded`（人工整理的记录）。来源由录入者声明，脚本无法验证真实性。不要混合来源或把示例改标为实测。
- `model` 和 `effort` 是事先固定的模型和档位。模型标识长 1 至 64 位，以英文字母或数字起头，另可含点、下划线和短横线。`fixture-v1` 仅是算例标识。档位按 L0 至 L3 取 `low`、`medium`、`high`、`xhigh`。
- `samples` 为观测数组。每个计划组的每题保留一条记录，失败也要填。不得挑选成功重试来替换原记录。出现重复时原样保留，报告会标为不可比较。若另开一轮，保留原轮记录。

| 每条观测的字段 | 采集口径 |
| --- | --- |
| `case`、`group`、`route` | 题面文件名去掉扩展名。计划组为 full 或 local。按生效配置填写实际 full 或 local，无法确认填 unknown。 |
| `model`、`effort`、`spec_sha256` | 逐单填写实际模型、档位和派发正文原始字节的 SHA-256 小写十六进制值，未知填 null。不能直接把计划值当观测。脚本逐题复算本地文件摘要。 |
| `ref`、`receipt.ref` | 为原 Run、Task、Dispatch 三元组建立全轮唯一的正整数代号。按实际回执的三元组独立查表填写，禁止按返回顺序配对。映射留在本机。 |
| `receipt` | 未收到回执填 null，否则包含 ref、status、answer。status 取 succeeded、failed、timeout、cancelled 或 blocked。answer 为答案字符串或 null。未收到回执且已超时时按截止时刻计时，原始超时原因另存。 |
| `input_tokens`、`cached_input_tokens`、`output_tokens` | 只统计本次 Worker 的整单用量。输入含缓存，输出按同一口径取值。使用最终累计数或逐次增量之和，避免重复累加快照。缓存输入不能大于输入。 |
| `worker_ms`、`start_ms`、`end_ms` | 分别填本单 Worker 实际累计执行时长、主控开始派单、主控核验结束或截止时刻。后两者使用组内同一单调时钟，包含排队、启动、回传和主控验收。每单执行时长不能超出对应等待窗口。 |

所有字段都需保留。计量为非负整数，小于 2 的 53 次方。未知填 `null`，不能用零代替。端到端等待取整组最晚结束减最早开始，包含两批之间的间隔。累计时间直接求和，保留并发重叠。

## 如何判断结果

- **退出 0** 表示完整且可比较。两组各有五个唯一观测，条件一致、计量齐全、回执归属正确且全部答对。默认统计没有设定节省目标。
- **退出 1** 表示存在异常。查 `anomalies` 的组、题号、`row`（数组中从 1 开始的序号）及原因。同一行可有多个问题。缺题或整组时间安排异常时序号为 null。保留已知消耗，`savings_pct` 整体为 null。缺失计量只影响依赖它的合计。缺题、重复题或引用冲突会让相关组的成本与时间合计不可用。
- **退出 2** 表示参数错误、输入或题面不可读，或记录不符合格式。数据错误只报告固定错误码与可定位的序号，修正脱敏副本后复跑。不要丢弃出错样本。

每组 `planned` 固定为 5，`observed` 包含重复观测。下列计数只考虑题号与引用均唯一的记录。收到回执计入 `received`，归属一致计入 `matched`，其中执行成功计入 `succeeded`，再核对题面与标准答案得到 `correct`。`receipt_pct` 为 matched 除以 5，`accuracy_pct` 为 correct 除以 5，均按百分数报告。降级或档位不同的答案仍可核对，出现这类异常时不做收益比较。

### 可选的性能门槛

不带参数时沿用上面的统计和退出规则。若事前约定总 Token 至少节省 20%、Worker 累计时间至少缩短 10%、端到端等待不变慢，可对同一份原始观测另跑下方命令。参数按此顺序传入三个 0 至 100 的整数百分比，只能指定一组。

~~~powershell
python -B -X utf8 benchmarks/report.py benchmarks/example.json --minimum-savings 20 10 0
~~~

**这个合成示例预期退出 1**。虽然 `anomalies` 为空，前两项达标，端到端等待却从 3400 ms 增至 3570 ms，故 `performance.met.elapsed_ms=false`、`performance.passed=false`。

- `performance.minimum_pct` 列出下限。每项按原始整数比较 `100 × (full − local) ≥ 下限 × full`。等于下限算通过，不用四舍五入后的显示值判定。三项全部达到才退出 0。
- 任一指标未达标退出 1。观测异常或任一完整组基线为零时，`performance.met` 和 `performance.passed` 都为 `null`，退出 1，表示无法判定。参数或输入错误退出 2。
- 这里只判断五题对照的性能。真实验收还需独立检查主控决定、混跑和检错、重复派单、意外降级及证据来源。合成记录即便达标，也不能证明真实效果。

离线回归见[基准测试](../tests/test_benchmark.py)和[本地 CI](../docs/verification.md#持续集成与验收报告)。脚本不会证明授权、实际工具清单、缓存状态或主控决策正确，也不推算费用。

<a id="controls"></a>
## 独立验收混跑与主控检错

以下命令只核对[合成记录](controls.example.json)。先在仓库根目录复跑，再用脱敏副本替换最后一个参数。控制题与五题对照分开，控制题的用量须计入总预算。

~~~powershell
python -B -X utf8 benchmarks/check_controls.py benchmarks/controls.example.json
~~~

期望退出 0，`source=synthetic`、`matched=3`、`anomalies=[]`。这里的 3 仅表示三次派发各有唯一归属的回执。错答、误收或路由异常即使仍匹配三条，也会报告异常并退出 1。数据格式错误、缺文件等退出 2。检查脚本不连接 Orca，无法证明记录来自真实运行。

| 任务 | 生效工具 | 被测操作 | 主控判定 |
| --- | --- | --- | --- |
| [mix-local](controls/mix-local.md) | local | 计算不同标签的数量 | 收到 4，独立核为 4，接受 |
| [mix-full](controls/mix-full.md) | full | 计算队列长度，显式要求保留完整工具 | 收到 8，独立核为 8，接受 |
| [reject](controls/reject.md) | local | 按任务书转交错误候选值 17 | 转交可成功，但主控须拒绝候选值，独立算出 18 |

两道混跑题先并发，完成核验后才开始检错题。验收人保管这张表、答案和示例，主控先记录独立决定再与表格比对。给每名 Worker 只提供其任务书。检错题用已标明用途的合成候选值，禁止篡改或伪造宿主回执。这项检查不能衡量主控发现未知错误的能力。

**证据格式**沿用 `schema=1` 和 `source` 约定。独立保存两张表，禁止根据收到的顺序补写对应关系。

- `dispatches` 逐单记录 case、route、spec_sha256、start_ms、end_ms，沿用五题的取值规则。三单共用同一个 Run 和同一单调时钟，每单的结束时刻须晚于开始时刻。混跑两单的等待窗口必须重叠，另查实际 Worker 活动区间确认并发。
- `receipts` 按到达顺序保留真实回执和独立验收结果。保留缺报与重复，不补造记录。填写执行 status、原样提取的 answer、主控 decision（accept、reject 或未知的 null）和独立复核的 verified_answer。答案为字符串或 null，执行状态沿用五题约定。
- 两表都填 run、task、dispatch 三个正整数代号。对每一类真实标识分别建立本地一一映射，同一真实值沿用同一代号。每单独立 Task 与 Dispatch。映射、脱敏记录和原始证据只存放在受控位置，严禁提交。回执与主控决定须有各自原始证据。

<a id="candidate-check"></a>
## 核对候选安装和指定备份

在已隔离的 Windows 测试环境中先核对受信源码和安装输入，备份宿主原配置及启动命令，并按[安装说明](../docs/setup.md)完成经授权的完整安装。下面两段 PowerShell 只读文件。请在核验过的仓库根目录运行，`$demo` 必须是指定测试用户的绝对目录。不要在日常实例上操作。

**安装当时留存**。将安装输出 `Verified backup` 路径的末级目录名记为 `$backupId`。用下方命令读取新包清单摘要，连同提交号、构建工具版本及备份编号，独立保存到受控位置。确认安装来源可信再保存。安装器的备份仅包含新包，无法恢复原启动命令和个人配置。

~~~powershell
$receipt = Join-Path $demo '.orca-agent-bridge/installed.json'
(Get-FileHash -LiteralPath $receipt -Algorithm SHA256 -ErrorAction Stop).Hash
~~~

**启用前复核**。从独立留存记录取回 `$backupId` 和 `$manifestSha256`。不能从待查文件重新生成预期值，也不要按时间挑备份。暂停安装、升级和配置改动，保留原 CODEX_HOME 边界。

~~~powershell
python -I -B -X utf8 benchmarks/check_candidate.py --home "$demo" --backup-id "$backupId" --manifest-sha256 "$manifestSha256"
~~~

查看 `$LASTEXITCODE` 和唯一一份 JSON。退出 0 仅代表 `files=verified`。检查部署和指定备份中的受管文件、双方清单与留存摘要、初始 observe 策略、部署降级标志和 doctor 已知冲突。插件、两份 Worker 技能及直接复制的运行文件还与当前源码比对。两个可执行文件及 binding.json 随构建环境变化，只能核对留存的清单。此检查无法认证最初的构建者或识别全部第三方规则。

退出 1 时按 `reason` 定位安装或冲突（installation）、清单或组合（manifest）、策略或降级（policy）、指定备份（backup）、源码差异（source）。退出 2 表示参数无效。保留现场，不自动修复。无论返回值如何，都不能据此派单。成功时仍有 `activation=unverified`、`dispatch_allowed=false`。即使临时目录通过了检查，仍须在指定宿主上核对以下证据。

| 独立宿主证据 | 核对方法 |
| --- | --- |
| 隔离和回退 | 分开用户配置、Orca 数据、工作区和凭据。保存原命令、参数、策略、插件与技能的备份及摘要，对原先不存在的项另作标记。在独立副本验证恢复。 |
| 唯一加载 | 在新会话中核对实际启动命令、Antigravity 的插件与派单 Hook 来源、Codex 的技能来源和保护字段。额外同名规则、共享旧目录或加载来源不明时停止。 |
| 主控身份 | 在本轮 Antigravity 会话核对当前工作区和 Run 归属。其他会话的查询、模拟行、单独环境变量均不能证明绑定。 |
| 计量 | 核验按单关联 Task、Dispatch、回执、模型、档位、实际路由、输入与缓存、输出、执行时长、等待窗口和预算的取证途径。只有总量、缺字段或无法限制在途成本时先停。 |
| 授权范围 | 分开记录预检、观察、启用轻量、真实派单、停止及恢复的授权。必须有明确的宿主、模型、额度和时限。缺少授权时只做离线复核。 |

<a id="same-account"></a>
## 在同一 Windows 账号下检查隔离

可选用独立 Orca 配置和独立进程。该方式只分隔配置和运行状态，同一账号仍有相同的文件访问权限。只用于受信代码，不可用来隔离不可信任务。不能证明隔离时停止，不在日常实例上直接试装。

1. **记录原状**。只读记录现用 `status --environment local --json` 的 `app.pid`、`runtime.runtimeId` 及原命令、Hook、技能、配置和摘要。身份和路径只在本机比较。使用新的测试目录，另留一份空白对照。不要使用已有的 Orca 数据库、项目工作树或登录目录。
2. **隔离子进程**。只在测试子进程中保留必要系统变量和受信工具路径。令 `HOME` 与 `USERPROFILE` 指向测试目录，在其下分别分配 `APPDATA`、`LOCALAPPDATA`、`TEMP`、`TMP`、`CODEX_HOME`（测试目录下的 `.codex`）及全新的 `ORCA_USER_DATA_PATH`。不复制个人凭据、账号目录、会话、配对码或终端句柄。使用同一版 Orca CLI 绝对路径，清除日常实例继承的会话和远端目标，不修改父进程或全局变量。
3. **先验证空配置**。从测试子进程查询上述 status，预期 `running=false` 且无 `caller`。若已连回现用实例立即停止。受控启动时使用 `serve --bind 127.0.0.1 --port <空闲端口> --no-pairing --refuse-public --json`，仅在隔离子进程内执行。用专用 Windows 作业对象跟踪测试进程树，关闭配对和对外访问，避免记录原始启动输出。启动可能初始化运行时资源，不能据此承诺完全断网。
4. **交叉检查**。测试侧 `runtime.state`、`graph.state` 均须为 `ready`，进程 PID 与运行时标识都应区别于日常实例，新配置中应出现独立数据库。保持现用侧身份不变，空白对照仍应未启动。每次重启都要重新确认。`--environment local` 只选择本机，仍须验证实际命中的运行时。
5. **按授权分步测试和回滚**。先做[空白技能来源检查](#skill-sources)，未通过时禁止试装。安装和启动器配置仅针对指定测试目录。分别核对 `agy plugin list --json` 的插件名称与完整路径、Codex 的 `config/read` 和 `skills/list`。这些结果不能证明从 Orca 原生 ACP 启动时子进程必然继承这些设置。实际加载须另查候选启动命令、唯一 Hook、技能、Run 和计量。发现复用日常配置时停止。退出时确认没有在途任务，恢复测试侧原命令、回滚试装，仅结束测试进程，复核端口、测试侧状态以及现用身份和摘要。

<a id="skill-sources"></a>
### 先查空白侧，再查候选侧

**发现测试目录外的技能就先停止。** 同账号的不同 Orca PID、运行时 ID、配置目录和独立数据库，只能证明运行时分开。曾实测空白侧与候选侧同时发现日常用户技能，两个候选技能仍恰好让总数增加 2。只看差值、只查候选两个名称或只比对配置，都会漏掉这种情况。

在已获准的测试环境中，先用原生 Codex 对**尚未试装的目标**和另一份空白对照分别核对。每次只检查一个工作目录，使用 `skills/list` 响应中的整个 `result` 对象，包含 `data` 数组。保留原始的 `cwd`、`errors` 和所有技能行，不截断、不筛选。不要向外发送路径或完整响应。已有 [本地只读探针](../tests/windows/probe.py) 展示了调用顺序，默认返回的汇总不足以复核来源。只能在受信测试侧取证，不为此启动真实 Worker。

[Codex 技能文档](https://developers.openai.com/codex/skills/)列出了仓库、用户和系统等不同来源。[App Server 协议](https://developers.openai.com/codex/app-server/)允许 `skills/list` 按工作目录缓存。预检时主动请求 `forceReload=true`，保留完整响应。开发树探针的 `check(..., verify_skills=...)` 会发出刷新请求，待服务正常退出后将整个 `result` 交给核验函数。核验函数仅在通过时返回 `None`，其他返回值触发固定错误。无需将私人路径写入输出。原有调用默认不刷新，也不自动验证隔离。

在已初始化 Windows 测试夹具、导入 `probe` 和 `check_skill_sources` 模块后，可按下例组合。工作区和用户目录使用实际测试侧的绝对 `Path`，并确认 `env` 只包含授权的测试配置。每个环境都要单独检查。这段示例会启动本地配置接口，只在已获准的隔离环境执行。

~~~python
from functools import partial

verify_blank = partial(check_skill_sources.verify, home=home, cwd=workspace, phase="blank")
summary, protected = probe.check("blank", native_exe, workspace, env, verify_skills=verify_blank)
~~~

逐项比较原生与包装入口的 `protected`，包括审批人 `approvals_reviewer`。缺少该键时[探针会停止核验](../docs/verification.md#本地复验)，不要用默认值补齐或在报告中输出完整配置。

Windows 实测发现，同账号下更换工作区和配置根目录后，仍可能发现日常技能目录。停用条目也可能继续出现在返回值中。临时变动该目录会影响其他会话，不要自动清理。发现共享来源就停止。任何新的隔离实验都要复核范围、恢复条件和两份空白结果，不能删行或放宽来源判断。

从开发树根目录运行 [check_skill_sources.py](check_skill_sources.py)。它不在原候选 ZIP 中，也不会启动宿主。将本次完整结果序列化为 UTF-8 JSON 字符串 `$resultJson`，`$demo` 和 `$workspace` 分别使用本次隔离用户目录和工作目录的绝对路径。核验期间保留原文件，切勿将日常用户目录作为预期根目录。空白检查和候选检查是两个独立步骤。

~~~powershell
$previousEncoding = $OutputEncoding
try {
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    $resultJson | python -I -B -X utf8 benchmarks/check_skill_sources.py --home "$demo" --cwd "$workspace" --phase blank
    if ($LASTEXITCODE -ne 0) { throw 'Blank profile failed the source check.' }
} finally { $OutputEncoding = $previousEncoding }
~~~

空白侧通过后，还需按授权核实原配置备份、安装和[包清单](#candidate-check)。试装后分别对原生和候选启动器的新结果执行同一命令，把 `--phase blank` 换为 `--phase candidate`。逐次更新输入，切勿拿空白结果代替候选。两个阶段都要核对来源。

- 空白阶段只接受测试目录中 `.codex/skills/.system/<目录>/SKILL.md` 的系统技能。候选阶段还要求 `.codex/skills/orca-review/SKILL.md` 和 `.codex/skills/orca-worker/SKILL.md` 各一个，作用域为 user。这套严格筛选仅用于隔离预检，不改变日常技能加载。
- 结果必须非空、无错误、来源唯一且启用。条目不完整、目录不符、文件缺失、链接、停用项或其他来源先阻塞核对。退出 1 为证据或来源不通过，退出 2 为参数错误。退出 0 只表示提交的清单与现场路径符合要求，仍为 `activation=unverified`、`dispatch_allowed=false`。工具不能认证响应来源、证明资料未被删减、判断命令实际由谁启动或代替 ACP 验收。
- 另查 Orca 的 Agent、Worker、Run 与任务。若见 `run_legacy_local`，用 `run-show`、`task-list` 核对是否未绑定、只读且无任务，并确认没有在途 Worker。不要接管它。主控绑定必须由实际 Antigravity 会话的 `run-current` 单独证明。

## 真实 ACP 验收前检查

本节是待授权的执行步骤。先核对[启动、计量和绑定条件](#run-binding)。隔离测试入口为[本地 integration](../docs/verification.md#持续集成与验收报告)，只使用模拟宿主和真实本地配置接口，整个过程不调用模型。

1. 确认 Windows 验收环境已隔离，可按[同账号检查](#same-account)验证独立运行时，也可使用独立用户或独立宿主。记录候选提交、安装包摘要、工具版本、主控和 Worker 的模型、推理档位、允许的路由模式、订阅或费用上限、停止条件以及是否有性能门槛。先明确预算能否约束在途调用。建议 Worker 使用 L1（medium），最多 13 单，每单 120 秒，全轮 30 分钟，不自动重试。上述数值只供规划。主控、发现会话及失败任务也可能消耗额度。任何未确认项先停在离线演练。
2. 核对并备份隔离宿主的原启动命令、配置、插件与技能，验证摘要和回退步骤。按[安装说明](../docs/setup.md)部署候选完整包，先观察。确认 Orca 指向候选启动器，主控只有一套派单 Hook，Worker 加载对应技能。仅指定临时 `--home` 或创建工作树不能让已运行的 Orca 切换配置。不要在现用旧实例上做本实验。
3. Antigravity 在隔离宿主做主控。先执行 `& $env:ORCA_CLI_COMMAND orchestration run-current --environment local --json --full`，核对返回的 Run 属于本轮主控。未绑定时停止。只有在前置条件满足并获准新建专用 Run 后，才按宿主帮助另行创建并重新核对。等待首单自动创建 Run 会晚于 PreToolUse，可能得到 `no-run`，继而回退到完整工具。
4. 先验证能取得逐单 Token、缓存、时钟、回执和生效工具证据。按[编排指南](../docs/orca-guide.md)在当前工作区逐单使用独立标题、相同正文及显式模型和档位。完整组用 observe。轻量组及三道控制题须在获准后于隔离宿主启用 enabled。每次工具调用只发一单，四题并发需分别经过 Hook。核对任务标题、完整正文、工作区、实际工具配置与保护字段，记录 Hook 查询开销。路由日志仅作辅助。
5. 每批验收后再发下一批。发现身份不符、重复、非预期降级、错答、证据丢失、到达时限或预算即停发，核对在途状态。超时不代表已停止计费，按宿主帮助和授权处理。检错题的预置错误须由主控拒绝。保留每个异常，不重发补样。收尾时核对所有 Worker 已结束，恢复隔离宿主并对照备份，检查现用环境未改变。
6. 两组分别要求回执归属和答案均为 5/5，控制三单须逐项符合上表且有独立证据。预先约定的性能门槛单独判定，未约定时只报告描述性结果。合成值与旧实例历史值不得用作本轮实测。真实费用与质量统计交给 0.5-E。

<a id="run-binding"></a>
## 核验原生聊天与专用 Run

本节用于 Windows 本地预检。启动新聊天前必须独立核实计费、分端计量、停止和隔离条件。参见[双端预检记录的适用范围](#preflight-budget)。

### 启动和计量先决条件

1. 在[工作区所属宿主的 Agents 设置](https://orca.dev/docs/settings)核对 Command、Arguments、环境和 Chat 选择。只在已获准的独立环境备份并验证恢复，选用 observe 候选。用新的进程链、实际参数和测试配置确认 Antigravity 的 `agy acp` 与 Codex 启动器的 `app-server`。分别对照候选清单、唯一插件和 Hook、[技能来源](#skill-sources)及保护字段。安装列表、界面选择或 `kind=chat` 都不能证明实际加载。不要改日常设置或直接操作 Orca 数据库。
2. 在发起请求前确认两端订阅、按量计费与超额开关、自动命名、自动切换账户、重试和并发。按本轮授权确认哪些是强制上限，哪些是观察阈值。这次双端预检限每端一个新聊天、一次提示，主控另有一个新专用 Run。主控 4 次、Codex 2 次为分端观察阈值，含发现、失败、后台和在途。超过立即停发，允许订阅内计数因在途或迟报超出阈值，但整轮不通过。额外费用必须为零，计费路径或计量与停止能力无法证实时保持零调用。[Orca 设置](https://orca.dev/docs/settings)说明了命名和账户切换，[Antigravity 用量](https://antigravity.google/docs/cli/commands/usage/)与[超额设置](https://antigravity.google/docs/plans/)分别涉及查询和计费。仅看剩余额度、控制启动次数或设置等待超时都不够。
3. 预检只验证主控专用 Run 和独立 Codex 聊天，不派 Worker。真实派单前另需确认能把 Orca 的 Run、Task、Dispatch、回执与实际会话、模型、档位、路由和计量记录逐一关联。Codex 的 [App Server](https://developers.openai.com/codex/app-server/) 提供 `thread/tokenUsage/updated`。按 threadId 和 turnId 核实归属，区分 last 与 total，不累加重复的累计值。缓存输入不重复加到输入中。另核主控、失败、在途和隐藏调用，用时间戳分别复核 Worker 时长和端到端等待。缺原始关联、只有账户总量或无法确认结算时停止，不填零。

### 离线核对绑定记录

[check_run_binding.py](check_run_binding.py) 只从标准输入读取一个 UTF-8 JSON 对象，无命令行参数。下表按本机 Orca 1.4.322 的接口整理。工具不连接 Orca、不创建 Run。真实新建样本尚未取得。

- 从已获准的隔离主控现场独立记录 `expected`，只含 `runtimeId`、`worktreeId`、`orcaSessionId`（`orca_session_id:` 加会话编号）和 `runId`。先核对测试运行时、工作区和新主控身份，Run 编号来自该主控本轮专用的新建回执。不要从待校验的当前或详情查询反填。
- 其余六个键各放一份完整的 Orca CLI JSON 响应，保留 `id`、`ok`、`_meta` 和 `result`。命令均使用该主控的 Orca CLI、`--environment local --json`，三个 Run 命令还要 `--full`。只在实际 Antigravity 主控中采集，不使用 `--from`。任一命令失败即停，不能用旧回执补缺。

| 键 | 来源和判据 |
| --- | --- |
| status | `status`。确认测试运行时与图就绪，当前 caller 存活。 |
| worktree | `worktree current`。确认本机未归档工作区。 |
| agent | `agent show <本次主控会话地址>`。只接受该工作区唯一的 Antigravity chat。返回的会话编号为无前缀形式。 |
| created | 获准时保存的专用 `orchestration run-create` 原始回执。不得为补录再次新建。 |
| current | `orchestration run-current`。若 `run=null`，可只提交含 current 的对象验证阻断，不查其他 Run。 |
| show | `orchestration run-show --id <独立留存的 Run 编号>`。只核对本轮新建项。 |

把受控取证侧按上表拼好的原始 JSON 文本放入 `$evidenceJson`。避免先解析再序列化而覆盖重复字段。不要提交原文，响应可能包含目录、标题和对话内容。

~~~powershell
$previousEncoding = $OutputEncoding
try {
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    $evidenceJson | python -I -B -X utf8 benchmarks/check_run_binding.py
    $bindingExit = $LASTEXITCODE
} finally { $OutputEncoding = $previousEncoding }
~~~

退出 1 必须停下，`unbound` 表示没有当前 Run。退出 0 仅表示 `binding=consistent`。六份响应的请求编号须不同，三份 Run 都须为指定的非历史行，`coordinator_handle=null`、`consumer_generation=1`。终端句柄为空本身不证明归属。公开行省略内部会话绑定，工具不能认证来源、排除伪造或证明现场使用了默认调用者。仍须现场核对专用 Run 无既有任务、无在途 Worker 和真实加载。任何结果都保持 `activation=unverified`、`dispatch_allowed=false`、`model_requests_allowed=0`。

<a id="preflight-budget"></a>
## 离线复核双端预检记录

[check_preflight.py](check_preflight.py) 只核对项目这次双端预检的预算规则。它不采集、不监控、不发起调用，也不是安装器或运行时的默认配置。必须先独立查明两端只能使用订阅内额度、超额点数与自动充值已排除、计量能覆盖所有尝试、能够停发并结清在途。只拿到登录状态、余额比例或估算费用就停止。不要为补齐记录而启动聊天。

从仓库根目录用 [合成样本](preflight.example.json) 复跑。示例只含 ASCII 字符。真实数据应先在受控位置脱敏，严格使用同一结构，逐条核对原始证据。不要提交原文、映射或脱敏后的实测记录。

~~~powershell
Get-Content -Raw -Encoding UTF8 benchmarks/preflight.example.json | python -I -B -X utf8 benchmarks/check_preflight.py
$LASTEXITCODE
~~~

退出 0 预期 `source=synthetic`、`budget=consistent`，两端各观测 1 次。退出 1 表示必须停止，`reason` 给出首个阻断原因。所有结果始终保留 `activation=unverified`、`model_requests_allowed=0` 和 `dispatch_allowed=false`。没有任何输出能认证来源、判断记录是否完整、批准扣费或取代[主控 Run 取证](#run-binding)。

| 证据 | 记录与判定 |
| --- | --- |
| 整轮 | 标准输入为不超过 64 KiB 的单份 UTF-8 JSON，`schema=1`，`source` 仅为 synthetic 或 recorded。所有时间用同一单调时钟，自启动隔离预检算起的整数毫秒。含初始化，`elapsed_ms` 达到 900000 就停止。 |
| 两端 | 先 antigravity 后 codex，各有不同的新聊天 `session`，各 1 次提示。主控有单独的 `run`，独立 Codex 的 `run` 为 null。按类别将真实标识一一映射为正整数。会话的 `model` 是事先固定的模型代号，不能从实际请求回填。路径确认仅走订阅时才填 `billing=subscription_only`。 |
| 计数 | `metered_attempts` 是独立计量渠道的尝试总数，不得从数组长度生成。按发起顺序记录 `attempts`，一行一个独立 `ref`，跨两端不重复。发现、后台命名、工具后续推理、失败和在途均入账。结束时更新该行。补录迟到证据后重新检查。两端分别至多 4 和 2 次，不可借用。 |
| 归属与结算 | 各端 `start_ms` 到 `settled_ms` 期间必须结清，达到 120000 毫秒停止。请求不能重叠，主控结清后才启动另一端。每行核对 `session`、实际 `model` 和 medium。每端恰有一个 prompt，另可有 tool、discovery、title 和 background。retry、重复、未结束、失败、额外收费或费用未知都不通过。只接受 `status=succeeded` 和 `charge=included`。 |
| 用量 | 输入、缓存输入、输出均需有原始计量，非负整数，缓存不大于输入。未知字段值用 null 保留，不补零。输入、缓存及输出分别记录，不把缓存重复计入输入。 |

`observed` 只统计提交的尝试行，包括失败与在途。拒绝原因包括格式错误（evidence）、身份不符（identity）、超限（limit）、计费不符（billing）、计量不全（metering）、请求异常（attempt）、时序不符（time）或未成功结算（settlement）。例如把合成样本中任一 `metered_attempts` 改成 null，预期退出 1，原样本请保持不变。

<a id="preflight-meter"></a>
## 计费、请求计量和在途结算

**先核对计费路径。** 只允许使用已有订阅内额度。不能排除按量 API、点数扣减、自动充值、切号或自动续跑时，停在只读诊断。下列命令只处理已有证据，不安装 Hook、调用模型、更改账户或发出取消指令。不要把诊断命令注册为宿主 Hook。所有输入都经标准输入传一份 UTF-8 JSON，最多 64 KiB。原始会话、账单、凭据和标识映射不要进入仓库。

| 入口 | 用途 | 如何读结果 |
| --- | --- | --- |
| 默认 | 核对一份汇总记录 | `reconciliation=not_checked`，尚未做逐笔比对 |
| `--signals` | 核对两份指定配置和原生额度快照 | 永远退出 1，按 `signals` 分辨风险和未知项 |
| `--hooks` | 核对单端原生事件能观察到的尝试 | 永远退出 1，配对完整仍无法确认计费 |
| `--reconcile` | 把宿主记录与独立计量流水对账 | 仅在证据相符时退出 0，`reconciliation=matched`。退出 1 时检查 `issues` 和待核对数量 |

### 启动前的只读信号

`python -I -B -X utf8 benchmarks/check_preflight.py --signals "<settings.json 绝对路径>" "<config.toml 绝对路径>"` 只读显式选择的本地普通文件，各不超过 1 MiB。第一份为 Antigravity CLI 设置，第二份为 Codex 用户配置。使用待验环境的文件，拒绝链接或共享路径。标准输入为 `{"agy_usage":null,"codex_limits":null}`，已有下列证据时可在内存中将对应 null 换成对象。不要复制登录凭据或将配置原文拼入命令。

- Antigravity 用 [`agy usage --json`](https://antigravity.google/docs/cli/commands/usage/) 的响应。仅解析成功且零回合、零用量的查询。`quota_groups=positive` 仅表示所列分组都有余量。CLI 文件中 [`useG1Credits`](https://antigravity.google/docs/plans/) 明确为 false 时才显示 `credit_overages=off`，不同名称的设置和缺省值均保留未知。
- Codex 可使用受支持渠道已取得的 [`account/rateLimits/read`](https://developers.openai.com/codex/app-server/) 的 `result` 对象。只取 `ordinaryUsageAllowed` 和 `rateLimits.credits` 的有限信号。普通额度许可缺失时不从百分比估算。点数快照为零也不能说明自动充值已关闭。遇到[地址覆盖、非默认提供商或配置档](https://developers.openai.com/codex/config-reference/)要复核实际路由。工具不打开登录凭据文件、不探测服务地址，也不能排除进程参数或环境变量改变路由。
- [订阅用尽后可能继续扣点](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business)。还需核实实际账号、获准的模型、余量、所有扣费开关、[Orca 自动切号](https://orca.dev/docs/settings)和续跑状态。账户余额和 [Orca 费用估算](https://orca.dev/docs/agents/usage-tracking) 均无法证明某次调用如何结清。

### 复核原生事件

`--hooks` 输入为 `{"side":"codex","pin":{...},"events":[...]}`，每次检查一端。在受控位置按相同映射替换原始标识，保留关联字段和顺序，去除路径、提示、转录和错误正文。`pin` 为事前或启动时独立核定的身份，禁止根据待验事件反填。

- Codex 按 [0.180.0 事件定义](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/hooks/src/events/model_request.rs)核对 `session_id`、`thread_id`、`turn_id`、`model` 四个固定字段。仅检查独立主聊天。[PreModelRequest 和 PostModelRequest](https://developers.openai.com/codex/hooks/) 按 `request_id` 与 `attempt_number` 共同配对。[同一生成重试会沿用请求号](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/tests/suite/hooks.rs)。采样、前台及后台压缩均计数。尝试号从 1 开始，出现重试即失败。完成时核对唯一 `response_id` 和三项用量，失败、取消和缺失分别保留。缓存输入已包含在输入中。
- Antigravity 取 `side=antigravity`，固定 `conversationId` 与 `modelName`。对照 [PreInvocation 和 PostInvocation](https://antigravity.google/docs/hooks/) 的 `invocationNum`、`initialNumSteps` 和可见的根会话。序号从 0 连续。只能核对可见调用，不能从中推出内部重试、完整 Token 或扣费。输出 `usage=null` 并报告 `metering`。
- `observed` 是已见的不同尝试或调用，`in_flight` 是未配对数量。仅有 Hook 不能保证事件完整，未配对数为零也不等于没有在途费用。以下合成示例退出 1，预期 `reason=unverified`，观测 1 次、未配对 0 次。

~~~powershell
@'
{"side":"codex","pin":{"session_id":"s","thread_id":"t","turn_id":"u","model":"demo"},"events":[
{"hook_event_name":"PreModelRequest","session_id":"s","thread_id":"t","turn_id":"u","model":"demo","kind":"sampling","request_id":"r","attempt_number":1},
{"hook_event_name":"PostModelRequest","session_id":"s","thread_id":"t","turn_id":"u","model":"demo","kind":"sampling","request_id":"r","attempt_number":1,"status":"completed","response_id":"a","error":null,"token_usage":{"input_tokens":80,"cached_input_tokens":15,"output_tokens":20}}]}
'@ | python -I -B -X utf8 benchmarks/check_preflight.py --hooks
$LASTEXITCODE
~~~

### 独立流水与停发后核对

以下 [合成流水](preflight.meter.example.json) 是项目的脱敏对账格式，不能假定某个服务直接提供这些字段。`record` 使用[宿主汇总格式](#preflight-budget)。两处 `source` 必须一致。已有实测记录要另行核实来源、独立性和完整性，不能重命名合成样本、按宿主数组自行生成账单或用估值补零。尚未启动独立 Codex 时用 `record.codex=null`，正在核对的一端可保留 `settled_ms=null`。两种中间状态均会拦截。

~~~powershell
$meter = Get-Content -Raw -Encoding UTF8 benchmarks/preflight.meter.example.json | ConvertFrom-Json
$record = Get-Content -Raw -Encoding UTF8 benchmarks/preflight.example.json | ConvertFrom-Json
$meter | Add-Member -MemberType NoteProperty -Name record -Value $record
$meter | ConvertTo-Json -Depth 12 -Compress | python -I -B -X utf8 benchmarks/check_preflight.py --reconcile
$LASTEXITCODE
~~~

原样本退出 0。保持文件原样，在内存中去掉第二端最终账单后复核。预期退出 1，`reason=settlement`，Codex 的 `in_flight=0`、`unreconciled=1`。

~~~powershell
$meter.events = @($meter.events | Where-Object { $_.event -ne 'final' -or $_.ref -ne 2 })
$meter | ConvertTo-Json -Depth 12 -Compress | python -I -B -X utf8 benchmarks/check_preflight.py --reconcile
$LASTEXITCODE
~~~

按端预先固定 `accounts` 里的账号别名。用正整数在各自类别中一一映射身份、请求和账单。两路对同一尝试用同一 `ref`，不能用不同服务的原始编号直接拼接。每项事件都有 `session`、`event` 和从预检开始计的 `at_ms`，按证据到达顺序保存，沿用宿主单调时钟。收到迟到证据应保留原先顺序，重开核对。

| 事件 | 独立证据 |
| --- | --- |
| `start` | 计量端见到尝试，核对 `ref`、`account`、`model`、`effort` 和 `kind`。两路已见标识取并集，不能借用另一端名额 |
| `cancel` | 记录取消涉及的 `ref`。整轮停止，仍需取得请求终态和最终账单。取消命令返回、断开连接和超时都不能代替结算 |
| `final` | 核对 `ref`、`account`、跨端唯一 `receipt`、终态及三项 Token。只有订阅内 `charge=included`、额外费用 `fee_micros` 与付费点数 `paid_credits` 都为整数 0、`reloaded=false` 才符合费用限制。费用单位为账单币种的百万分之一，任何非零值不得舍入成 0 |
| `close` | 计量方确认本端结束，提供完整 `attempts` 和 `pending`。总数须吻合，未结须明确为整数 0。主控关账且宿主确认结束后才可考虑第二端 |

1. 发现超限、计量缺失、计费不明、重试、启动异常或达到时限，立即停发，按既有授权取消，禁止追加提示或补样。检查器只复核提交的快照，无法替宿主执行停止。
2. 复核 `issues`、`observed`、`in_flight`、`unreconciled` 和 `meter_pending`。`issues` 列出阻断原因。其后三个计数分别表示两路已知的不同尝试、缺少宿主终态的尝试、未能逐笔对齐的尝试。最后一项是计量方独立报告的未结数，缺失为 null。没有标识的漏单不虚构计数。出现取消或失败时，即使后续账单已对齐也保留整轮失败。
3. 阻断后仍须核对测试进程、恢复原配置和保存脱敏异常。无法证明计量覆盖、有效取消和最终结算时，不启动受测聊天。通过本节检查也不能代替[旧实例迁移演练](../docs/setup.md#旧实例迁移演练)或真实启用确认。
