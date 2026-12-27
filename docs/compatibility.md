# 兼容范围

| 组件 | 当前目标 | 适用范围 |
| --- | --- | --- |
| 通用源码与插件 | Python 3.11+，插件清单 0.1.0 | 技能、插件与可选运行组件，按组合检查 |
| 维护 CLI 候选 | 1.1.1，Windows x64，Python 3.12 和 Windows Python 启动器 | 独立诊断、已有布局迁移与恢复 |
| 基础与随包路由 | 1.1.0 | 兼容旧版 1.0.0、1.0.1 的受管记录，首次升级需停机 |
| 命令与编译 | Node.js 18+、npm、Git for Windows、.NET Framework 编译器 | npx、Git Bash、固定入口及隔离测试 |
| 宿主 | Orca、Antigravity CLI、npm 安装的 Codex CLI | 实际支持取决于命令、路径、权限和接口检查 |

参考[已测试组合](release.md#本地验证环境)和[验证说明](verification.md)。当前候选不保证其他平台、任意旧插件或未来宿主组合。依赖变化应重新核验。缺少可信能力证据时保留完整工具，默认 `observe`。
