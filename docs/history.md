# 协作流程演进记录

## 主控和执行职责

主控负责划定任务范围、选择模型预算、确认审查独立性并验收回执。协作技能和派单前检查沿用同一约定。独立 Codex 会话不会因为普通引用或单个环境变量切换成 Worker。参见[主控技能](../skills/orca-codex-orchestrator/SKILL.md)和[派单检查](../hooks/dispatch_guard.py)。

## 通过 Hook 和启动器分流

推理档位由[参数脚本](../skills/orca-codex-orchestrator/scripts/pick_codex_flags.py)集中维护。任务所需能力与模型选择分别判断。对于证据不足或需要外部工具的任务，保留完整配置。性能数据使用[可复算的合成样例](../benchmarks/README.md)，不承诺特定收益。

## 固定入口与恢复

早期安装涉及不同的启动器和插件布局。Windows 维护工具保留与旧布局匹配的原件及受管记录。基础 1.1.0 通过固定入口为 Worker 会话选择版本，允许已绑定的会话继续运行原路由。后续诊断修复独立更新工具。既有版本记录的含义保持不变。

请按[分发说明](release.md)选择适用的源码，再按[验证说明](verification.md)核查本机环境。
