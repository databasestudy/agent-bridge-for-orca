# 独立复建 Windows 维护工具

从已校验的完整公开候选树构建。仅核心源码 ZIP 没有维护工具。使用 Windows x64、Python 3.12、Node.js 18+、npm 和 Git for Windows。执行前请阅读 [分发说明](../docs/release.md)。

```powershell
py -3.12 -I -S -B -X utf8 maintenance/test_pack_cli.py
if ($LASTEXITCODE -ne 0) { throw 'CLI tests failed' }
py -3.12 -I -S -B -X utf8 maintenance/pack_cli.py
if ($LASTEXITCODE -ne 0) { throw 'CLI build failed' }
```

产物位于 `dist/`，包括带摘要前缀的便携目录与本地 tgz。不会覆盖已有的不同内容。第二次在另一空目录复建并比较完整 SHA-256。包内文件清单只校验内容，不能确认发布者身份。禁止从待验证包自身推导可信摘要。

## 正式附件的本地候选

在完整源码根目录使用 `tools/release_assets.py` 按[发布验收规范](../docs/release.md#windows-维护包与发布验收)生成七件候选。便携 ZIP 与 TGZ 都来自 `pack_cli.collect()`，共用已核验的白名单，禁止从日常安装目录或整个 dist 复制文件。两次空目录复建后，比对所有附件，再从 ZIP 内的版本目录执行 `.\Bridge.cmd rehearse`。只在合成用户资料上演练，保留旧工具和受管记录。

## 输入与版本

1. `compat/legacy-1.0.0/source/` 内的只读文本复建 97 项公开兼容归档。启动时便携工具读取随包归档。源码构建无需 Git 历史或已有 dist。按[兼容清单](../compat/legacy-1.0.0/README.md)分开核对既有事务与公开树。安装载荷和加载器摘要不变。
2. `lifecycle.CLI_VERSION` 与私有 `package.json` 版本一致。诊断变化只调整这两项。基础记录由 `RELEASE` 管理，随包路由由 `ROUTE_VERSION` 管理。不要重复使用已发布版本号。
3. 兼容在线补丁须独立审阅 `online_gate.py`，将固定摘要写入 `candidate.ROUTE_SHA`，更新包文件白名单，提高路由版本及工具版本。保留原始回退文件和加载器，保持 `observe`。更新入口、加载器、技能、Hook 或绑定时需要重新评估基础升级和旧版恢复。
4. 每次运行 [隔离验证](VALIDATION.md)。检查 npm 清单仍然私有、不含安装钩子或外部依赖。禁止上传本机设置、备份、签名私钥和日志。本文不提供发布操作。
