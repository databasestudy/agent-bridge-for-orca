# 安装与回滚

<a id="doctor"></a>
## 只读环境诊断

使用 Python 3.11+ 在源码根目录运行。指定已有的本地目录。下列命令仅检查文件和安装元数据，不启动 CLI 或模型，不读取账户和任务，不写日志、锁或缓存。

~~~powershell
python -B -X utf8 bridge.py doctor --home "$HOME"
python -B -X utf8 bridge.py doctor --home "$HOME" --component skills
python -B -X utf8 bridge.py doctor --home "$HOME" --component plugin
python -B -X utf8 bridge.py doctor --home "$HOME" --component runtime --json
~~~

默认检查全部组件。程序发现使用运行命令的宿主环境，安装检查只看目标目录。用临时目录试验时，仍会看到宿主已安装的程序。自定义 CODEX_HOME 与目标不一致时，涉及 Codex 的检查会阻塞，不会改用自定义目录。插件和技能的分项检查不要求编译器。默认检查中缺少可选 Windows 构建依赖只告警，显式指定 runtime 时阻塞。

| 结果 | 下一步 |
| --- | --- |
| OK | 当前文件检查通过。程序存在不能证明兼容或已加载 |
| WARN | 核对可选依赖、降级标志或策略，再决定是否使用运行组件 |
| BLOCKED | 保留现场，先处理冲突或核对备份。不要直接运行安装、回滚或删除锁 |
| UNKNOWN | 在 Antigravity 检查实际加载的插件、技能与 PreToolUse，在 Orca 核对 Codex 启动命令。需要验证兼容性时另跑隔离测试 |
| NOT_APPLICABLE | 当前组合未使用这一组件，或平台不适用 |

退出码 0 表示所选范围无明确阻塞，仍可能有 WARN 或 UNKNOWN。1 表示阻塞或诊断失败。2 表示参数错误，例如混用 --apply、--with-runtime，此时错误写入标准错误。诊断不授权安装或迁移。

`--json` 返回 schema 1，包含 component、installation、blocked 和 checks。每项含 id、status、message、advice。自动化以 blocked 和退出码为准。installation 描述所选范围，可为 fresh、legacy、managed、mixed、unmanaged、damaged、incomplete 或 unknown。即使没有受管文件，也可能有共享技能或个人 Hook 冲突。

- 遇到旧启动器、已知个人 Hook 声明或共享技能时，先核对实际加载来源。声明存在只表示有重复风险。保留原命令，在隔离目录演练。此版本不会扫描所有第三方插件、读取 Orca 设置数据库或自动迁移。
- 遇到路径联接、不可读目录、损坏清单或文件差异时，先核对实际路径及备份。仅按当前支持的清单布局比对文件摘要。策略、日志、缓存和运行状态不作为静态程序文件校验。摘要一致只说明符合本地清单。
- 遇到 operation.lock 或 stage- 残留时，先确认是否有安装进程，保留目录与清单。安装预览和落盘前复查都使用所选组件的诊断规则。

## 已有协作配置

只想保留一份独立源码时，到这里即可。别在已正常派单的环境里重复安装。

先查看主控已经加载的技能与 Hook、Codex 侧的同名技能，以及 Orca 为 Codex 保存的启动命令。共享目录或目录联接可能让同一个技能同时出现在多处。仅技能安装也会检查默认主控插件目录中的同名技能，避免重复部署。安装器检查已知冲突位置，仍无法发现所有自定义加载位置，也不会迁移旧启动器、替换个人 Hook 或修改 Orca 设置。

需要迁移时，先保存原启动命令和自己的配置备份。用独立测试环境核实，再切换一套规则。不要把个人备份放进仓库。已启动的 Worker 沿用原设置。

## 隔离试装

第一次试装请按[中文快速开始](quickstart.md)或 [English quick start](quickstart.en.md) 完整执行。演练会处理继承的 CODEX_HOME，自动回滚并保留归档，无需 agy。后续示例中的 `$demo` 需另行指定为你选定的隔离目录。请先核对其绝对路径和 CODEX_HOME，避免使用现用环境。

若要校验安装后的插件，在另一次隔离安装完成、回滚前执行 `agy plugin validate "$demo/.gemini/config/plugins/orca-agent-bridge" --strict --json`。实际分流由 [Windows 验证脚本](verification.md) 检查，临时目录本身不会让应用切换配置。

## 新环境安装

先验证当前环境。需要 Python 3.11+，确保 Antigravity 运行 Hook 时能找到同一版本的 `python`。主控须在 Orca 提供的原生 ACP 会话中操作。

从下列四种组合选择一种。先预览，确认范围后以相同参数追加 --apply。这些示例会在带 `--apply` 时写入当前用户目录。

| install 选项 | 部署范围 |
| --- | --- |
| --skills | 主控技能放入 `.agents/skills/orca-codex-orchestrator`，两份 Worker 技能放入 `.codex/skills`。不安装 Hook。请核对主控是否加载共享技能 |
| --plugin | 仅 Antigravity 主控插件，含主控技能及 Hook |
| 无 | 主控插件和两份 Worker 技能 |
| --with-runtime | 默认组合加 Windows 启动器，保持 observe |

每个 home 只允许一份受管清单。以上选项互斥，重复安装会停止。更换组合前先核对并归档原组合。自定义 CODEX_HOME 与目标不一致时涉及 Codex 的检查会阻塞。隔离演练可在单独进程中使用不继承 CODEX_HOME 的临时环境，不修改现用设置。

~~~powershell
python -B -X utf8 bridge.py install --home "$HOME" --skills
python -B -X utf8 bridge.py install --home "$HOME" --plugin
~~~

安装器仅向空缺目标部署，不覆盖旧实例。先校验暂存文件，将新安装包与清单复制到 `.orca-agent-bridge/backup/<操作 ID>/`，核对摘要后再次检查冲突。此副本仅用于核对新安装内容，不能恢复原启动命令、账号或其他个人文件。配置与运行记录留在本机。

**主控技能、Hook 和两个 Worker 技能**

~~~powershell
python -B -X utf8 bridge.py install --home "$HOME"
python -B -X utf8 bridge.py install --home "$HOME" --apply
~~~

**包含 Windows 启动器的完整安装**

~~~powershell
python -B -X utf8 scripts/verify_windows.py
python -B -X utf8 bridge.py install --home "$HOME" --with-runtime
python -B -X utf8 bridge.py install --home "$HOME" --with-runtime --apply
~~~

| 相对用户目录的位置 | 内容 |
| --- | --- |
| `.gemini/config/plugins/orca-agent-bridge/` | 主控技能、派单样例、参数脚本和 Hook |
| `.codex/skills/orca-worker/` | 执行和回执规范 |
| `.codex/skills/orca-review/` | 独立审查与定向复审 |
| `.codex/orca-agent-bridge/` | 可选的本机编译程序、工具配置、日志和缓存 |
| `.orca-agent-bridge/installed.json` | 本次安装的组件和文件摘要，供核对与回滚 |

根目录的插件清单用于开发校验，能发现全部三个技能。安装脚本只将主控技能放进 Antigravity 插件。安装后在新会话确认插件、Hook 和 Worker 技能已加载。以宿主实际显示的信任、启用和审批状态为准。当前实现面向默认用户目录，尚未覆盖自定义 `CODEX_HOME`。

## 可选的自动分流

1. 先记录 Orca 中 Codex 的原启动命令。安装器不修改此项。
2. 仅当选择完整安装时，将 Orca 的 Codex 启动命令指向用户目录下 `.codex\orca-agent-bridge\launcher-v2.exe` 的实际绝对路径。不要覆盖系统里的 `codex.exe` 或修改全局 PATH。
3. 新安装的 `policy.json` 为 `{"mode":"observe"}`，只记录判定。等待已有授权的正常任务，检查 `logs/route-*.jsonl` 中是否出现预期的 `would-local` 和 `would-full`。无需专门发起额外的计费任务。
4. 确认适合当前环境后，可将同一文件改为 `{"mode":"enabled"}`。只有明确匹配的本地新 Worker 才精简工具。改为 `{"mode":"off"}` 可停止分流。文件变更不会重启会话。
5. 如出现 `DEGRADED.txt`，先查看原因。CLI 更新会触发重新检查。已知 MCP 服务增减、安装路径变化或本机 Python 被移除可能需要重新构建。完整配置也无法启动时，先恢复 Orca 的原命令。

## 模型与配置

可选用户文件为 `~/.orca-agent-bridge/config.toml`，参见[示例](../examples/config.example.toml)。已有文件先备份再手动合并。安装器不会创建或替换该文件。没有配置文件时沿用命令行和环境变量。已有文件需为 UTF-8、最多 64 KiB，并声明整数 `schema_version = 1`。

在主控技能目录运行 `python -B -X utf8 scripts/pick_codex_flags.py L1`。优先级从高到低为单个 `--model`、环境变量、用户配置。环境内 L0 优先 `ORCA_BRIDGE_LIGHT_MODEL`，其余使用 `ORCA_BRIDGE_MODEL`。配置内 L0 优先 `models.light`，然后用 `models.default`。空白示例中的空字符串表示未设置。无可用模型、重复参数、无效配置或未知字段会退出 2，不输出派单参数。即使指定了模型也会校验文件。

L0、L1、L2、L3 固定对应 low、medium、high、xhigh。可选的 effort 表用于核对映射，冲突会报错。旧版个人档位请先手工核对。模型可用性、预算和授权由主控核实。工具精简不会自动换模型。

可选的 `[routing]` 表只接受 `local_skills` 字符串数组，默认空。只填写双方已确认的本地文本技能名，例如 `["tdd"]`。不得添加编排技能。声明为“无”的任务不需要列表。即使列入也须通过正文、身份、派单归属、运行策略及兼容性检查。配置无效时参数脚本拒绝生成参数，运行组件保留完整工具。该文件不能修改审批、沙箱、权限、运行策略或命令行。现有 policy.json 和 local-worker.config.toml 分别管理模式及固定工具范围。

## 回滚与更新

以下命令只处理同一用户目录下有 `.orca-agent-bridge/installed.json` 的受管安装。现用旧版 Hook 和独立 Wrapper 不在此范围内，先看[旧实例迁移演练](#旧实例迁移演练)。维护命令从清单读取组合，不再传 `--skills`、`--plugin` 或 `--with-runtime`。

| 目的 | 操作和结果 |
| --- | --- |
| 暂停分流 | 将 Runtime 的 policy.json 设为 off。保留程序、技能和 Hook，已启动会话不变。若需停用插件，在宿主中单独操作 |
| 升级 | 从所选新源码根目录运行 `upgrade`。本地构建并核验后归档当前安装，部署同一组合。不会下载版本、变更模型或修改 Orca 设置 |
| 恢复旧版 | 用支持升级的安装器运行 `rollback`。预览出现 Restore 才会恢复清单关联的上一版。每次退一版，原归档保留 |
| 撤回首次安装 | 没有上一版时，`rollback` 显示 No previous release，执行后移除当前安装并归档。即使刚执行过无变化的升级，也应先核对这条提示 |
| 卸载 | `uninstall` 直接归档当前受管目录与清单，不激活旧版。保留个人偏好、备份及归档，不清空用户目录 |

**操作前**先记录并独立备份原启动命令、参数、个人配置与规则。等待相关 Worker 结束，暂停使用插件。卸载或撤回首次安装前，先在 Orca 中恢复原 Codex 命令。安装器不会读取或改写 Orca 设置数据库，无法替你找回未保存的命令。

在上文新建的隔离用户目录完成安装后，从目标版本源码目录预览所需的一项。替换为实际演练路径，勿顺序执行三项。

~~~powershell
python -B -X utf8 bridge.py upgrade --home "$demo"
python -B -X utf8 bridge.py rollback --home "$demo"
python -B -X utf8 bridge.py uninstall --home "$demo"
~~~

核对组件、路径和预期动作后，仅对选定的一条命令加 `--apply`。完成后用 `python -B -X utf8 bridge.py doctor --home "$demo"` 核对文件状态。重新启用前请检查宿主中的启动命令、插件和 Hook，只加载一套派单规则。

- 版本比较按三段数字进行，拒绝用低版本源码直接升级。同版本也比较静态文件摘要。无 Runtime 且版本与摘要相同会跳过，不会新增回退点。完整组合会重新编译，以更新本机绑定。
- 升级前核验现有受管文件，暂存待部署版本，在 `backup/<操作 ID>/` 保存并验证新包。原安装移入 `archive/<操作 ID>/`。新清单记录原归档编号和原清单 SHA-256。回滚校验编号、摘要、组合与原文件，不按目录时间挑选。清单损坏、文件漂移或受管目录出现额外内容时停止，先核对差异，不能靠删除清单强行继续。
- `config.toml` 等用户文件保留当前内容。旧策略、缓存、日志、派单记录留在归档，恢复版本时只复制受管静态文件，建立新的运行目录。当前策略或恢复来源为 off 时保持 off，其余从 observe 开始。不会自动接续 pilot 或 enabled。未知策略需先核对。
- 归档可能包含本机路径和个人数据。保留恢复所需文件，不把归档当作分发包。普通移动失败时安装器尝试按相反顺序撤回。若进程被中止或撤回遇到冲突，保留现场并使用下方预览。

## 中断恢复预览

~~~powershell
python -B -X utf8 bridge.py recover --home "$demo"
~~~

把 `$demo` 换成原操作使用的目录。**先确认所有安装和维护进程已经退出，暂停使用相关组件，另行备份现场。** `recover` 仅读取，不支持 `--apply`。不要凭锁文件的时间判断进程是否已经退出。

`install`、`upgrade`、`rollback`、`uninstall` 遇到 `operation.lock`、`operation.json` 或 `stage-*` 都会暂停。两个安装器争用同一目录时，只有一个能取得锁。另一个应等待前者退出，重新检查状态。锁内的操作 ID 用于确认归属，旧安装器可能留下空锁。

| 遇到的情况 | 如何核对和处理 |
| --- | --- |
| 文件占用或磁盘空间不足 | 关闭占用文件的程序或解决存储问题。运行 `doctor --home` 检查原组合。若操作已撤回且无残留，先重做预览，再决定是否重试 |
| 只有锁或暂存，没有可用记录 | `recover` 退出 1。操作可能尚未开始移动，也可能已完成。对照 `installed.json`、实际组件、备份和归档，不能只凭残锁判断成功或失败 |
| 有有效记录，显示 Reverse 和 Pending | Reverse 列出已经移动的项目，按显示的顺序人工核对还原方向。Pending 仍在原处，全部 Pending 表明尚无移动需要撤回。升级和恢复旧版先归档、再部署，撤回顺序相反 |
| 显示 All moves complete | 已经完成全部移动。核对最终清单、组件和归档，不要再执行一次升级或回滚 |
| 清单或记录损坏，文件被改动，或两端同时存在、同时缺失 | `recover` 退出 1。保留所有位置，先与独立备份核对。恢复依据不完整时不生成移动方案，也不要用备份覆盖个人改动 |

操作记录在首次移动前写入、同步并回读。每次移动或撤回前核对锁、记录、受管文件和目标位置。普通失败时安装器尝试逆序撤回，撤回遇到冲突会停止。失败暂存会尽量转入 `archive/failed-<操作 ID>`。未核验完成的副本可能保留在 `archive/partial-<操作 ID>`，不能用于恢复。通过校验的安装包才会进入 `backup/<操作 ID>`。

确认原操作已退出、所有文件去向及摘要都已核实且有独立备份后，才可将已结清的残留记录、暂存和锁移到单独的保留目录，最后处理锁。再次运行 `doctor --home` 核查。无法确认时保留现场。安装器不会自动清除遗留锁、续装、还原个人配置或切换 Orca。

## 旧实例迁移演练

在仓库根目录运行。下列命令仅使用自动创建和清理的合成环境，不接受现用目录参数。

~~~powershell
python -B -X utf8 scripts/migration_demo.py
python -B -X utf8 scripts/migration_demo.py --verify-backup
python -B -X utf8 scripts/verify_windows.py
~~~

前两条分别预览旧命令、冲突和保留项，以及额外生成独立副本、比对 SHA-256。演示中的启动器是占位文件。第三条包含 Windows 完整切换演练，使用临时配置、模拟 Orca 和本地 Codex。测试用当前构建模拟旧启动器，用文本文件模拟 Orca 保存的命令。演练结束不保留任何可供现用实例恢复的备份。

1. 记录完整启动命令和参数、策略、Hook 来源、共享技能与个人规则。独立保存原件及摘要，确认可读且一致。真实迁移须另行确认，待相关 Worker 退出后再操作。
2. 隔离旧派单 Hook、冲突技能和旧启动器。若同一文件还包含个人规则，先拆分并独立验证，不能整份停用。合成样例仅含一个旧派单声明，个人规则单独存放。
3. 预览完整安装，解决冲突后在隔离环境部署，确认 observe。核对只有一套派单 Hook，再比较原生和包装启动时的模型、权限、工具配置及业务目录。实际宿主加载仍需单独核验。
4. 失败时暂停派单。检查中断记录、安装清单、命令和备份摘要。若安装器本身中断，先按上节预览。遇到冲突保留现场。确认安全后归档新组件，从独立备份还原原文件、策略和命令，复核摘要并验证旧入口。脚本中的切换和恢复函数仅供合成测试。
