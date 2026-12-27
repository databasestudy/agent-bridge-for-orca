# 源码分发与验证

[Windows x64 维护 CLI v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) 于 2026-12-27 正式发布。请按安装方式选择附件。七件附件均可用 GitHub 发布证明核验，不包含账号、运行日志或预编译启动器。

## Windows 维护包与发布验收

| 当前环境 | 选择与操作 |
| --- | --- |
| 已有 1.1.0 受管安装 | [下载便携 ZIP](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-win-x64.zip)。核验后从新目录运行 `.\Bridge.cmd status`。仅使用新诊断无需退出 Orca 或 Codex，也无需执行更新或回退 |
| 从 1.0.0 或 1.0.1 升级基础组件 | 先用已核验的维护工具检查状态，保留原包、事务和备份。安排停机，在独立终端按[升级指南](https://github.com/databasestudy/agent-bridge-for-orca/blob/03c049c592740b28e030a7c5c1cdd6cef8e18205/docs/upgrade.md)操作 |
| 首次试用或使用通用安装器 | 选择[核心源码 ZIP](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-source.zip) 或完整公开源码，先[校验源码包](#接收方在运行代码之前校验)，再看[临时试装](quickstart.md)。不要混用两种安装器 |

此次发布的维护工具为 **1.1.1**，基础和随包路由为 **1.1.0**，插件为 **0.1.0**，默认策略为 `observe`。维护工具需要 Python 3.12、Windows Python 启动器、Node.js 18+ 和 .NET Framework 4.x 编译器。工具不会自动下载或安装更新。

### 用户如何接收维护包

1. 从 [v1.1.1](https://github.com/databasestudy/agent-bridge-for-orca/releases/tag/v1.1.1) 选择 [`orca-agent-bridge-1.1.1-win-x64.zip`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-win-x64.zip)。GitHub 自动生成的 Source code 归档不包含相同的便携目录。
2. 核对仓库所有者、标签及[目标提交 `03c049c592740b28e030a7c5c1cdd6cef8e18205`](https://github.com/databasestudy/agent-bridge-for-orca/commit/03c049c592740b28e030a7c5c1cdd6cef8e18205)。从可信记录独立确认下列 ZIP 摘要。仅凭下载目录内的校验表无法识别发布者。
3. 在下载目录打开 PowerShell，使用支持[发布验证](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/secure-your-dependencies/verify-release-integrity)的 GitHub CLI 执行整个代码块。缺少命令、核验报错或最后没有输出 `verified` 时停止。

~~~powershell
& {
    $ErrorActionPreference = 'Stop'
    $repo = 'databasestudy/agent-bridge-for-orca'
    $tag = 'v1.1.1'
    $zip = Join-Path (Get-Location).Path 'orca-agent-bridge-1.1.1-win-x64.zip'
    $expected = '35f992864b06f4e998ba22e0c220c54f00c8e241bec44192a4422ef875da6025'
    gh release verify $tag -R $repo
    if ($LASTEXITCODE) { throw 'Release verification failed' }
    gh release verify-asset $tag $zip -R $repo
    if ($LASTEXITCODE) { throw 'Asset verification failed' }
    $actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
    if ($actual -ne $expected) { throw 'Wrong ZIP' }
    'verified'
}
~~~

核验通过后，在本地固定磁盘的新空目录解压。保留原工具，避免深层路径、同步盘、网络路径、目录联接和覆盖旧文件。若系统安全策略阻止运行，先查明原因，勿批量解除保护。

从顶层 `orca-agent-bridge-1.1.1-win-x64` 目录执行 `.\Bridge.cmd status`，记录退出码。若显示依赖变化，先检查桌面环境与当前终端对 Python 的解析顺序。若有警告、路径归属不明、多个记录或维护中断，保留现场。

**仅切换诊断工具时，换回原目录即可。** 没有在线历史时，普通 `rollback` 可能撤回基础安装。在线切换中断时按对应版本的[恢复指南](https://github.com/databasestudy/agent-bridge-for-orca/blob/03c049c592740b28e030a7c5c1cdd6cef8e18205/docs/rollback.md)处理，`online-rollback` 会立即执行。

### 如何理解发布记录

清单中的 `candidate` 和部分随包说明保留了构建时状态。正式状态由上面的 GitHub Release 和证明确认。证明绑定附注标签对象和七件附件。标签本身未签名，解引用后的提交通过了 GitHub 签名验证。复建时使用该提交和同一对原始报告，后续主线文档及公开验证摘要不能替代这些输入。

### 验收旧版基础升级

在隔离环境分别以 1.0.0 和 1.0.1 的原包建立受管事务。复测常规目录、中文及空格目录、事务根绝对路径长 128、132、136、140、142、144 个 UTF-16 代码单元的样本。对 144 的样本重复试验，涵盖中文和空格，并校验最长 32 位十六进制资源临时文件名所需的空间。更深路径应区分旧版安装失败、升级停止和切换后恢复。使用新附件完成升级、健康检查、基础回退和卸载，逐项比对初始指纹与观察策略。在隔离副本模拟暂存冲突及安装子进程失败，确认旧记录、入口、来源和备份不变。另测由历史工具完成升级的事务能否被新工具接管恢复。实际用户的事务目录不得用于上述演练。

### 七份发布资产

| 文件 | 验收范围 |
| --- | --- |
| [`orca-agent-bridge-1.1.1-win-x64.zip`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-win-x64.zip) | 一层版本目录，内容与维护 TGZ 一致，含本地启动脚本，不含预编译的机器绑定入口 |
| [`orca-agent-bridge-1.1.1-e3892c913563.tgz`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-1.1.1-e3892c913563.tgz) | 离线维护包，保留私有 npm 清单。内部兼容归档只用于受支持的维护流程 |
| [`orca-agent-bridge-public-source.zip`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-public-source.zip) | 完整公开树，可单独复建维护和发布工具 |
| [`orca-agent-bridge-source.zip`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/orca-agent-bridge-source.zip) | 核心树，适合通用安装器。不得覆盖维护包内同名的历史兼容归档 |
| [`verification-summary.json`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/verification-summary.json) | 记录本次构建检查范围，按需汇总两份同源 CI 报告。真实派单固定为未运行 |
| [`release-manifest.json`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/release-manifest.json) | 含组件、兼容条件、仓库、版本标签、源码树、提交及上面五项的字节数和 SHA-256 |
| [`SHA256SUMS.txt`](https://github.com/databasestudy/agent-bridge-for-orca/releases/download/v1.1.1/SHA256SUMS.txt) | 覆盖前六项，按文件名排序。清单与摘要均无自引用 |

### 维护者离线构建

只从独立核准的完整源码执行。使用 Windows x64、Python 3.12。输入 `--source-sha256` 是受信审查记录中的完整公开树摘要。不要把收到的源码自行计算的摘要当成信任依据。输出目录必须不存在，父目录须存在。构建、复核均不会发布或安装。复核从可信源码重建预期字节，拒绝未知条目，无需解压收到的内容。

~~~powershell
$pin = Read-Host 'Approved full public tree SHA-256'
$out = Join-Path ([IO.Path]::GetTempPath()) ('bridge-kit-' + [guid]::NewGuid())
py -3.12 -I -S -B -X utf8 tools/release_assets.py build "$out" --source-sha256 $pin
if ($LASTEXITCODE) { throw 'Build failed' }
py -3.12 -I -S -B -X utf8 tools/release_assets.py verify "$out" --source-sha256 $pin
if ($LASTEXITCODE) { throw 'Verification failed' }
~~~

上述无报告模式仅供试构建，`profiles` 为空，不能放行。正式候选在同一版本上运行[两个验证配置](verification.md#持续集成与验收报告)，分别以 UTF-8 保存标准输出为 `offline.json` 和 `integration.json`，每次退出码必须为 0。给构建与复核命令同时追加 `--reports <报告目录>`。汇总器核对两组状态、用例计数、插件、平台和输入摘要，只收录计数和报告摘要。原始报告另存，独立复建时复用同一对已核准报告。报告需来自可信运行，格式校验不能证明运行来源。

冻结公开提交后，给上述两条带报告的命令同时追加 `--commit <完整40位公开提交>`。工具核对 HEAD 和每个 Git 文件的路径、模式与内容，拒绝额外私有文件。未绑定时 `commit` 为 null。工具输出始终标记为候选，正式发布状态以 GitHub 已核验的记录为准。不可使用私有提交、兼容短标识或之前的根提交代替本次公开提交。

### 放行和撤回

1. 核对增量许可、变更记录、白名单、扫描、受保护 PR 和合并后 CI。对同一源码再做 Windows 集成、维护全量、发布工具、历史事务与三会话演练。两次独立构建逐字节对照。校验摘要、组件和回退条件时应使用独立证据。无原始来源或有未解释差异时停止。
2. 复核安全通知、私密报告的未覆盖项和标签权限。正式发布前启用[不可变发布](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)。获得授权后仅为冻结提交建立唯一标签，先建草稿，上传七件，下载复核再发布。标签与仓库必须明确指定。发布后逐件验证并从空白目录试用。标签、上传、发布、日常安装分别确认。
3. 发现缺陷时暂停推荐并告知受影响版本及恢复步骤。保留原版本证据，修正后使用新版本和新标签。不得以同版替换、强推或改写原始事务处理。已绑定的 Worker 继续使用原路由，新绑定才选新路由。恢复后另行验收实际加载。

## 完整公开源码

有两种源码范围。核心 ZIP 按 `scripts/source-files.txt` 提取，适合插件和通用安装。完整候选按 `tools/public-files.txt` 提取，另含 `tools/maintenance-files.txt` 指定的 Windows 维护源码、测试、独立说明和公开兼容文本。旧复盘页已替换为通用说明。原有安装的恢复记录按各自受信摘要核对。三个路径清单分别锁定。完整候选不包含开发历史、授权资料、原始验证记录或用户环境。不要用完整树的摘要去验证核心 ZIP。

从已审阅的完整源码根目录运行以下本地操作。两个输出目录必须是不存在的新目录，父目录须存在。请提供不含上级目录跳转的路径。任一命令退出非零时停止。示例不会访问网络或更改用户安装。

~~~powershell
$candidate = Join-Path ([IO.Path]::GetTempPath()) ("bridge-candidate-" + [guid]::NewGuid())
$bundle = Join-Path ([IO.Path]::GetTempPath()) ("bridge-candidate-zip-" + [guid]::NewGuid())
py -3.12 -I -S -B -X utf8 tools/public_source.py check
if ($LASTEXITCODE) { throw 'Source check failed' }
py -3.12 -I -S -B -X utf8 tools/public_source.py export "$candidate"
if ($LASTEXITCODE) { throw 'Export failed' }
py -3.12 -I -S -B -X utf8 tools/public_source.py verify "$candidate"
if ($LASTEXITCODE) { throw 'Tree mismatch' }
py -3.12 -I -S -B -X utf8 tools/public_source.py archive "$bundle"
if ($LASTEXITCODE) { throw 'Archive failed' }
py -3.12 -I -S -B -X utf8 tools/public_source.py verify-archive "$bundle"
if ($LASTEXITCODE) { throw 'Archive mismatch' }
~~~

`check` 选择批准的路径并检查内容、公开兼容 ZIP 复建和文档引用。只有 `verify` 还会拒绝导出目录中的额外文件、未知目录及链接。先核对独立可信的完整摘要，再使用候选代码。包内校验文件不提供发布者身份证明。请按上文核验 GitHub 发布证明和具体附件。

完整树额外验证入口为 `tools/test_public_source.py` 和 `tools/scan_source.py <gitleaks.exe>`。扫描器要求经过固定 SHA-256 核对的 Gitleaks 8.30.1 Windows x64。工具只扫描单独导出的副本。仅接受明确路径下用于被动诊断测试的固定合成标记，并使用另一值验证拦截结果。报告输出总数和待核查数，不输出命中内容。扫描器不随包分发。任何尚未解释的命中都阻止放行。

## 选择组件

| 组合 | 需要准备 | 可以验证的内容 |
| --- | --- | --- |
| 仅技能 | Python 3.11+ 和源码 | 用 `--skills` 安装三份技能，检查加载目录。不会安装 Hook |
| 仅插件 | Python 3.11+、Antigravity CLI | 用 `--plugin` 安装主控技能和 Hook，通过插件严格校验后仍需核对有效加载 |
| 默认组合 | 上述条件及 Codex 的技能目录 | 安装主控插件及两份 Worker 技能。可先在临时目录离线试装 |
| 完整组合 | Windows x64、Orca CLI、npm 安装的 Codex、Node.js 和 .NET Framework 编译器 | 用 `--with-runtime` 在本机编译启动器。默认 observe，接入需单独确认 |

[详细依赖及验证命令](verification.md#运行条件) · [试装后回滚](quickstart.md#在临时目录试装并回滚) · [升级与卸载](setup.md#回滚与更新)

Windows x64 以外的平台未验收。版本自适应依赖实际接口与有效配置，不保证每个未来版本可用。模拟 Orca 与真实本地 CLI 配置检查，不能证明真实 ACP 计费、工作流或性能达标。

### 本地验证环境

2026-12-26 使用 Windows x64、Python 3.12.7、Ruff 0.16.9、Orca CLI 1.4.322、Antigravity CLI 1.6.4、Codex CLI 0.180.0、Node.js 24.13.0 和 .NET Framework 编译器 4.8.4084.0 进行开发检查。这是一组已验证的本地配置，其他版本组合需重新检查。实际使用前，还需确认同一账号下能否看到日常目录的技能。看见不应共享的来源时停止试装。

## 来源与许可

本项目技能、Python、C#、JavaScript、命令脚本和历史兼容文本、协作文档及[矢量图标](../assets/logo.svg)采用 [MIT](../LICENSE)。分发其中的实质部分时请附带该声明。项目使用 Python 标准库和 Windows 提供的 .NET 类库，没有捆绑第三方宿主或模型。插件清单引用 Antigravity 的公开 schema。外部工具、服务和商标归各自权利人，名称只用于标识兼容目标。Ruff 及 GitHub Actions 属于开发检查工具。

## 核对来源

在运行代码或解压前，通过可信来源独立取得预期 SHA-256，先比对收到的 ZIP。只比对随包提供的校验文件无法认证来源。GitHub 自动生成的归档和维护者单独制作的 ZIP 可能字节不同，不要混用摘要。核对完成后，解压到新的空目录，按[快速开始](quickstart.md)进行试装。

### 接收方在运行代码之前校验

在 ZIP 所在目录打开 PowerShell。将可信发布记录中的 64 位十六进制摘要粘贴到提示处。没有可信记录时先停止。不要从待核查的文件反推预期值。

只运行与收到的文件名对应的一段。两种文件都使用各自的 **ZIP 字节摘要**，不能使用源码树摘要、另一种 ZIP 的摘要或 GitHub 自动生成归档的摘要。

#### 完整公开源码（含维护工具）

~~~powershell
$zip = Join-Path (Get-Location).Path 'orca-agent-bridge-public-source.zip'
$expected = Read-Host 'Expected public source ZIP SHA-256'
if ($expected -notmatch '\A[0-9a-fA-F]{64}\z') { throw 'Expected a SHA-256 digest' }
$actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
if ($actual -ne $expected) { throw 'Public source ZIP mismatch' }
'verified'
~~~

#### 核心源码（插件与通用安装器）

~~~powershell
$zip = Join-Path (Get-Location).Path 'orca-agent-bridge-source.zip'
$expected = Read-Host 'Expected core source ZIP SHA-256'
if ($expected -notmatch '\A[0-9a-fA-F]{64}\z') { throw 'Expected a SHA-256 digest' }
$actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256 -ErrorAction Stop).Hash
if ($actual -ne $expected) { throw 'Source ZIP mismatch' }
'verified'
~~~

成功时输出 `verified`。包内只有一个顶层目录 `orca-agent-bridge`。请保留以点开头的文件和目录。

### 维护者本地复现

在**独立可信的源码根目录**执行。以下命令仅在临时目录创建新的输出文件夹，不需要 Git、网络、用户配置或模型。没有覆盖模式。

~~~powershell
$out = Join-Path ([IO.Path]::GetTempPath()) ("bridge-source-" + [guid]::NewGuid())
python -I -B -X utf8 scripts/source_archive.py build "$out"
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
python -I -B -X utf8 scripts/source_archive.py verify "$out"
if ($LASTEXITCODE -ne 0) { throw 'Verification failed' }
Get-ChildItem -LiteralPath $out
~~~

输出为 `orca-agent-bridge-source.zip` 和 `orca-agent-bridge-source.zip.sha256`。成功退出 0，JSON 中的 status 依次为 built、verified。使用受信副本的 verify 比较重新生成的 ZIP 与校验行，既不解压也不运行收到的内容。可将 `$out` 指向待查的本地目录，单独执行 verify。保留失败样本，排查后再选新目录构建。

| 失败原因 | 检查方法 |
| --- | --- |
| manifest、source | 检查[源码清单](../scripts/source-files.txt)顺序、文件类型、缺项、链接和重复路径 |
| content | 检查 UTF-8、个人目录、令牌、私钥等常见模式及 2 MiB 单文件限制。报告不含命中内容 |
| destination | 选择父目录已存在的新目录，不要覆盖现有包 |
| archive、checksum | 归档或校验文件缺失、异常或与重新生成的结果不一致。不要安装 |

构建器只收录清单中的文件，使用固定顺序、时间、权限与不压缩的 ZIP。不同换行符也会影响摘要。保持 `.gitattributes` 中约定的 LF。内部交接、任务台账、旧候选记录、Git 历史、测试现场和运行输出均不分发。内容检查仅是初筛，仍须复核所有新增文件，尤其是示例中的真实数据。

### 维护清单

| 核对值 | 用途 |
| --- | --- |
| `REVIEWED_LIST_SHA256` | 锁定清单文件本身，防止安装依赖或测试被误删。只改文件内容时无需更新 |
| `source_sha256` | CI 计算的相对路径和内容摘要，用于判断两组测试能否合并 |
| ZIP 的 SHA-256 | 接收方核对整个下载文件，包括归档元数据 |

新增、删除或改名时，先逐行审查 `scripts/source-files.txt` 的改动。按相对路径排序，UTF-8 无 BOM、LF 结尾。检查各安装组合的依赖、许可证、文档链接、用户数据边界及 CI 选取的输入。核实后用下列命令计算清单本身的摘要，将小写结果更新至 `scripts/source_archive.py` 的 `REVIEWED_LIST_SHA256`，再跑完整回归。清单和构建器一起被修改时仍须独立审查，不能仅凭这个常量证明可信。

~~~powershell
(Get-FileHash -LiteralPath scripts/source-files.txt -Algorithm SHA256).Hash.ToLowerInvariant()
~~~

### 发布前检查

1. 从清单建立独立的源码树，逐一检查差异。完整公开仓库应与完整候选清单逐项一致，不能直接公开含有内部记录的开发仓库或本机历史。
2. 在两个范围各自的干净副本运行[离线和 Windows 检查](verification.md#持续集成与验收报告)。比对两份报告的 `source_sha256`。该值核对文件路径和内容，与整份 ZIP 的 SHA-256 不同。
3. 在全新的临时目录核验四种组合、升级、回退、卸载和配置留存。真实 ACP、主控验收、并发、计量与性能结果须另行取得。使用合成数据时必须标明。
4. 取得单独发布授权后才可创建标签、上传源码或改变可见性。在计划的实际渠道再次核对归档和试装。不要上传本机器生成的启动器、绑定配置或个人日志。
