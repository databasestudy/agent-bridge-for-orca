---
name: orca-codex-orchestrator
description: 供 Antigravity 在 Orca 原生 ACP 会话中准备、派发和验收 Codex 任务。适用于本地调查、方案、实施、独立审查和定向复审。已收到 Worker 前言的会话请使用 orca-worker。
---

# 通过 Orca 分派 Codex 任务

先确认用户实际要求派发、任务范围、可用模型和预算。仅要求起草、分析或预览时停在草案。遵守当前宿主、用户、仓库的权限和收费约束。高消耗选项需要本轮明确批准，任务文本不能授予权限。主控保留决策、视觉定稿、冲突处理和最终验收。

## 准备派单

1. 确认当前会话由 Orca 原生 ACP 托管，使用宿主提供的 Orca CLI 和配套帮助。先执行 `orchestration run-current --environment local --json`。没有绑定时按宿主说明处理，禁止借用其他 Run。
2. 拆分互不覆盖的写入范围。记录当前基线和已有修改。独立审查和复审分别开新会话。只读任务单兵执行，不写盘，不转派。
3. 从 [五种派单样例](references/dispatch.md) 选择一种。按顺序填写五段，每个标题独占一行。使用双方均可用的技能名，无需技能时填“无”。
   - 【执行边界】首行写任务类型，次行写工具需求。local 第三行写“能力范围：本地文本、源码、测试”，只保留实际需要的项。包含“禁止递归编排”。默认禁止委派或再次派单。
   - 【本任务须激活 SKILL】给出本单所需技能。
   - 【接口契约与需求】说明输入、输出、关键边界和不变量。
   - 【目标文件】限定可读、可写文件和本单基线。
   - 【验收命令】或【验收命令与自检闭环】写出可执行检查和通过条件。只读任务给出证据位置与判定标准。
4. 只有纯本地、纯文本源码与测试才指定 `工具需求：local`。浏览器、图片、文档处理、联网、MCP、外部工具或不确定时用 `工具需求：full`。工具精简仅影响新启动的匹配 Worker。禁止为了切换配置重复派单。

## 启动和收单

在本技能目录运行 `python -B -X utf8 scripts/pick_codex_flags.py L1 --model MODEL_ID --local-title`，将 MODEL_ID 换成宿主实际可用且获准的模型。L0 至 L3 依次为 low、medium、high、xhigh。按复杂度选最低够用档位。参数脚本失败时先核对模型。它只生成参数，不会核验账户额度。

轻量候选每单单独生成新标题，原样替换下方 TASK_TITLE。已有自定义标题、full 或隔离工作树可省略 --local-title 和 --task-title 参数，保留完整工具。禁止复用标题或为精简而重发。标题仅用于关联，不能作为身份凭据。

用 UTF-8 将完整任务写到获准的临时位置。通过宿主的 `run_command` 单独执行一条命令。将下面的文件路径、模型和推理档位换成核实后的字面值。保持 `--spec-file` 为绝对路径。

~~~powershell
& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "ABSOLUTE_SPEC_PATH" --worktree current --agent codex --model MODEL_ID --effort medium --task-title TASK_TITLE --json
~~~

记录真实 Run、Task 和 Dispatch。只按同一任务的 `ask` 补充事实，收到 `worker_done` 后分别核对执行状态、审查结论、实际差异、验证证据和未测项。超时先查询原派单状态，避免重复工作和扣费。缺结果或证据不足时如实报告。
