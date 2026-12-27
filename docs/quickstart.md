# Windows x64 快速开始

[English](quickstart.en.md) · [项目首页](../README.md) · [源码包校验](release.md) · [安装详解](setup.md) · [验证与排障](verification.md)

Antigravity 在 Orca 原生 ACP 会话里负责拆分任务、决策和验收。Orca 派单并传回结果。Codex Worker 负责实施、调查和独立审查。先用下面的演练确认这台电脑能装、能退，再决定是否接入宿主。

[试装](#在临时目录试装并回滚) · [接入](#接入自己的环境) · [升级与迁移](#已有安装怎么处理) · [排障](#遇到问题先看哪里) · [五个示例](#从任务书到验收)

**先选对下载件。** 以下试装使用 [v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) 的 [`orca-agent-bridge-source.zip`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-source.zip) 或完整公开源码。先[校验源码包](release.md#接收方在运行代码之前校验)，再解压到新目录，保留以点开头的文件和目录。已有 Windows 维护记录时，请改用[核验过的便携工具](release.md#windows-维护包与发布验收)运行 `.\Bridge.cmd status`。不要用下面的通用安装器接管原事务。

## 在临时目录试装并回滚

准备一份完整的源码副本，在含 `bridge.py`、`.antigravity-plugin` 和 `skills` 的根目录打开 PowerShell。运行 `python --version`，确认是 Python 3.11 或更高版本。演练只用标准库，无需管理员权限、登录、模型额度或已安装的三个宿主。

**整体复制执行一次。** 这段脚本只向新建的临时用户目录安装默认组合（主控插件、Hook、两份 Worker 技能），随即归档并移除。它会临时指定本进程的 `CODEX_HOME`，结束或抛错时恢复原值。保留 `$demo` 原样。演练不会更改 Orca 启动命令，也不会派单。

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $demo = Join-Path ([IO.Path]::GetTempPath()) ("orca-bridge-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $demo | Out-Null
    Write-Output "Trial folder = $demo"
    $saved = $env:CODEX_HOME
    try {
        $env:CODEX_HOME = Join-Path $demo '.codex'
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the initial doctor report' }
        python -B -X utf8 bridge.py install --home "$demo"
        if ($LASTEXITCODE -ne 0) { throw 'Install preview failed' }
        python -B -X utf8 bridge.py install --home "$demo" --apply
        if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the installed files' }
        python -B -X utf8 bridge.py rollback --home "$demo"
        if ($LASTEXITCODE -ne 0) { throw 'Rollback preview failed' }
        python -B -X utf8 bridge.py rollback --home "$demo" --apply
        if ($LASTEXITCODE -ne 0) { throw 'Rollback failed' }
        python -B -X utf8 bridge.py doctor --home "$demo" --json
        if ($LASTEXITCODE -ne 0) { throw 'Check the final doctor report' }
    } finally {
        $env:CODEX_HOME = $saved
    }
}
~~~

**怎样判断成功**　依次核对三份 JSON 的 `installation` 为 `fresh` → `managed` → `fresh`，每次 `blocked` 均为 `false`。首次安装没有上一版，所以回滚预览会出现 `No previous release`。最后活动清单 `.orca-agent-bridge/installed.json` 消失，首行 `Trial folder` 指向的临时目录中仍保留 `.orca-agent-bridge/backup` 和 `.orca-agent-bridge/archive`。`UNKNOWN` 可表示尚未核实宿主加载。

出现错误就保留输出和目录，先查首次错误。成功且不再需要归档时，在资源管理器核对首行路径，仅删除这次新建的演练目录。

## 接入自己的环境

**从这里起，`$HOME` 代表当前用户。** 以下命令仅检查或预览。先诊断，紧接着看 `$LASTEXITCODE`。

~~~powershell
python -B -X utf8 bridge.py doctor --home "$HOME" --json
~~~

退出码 0 表示检查范围内没有明确阻塞。仍须核对 `WARN` 和 `UNKNOWN`。1 表示阻塞或检查失败，先排障。2 表示参数错误。`legacy`、`mixed` 或已有同名 Hook、技能时先走下方迁移流程。只有干净环境才继续新装。

~~~powershell
python -B -X utf8 bridge.py install --home "$HOME"
~~~

| 在 install 后选择一项 | 部署内容 |
| --- | --- |
| 不加选项 | Antigravity 主控插件及派单 Hook，另装 Codex 执行和审查技能 |
| `--skills` | 仅三份技能，无 Hook |
| `--plugin` | 仅主控插件和 Hook |
| `--with-runtime` | 默认组合加 Windows 启动器，初始模式 `observe` |

先备份原命令、参数、配置和规则，在隔离环境验证所选组合，确认目标路径并获得启用授权后，再对同一条安装命令追加 `--apply`。每个用户目录只管理一种组合。重新运行诊断，确认 `managed`。打开新会话，按所选组件核对 Antigravity 的主控技能、PreToolUse 和 Codex 两份技能。Hook 需要能找到 `python`。文件安装成功不能证明宿主已加载。

仅完整组合需要本机 Orca CLI、标准路径 Node.js、npm 安装的 Codex 和 .NET Framework 4.x 的 64 位 C# 编译器。先运行 `python -B -X utf8 scripts/verify_windows.py` 验证。确认后在 Orca 中将 Codex 启动命令指向 `$HOME\.codex\orca-agent-bridge\launcher-v2.exe` 对应的**实际绝对路径**。不要替换独立 Codex 或全局 PATH。查看同目录 `policy.json`，先观察已授权的新任务，另行确认后才将 `mode` 改为 `enabled`。`off` 停止分流，已启动的会话不变。

## 已有安装怎么处理

**有通用安装器的受管清单**　使用目标版本的源码，保持原用户目录。先备份并等 Worker 结束，暂停插件。下列预览只选所需的一行。维护命令从清单读取组合。

~~~powershell
python -B -X utf8 bridge.py upgrade --home "$HOME"
python -B -X utf8 bridge.py rollback --home "$HOME"
python -B -X utf8 bridge.py uninstall --home "$HOME"
~~~

- `upgrade` 使用本地源码。无 Runtime 且内容和版本未变时，`Already up to date` 表示没有新回退点。完整组合会重新编译。
- `rollback` 出现 `Restore` 时退回关联的上一版。**出现 `No previous release` 会移除当前安装。** `uninstall` 直接归档并移除，保留用户偏好与历史归档。
- 移除前先在 Orca 恢复原命令。核对预览并确认后，仅对选定的操作追加 `--apply`，完成后重跑诊断。升级或恢复时，当前或恢复来源为 `off` 就保持关闭，否则从 `observe` 开始。

**旧启动器或个人 Hook**　先用合成数据演练。看到 `Synthetic backup verified` 表示样例备份摘要一致，临时目录自动删除。真实环境仍需独立备份。

~~~powershell
python -B -X utf8 scripts/migration_demo.py --verify-backup
~~~

记录并校验原命令及参数、策略、Hook、共享技能和个人规则的备份。先在独立副本演练恢复，确认后再等待相关 Worker 退出并隔离冲突项。仅移走重复派单规则，保留个人保护规则。切换后核实只加载一套 Hook，比较原生与包装启动的模型、审批和权限。失败就暂停派单，先排除中断，再归档新组件、恢复原文件和命令并核对摘要。[迁移细节](setup.md#旧实例迁移演练)

## 遇到问题先看哪里

| 现象 | 下一步 |
| --- | --- |
| `BLOCKED` 或 `codex_home` | 核对目标、同名技能、旧 Hook 和 `CODEX_HOME`。实际安装要求目标下的默认 `.codex`，不要为绕过检查清空现用设置 |
| `damaged`、文件被占用 | 保存现场并对照清单与备份。关闭占用程序，重跑诊断，不能删除清单强装 |
| 没有日志或保留完整工具 | 默认组合没有启动器。完整组合检查实际启动命令、`DEGRADED.txt` 与 `logs/route-*.jsonl`。`would-local` 仅是观察结果，`matched-local` 表示路由命中。不要为换工具重发 |
| 派单被拒或回执丢失 | 先查原 Task 和 Dispatch，再核对五段任务书、绝对路径、模型及档位，避免重复派单 |

如有 `operation.lock`、`operation.json` 或 `stage-*` 残留，先确认维护进程均已退出并独立备份现场，再在原目标运行只读预览。

~~~powershell
python -B -X utf8 bridge.py recover --home "$HOME"
~~~

`Reverse` 列出已移动项的撤回方向，`Pending` 表示尚未移动。`All moves complete` 时先核对最终清单。`No usable journal` 时保留现场，不能靠残锁推断进度。`recover` 不支持 `--apply`，不要自动删锁或重复升级。[中断恢复](setup.md#中断恢复预览)

## 从任务书到验收

下面用一个假设的 Python 项目举例，文件不在 Bridge 仓库中。先把目标文件、基线和断言换成实际内容。每单只保存一份完整的五段正文，使用本地 UTF-8 的 `.md` 或 `.txt` 文件，最大 128 KiB。标题独占一行。技能填双方已确认的名称，无额外要求时填“无”。遇到联网、图片、浏览器、MCP 或工具需求不明时使用 `工具需求：full`。`--environment local` 选择本机 Orca，与精简工具无关。

在 Bridge 根目录运行以下脚本只会生成参数。先把 `MODEL_ID` 换成获准使用的模型。L0 到 L3 分别对应 low、medium、high、xhigh。每个轻量候选都重新生成标题，重试也不能复用。

~~~powershell
python -B -X utf8 skills/orca-codex-orchestrator/scripts/pick_codex_flags.py L1 --model MODEL_ID --local-title
~~~

**下一行是可能计费的真实派单模板，不属于试装。** 主控须先获得用户对平台、模型、工具权限、任务数量、时限及费用的授权，核对 Orca 原生 ACP 的当前 Run 和目标工作树。用实际任务文件的字面绝对路径替换 `ABSOLUTE_SPEC_PATH`，末尾模型、档位和标题按脚本输出填入。在目标工作区通过一次 `run_command` 只派一单。

~~~text
& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "ABSOLUTE_SPEC_PATH" --worktree current --agent codex --model MODEL_ID --effort medium --task-title TASK_TITLE --json
~~~

### 1. 纯本地实施

~~~text
【执行边界】
任务类型：IMPLEMENTATION
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。保护已有改动，不提交。歧义按前言 ask，结束时 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
修复 total([]) 抛出异常的问题。空列表应返回整数 0，非空求和结果保持不变。
【目标文件】
只改 totals.py 与 tests/test_totals.py。对照派单时 HEAD，任一文件已有改动则停下报告。
【验收命令与自检闭环】
先写空列表回归，用 python -m unittest discover -s tests -p test_totals.py 看到预期失败，再最小修复。复跑覆盖负数与非空输入。最多两轮自检，报告退出码和未测项。
~~~

### 2. 完整工具任务

~~~text
【执行边界】
任务类型：READONLY
工具需求：full
能力范围：浏览器
禁止递归编排，禁止委派或派单。只读，不写文件。按前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
用已批准的浏览器查看本地静态预览，核对空购物车提示。禁止登录、提交表单或访问外部站点。
【目标文件】
只看 preview/cart.html 的已有静态内容及渲染结果。
【验收命令】
在 375 和 1280 像素宽度核对提示是否可见且不重叠。回传文字观察结果，无法打开时报告阻塞。
~~~

### 3. 在同一 Run 并发分流

确认示例 2 的静态预览独立于示例 1，二者读写范围不交叉。主控可先后派出两单，无需等待首单完成。分别记录标题、Task 和 Dispatch，按标识核对回执，不按返回顺序配对。只有 Runtime 已启用、当前工作树、声明与正文一致且其余核对通过时，示例 1 才能精简。示例 2 始终保留完整配置。完整工具不扩大权限，精简工具不隔离网络。若写入范围可能重叠，串行执行或使用 `--worktree new-child --name CHILD_NAME` 隔离，子工作树保留完整配置。

### 4. 独立审查

等实施完成，在能看到未提交差异的同一工作树新开只读会话。

~~~text
【执行边界】
任务类型：INDEPENDENT_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。新会话只读，不修代码。按前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
独立核对空列表是否返回整数 0，以及非空列表的行为是否保持。检查回归用例能否区分旧实现。
【目标文件】
以派单前干净的 HEAD 为基线，只看 totals.py 与 tests/test_totals.py，包括暂存、未暂存和新增文件。
【验收命令】
只读核对 git status --short、git diff HEAD 和新增文件全文。给出 APPROVE、REQUEST_CHANGES 或 BLOCKED，附问题编号、严重度、行号、影响、证据和未测项。
~~~

### 5. 定向复审

假设审查发现 R1，实施者修复后再开新的只读会话。传入原问题和最新差异范围。

~~~text
【执行边界】
任务类型：RE_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。新会话只读，不修代码。按前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
只复核 R1，先前的空列表断言也接受 False。确认实现和用例能区分整数 0 与 False，并检查修复是否影响负数。
【目标文件】
只看 totals.py 与 tests/test_totals.py 从原 HEAD 到当前工作区的差异和新增内容。
【验收命令】
逐项核对 R1 的修复和相邻断言。标出已解决、未解决或证据不足，附行号、未测项和 APPROVE、REQUEST_CHANGES 或 BLOCKED。
~~~

只有带可信 Task 和 Dispatch 前言的 Worker 才向原派单回一次 `worker_done`。执行状态 `succeeded` 与审查结论 `REQUEST_CHANGES` 可以同时成立。主控核对原始差异、退出码和未测项后最终验收。[更多命令与回执排查](orca-guide.md)
