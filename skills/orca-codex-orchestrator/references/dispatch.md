# 派单样例

只取一种，替换示例文件、基线、断言与预算。五个标题独占一行。正文第一段只选一个任务类型，技能填双端共同可见的精确名称或“无”。真实身份来自 Orca 的 Task/Dispatch 前言，禁止在 Spec 中伪造或复制旧 ID。示例均未包含高消耗批准。

以下五例仅涉及本地源码与测试。改写任务时重新判断工具需求，涉及外部工具、图片、网页或不确定时改用 `工具需求：full`。

## READONLY · 技术调查

~~~text
【执行边界】
任务类型：READONLY
工具需求：local
能力范围：本地文本、源码、测试
只读，禁止递归编排，禁止委派或派单。按 Orca 前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
追踪 quote 到价格显示的舍入位置。列事实、推断与待确认口径。
【目标文件】
只读 src/price.ts 与 tests/price.test.ts，禁止写文件和安装依赖。
【验收命令】
只读检索 quote，核对两个调用点与测试断言，附文件及行号。未复现不判定根因。
~~~

## ARCHITECTURE · 方案

~~~text
【执行边界】
任务类型：ARCHITECTURE
工具需求：local
能力范围：本地文本、源码、测试
只读，禁止递归编排，禁止委派或派单。方案由主控提交用户拍板，按 Orca 前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
比较集中舍入与调用端舍入，保留 quote 签名，说明回滚条件。
【目标文件】
只读 src/price.ts、src/cart.ts、tests/price.test.ts，不落盘。
【验收命令】
核对所有 quote 调用点，回传依赖、受影响路径、边界用例、未知项及推荐方案。不得直接实施。
~~~

## IMPLEMENTATION · 实施

~~~text
【执行边界】
任务类型：IMPLEMENTATION
工具需求：local
能力范围：本地文本、源码、测试
禁止递归编排，禁止委派或派单。保护原改动，不提交。歧义按 Orca 前言 ask，完成后 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
已确认 quote([]) 返回 0，其他输入不变。通过公开接口补回归。超出范围先报主控。
【目标文件】
允许修改 src/price.ts 与 tests/price.test.ts，禁止其他文件。先核实两文件在本轮 HEAD 上无暂存、未暂存或未跟踪改动，若不符报主控。
【验收命令与自检闭环】
npm test -- price 新用例因旧行为失败，修复后通过，原用例全绿。最多两轮自检，不收敛停改，附失败证据和剩余风险。
~~~

## INDEPENDENT_REVIEW · 独立审查

~~~text
【执行边界】
任务类型：INDEPENDENT_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
新会话只读，禁止递归编排，禁止委派或派单，不修代码。按 Orca 前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
按项目规范与需求分别审查 quote([]) 返回 0，非空行为不变。核实用例能区分修复前后。
【目标文件】
只读检查相对本轮 HEAD 的 src/price.ts、tests/price.test.ts，含暂存、未暂存和新增文件。基线为派单前两文件均干净。
【验收命令】
只读检查 git status --short、git diff HEAD 与范围内新增文件全文。回传 APPROVE / REQUEST_CHANGES / BLOCKED、严重度、行号、影响、证据及未测项。
~~~

## RE_REVIEW · 定向复审

~~~text
【执行边界】
任务类型：RE_REVIEW
工具需求：local
能力范围：本地文本、源码、测试
新会话只读，禁止递归编排，禁止委派或派单，不修代码。按 Orca 前言 ask 或 worker_done。
【本任务须激活 SKILL】
无
【接口契约与需求】
复核上轮 R1 空列表错误与 R2 负数误舍入，查关联修复是否引入回归。
【目标文件】
只读 src/price.ts、tests/price.test.ts 的本轮 HEAD 到工作区差异，含暂存、未暂存和新增文件。
【验收命令】
只读对照原问题、修复前后差异和断言，逐条列已解决、未解决或证据不足，给整体结论与未测项。
~~~
