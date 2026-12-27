"""Validate Orca Codex dispatch templates, explicit model/effort,
and high-cost approval marker on `run_command`.

Contract (Antigravity hooks.json PreToolUse):
- Takes the decoded payload and returns a verdict for the hook entry point.
- Only inspects `orca` commands dispatching work to Codex (`orchestration worker-start` / `worktree create`).
- Validates:
  1. Spec file (when passed) is readable and non-empty (supports space/equals quotes and PowerShell backtick continuations).
  2. Standalone section headings exist WITH substantive non-placeholder bodies:
     - 【执行边界】 containing the anti-nesting rule
     - 【本任务须激活 SKILL】 (explicit 无 is valid)
     - 【接口契约与需求】
     - `【目标文件】` (with optional suffix like `（Scope Lock）`)
     - `【验收命令】` (or `【验收命令与自检闭环】`)
  3. On `orchestration worker-start --agent codex`, explicit `--model` and `--effort` are present
     (prevents silently inheriting Orca UI `xhigh`/`ultra` defaults).
  4. High-cost efforts (`max`, `ultra`, `persistent`) require an explicit approval marker in the Spec
     (`【高消耗批准】` with non-empty note, or `用户当轮已明确批准`).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/orca-codex-orchestrator/scripts"))
from bridge_rules import BOUNDARIES, EFFORT, MODEL, TASK_TYPES

PS_CONTINUATION_RE = re.compile(r"`\s*\r?\n\s*")

DISPATCH_CMD_RE = re.compile(
    r"(?:orca(?:\.exe)?|ORCA_CLI_COMMAND)['\"]?\s+(?:orchestration\s+worker-start|worktree\s+create)\b",
    re.IGNORECASE,
)

WORKER_START_RE = re.compile(
    r"(?:orca(?:\.exe)?|ORCA_CLI_COMMAND)['\"]?\s+orchestration\s+worker-start\b",
    re.IGNORECASE,
)

CODEX_TARGET_RE = re.compile(r"--agent(?:=|\s+)(?:['\"]?)codex\b", re.IGNORECASE)

HIGH_COST_EFFORTS = {"max", "ultra", "persistent"}

EXEMPT_MARKERS = (
    *BOUNDARIES,
    "豁免 captain-crew",
    "豁免captain-crew",
)

APPROVAL_TEXT_MARKERS = (
    "用户当轮已明确批准",
    "用户已明确批准",
)

PLACEHOLDER_LINE_RE = re.compile(
    r"^\s*[-*]?\s*(?:<[^>]+>|\[[^\]]+\]|待填|TBD|TODO|\.{3}|…)\s*$", re.IGNORECASE
)


def _extract_command_line(payload: dict) -> str:
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict):
        for key in ("CommandLine", "commandLine", "command", "cmd"):
            val = tool_call["args"].get(key)
            if isinstance(val, str):
                return val
    tool_input = payload.get("toolInput") or payload.get("tool_input") or {}
    if isinstance(tool_input, dict):
        for key in ("CommandLine", "commandLine", "command", "cmd"):
            val = tool_input.get(key)
            if isinstance(val, str):
                return val
    return ""


def _normalize_cmd(cmd: str) -> str:
    return PS_CONTINUATION_RE.sub(" ", cmd)


def _strip_outer_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


TOKEN_RE = re.compile(r"""(?:--?[A-Za-z0-9-]+=(?:"[^"]*"|'[^']*'|[^\s]+)|"[^"]*"|'[^']*'|[^\s]+)""")


def _tokenize(cmd: str) -> list[str]:
    norm = _normalize_cmd(cmd)
    return TOKEN_RE.findall(norm)


def _extract_flag_value(tokens: list[str], flag_names: tuple[str, ...]) -> str | None:
    names = {n.lower() for n in flag_names}
    i = 0
    while i < len(tokens):
        raw = tokens[i]
        tok = _strip_outer_quotes(raw)
        lower = tok.lower()
        if lower in names and i + 1 < len(tokens):
            return _strip_outer_quotes(tokens[i + 1])
        for name in names:
            prefix = name + "="
            if lower.startswith(prefix):
                return _strip_outer_quotes(tok[len(prefix) :])
        i += 1
    return None


def _extract_spec(tokens: list[str]) -> tuple[str | None, str | None]:
    """Return (spec_text, error_reason)."""
    spec_file = _extract_flag_value(tokens, ("--spec-file", "--prompt-file"))
    if spec_file is not None:
        if spec_file.startswith("$") or "%env:" in spec_file.lower():
            return None, "命令行 --spec-file 必须使用字面绝对路径，禁止传 Shell 变量。"
        spec_path = Path(spec_file)
        if not spec_path.is_absolute() or str(spec_path).startswith(("\\\\", "//")):
            return None, "请使用本地任务文件的字面绝对路径"
        if not spec_path.is_file():
            return None, "无法读取 --spec-file 指定的文件"
        try:
            if spec_path.stat().st_size > 131072:
                return None, "派单文件超过 128 KiB"
            return spec_path.read_text(encoding="utf-8-sig"), None
        except (OSError, UnicodeError):
            return None, "读取 --spec-file 失败，请使用可读的 UTF-8 文件"

    inline = _extract_flag_value(tokens, ("--spec", "--prompt", "--brief"))
    if inline is not None:
        return inline, None

    return None, "未提供 --spec-file 或 --spec 参数。"


def _parse_sections(spec_text: str) -> dict[str, str]:
    """Parse standalone 【Heading】 blocks into {heading_name: body_text}."""
    # A coordinator may format the five ordinary titles as Markdown headings.
    # Match whole lines only. Approval markers retain their existing grammar.
    spec_text = re.sub(
        r"(?m)^[ \t]*#{1,6}[ \t]+(?:[1-5][.、][ \t]*)?"
        r"(【(?:执行边界|本任务须激活 SKILL|目标文件|接口契约与需求|验收命令(?:与自检闭环)?)】)[ \t]*\r?$",
        r"\1",
        spec_text,
    )
    heading_re = re.compile(r"(?m)^[ \t]*【([^】\r\n]+)】[^\n]*$")
    matches = list(heading_re.finditer(spec_text))
    sections: dict[str, str] = {}
    if not matches:
        return sections
    for idx, m in enumerate(matches):
        name = m.group(1).strip()
        if name in sections:
            raise ValueError("派单中存在重复的区块标题。")
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(spec_text)
        body = spec_text[start:end].strip()
        sections[name] = body
    return sections


def _has_substantive_body(body: str | None) -> bool:
    if not body or not body.strip():
        return False
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return any(not PLACEHOLDER_LINE_RE.match(ln) for ln in lines)


TEMPLATE_TEXT = re.compile(
    r"(?:^|[：:\s])<[^<>\n]+>\s*[。；;]?$|<(?:填写|仅填写|例如|精确|输入/输出|公共契约|待填|仅当)[^>\n]*>"
    r"|(?:^|[：:\s])(?:待填(?:写)?|请填写|未指定|TODO|TBD|…|\.\.\.)[。.]?$",
    re.IGNORECASE,
)


def _filled(body: str, *, skills: bool = False) -> bool:
    """Check structure only. The coordinator still verifies scope and acceptance semantics."""
    if not _has_substantive_body(body):
        return False
    for line in body.splitlines():
        text = line.strip().lstrip("-* ").strip()
        if not text:
            continue
        if PLACEHOLDER_LINE_RE.fullmatch(text) or TEMPLATE_TEXT.search(text):
            return False
        if text.lower().rstrip("。.") in ("无", "n/a", "none", "不适用") and not skills:
            return False
    return any(not line.strip().endswith((":", "：")) for line in body.splitlines() if line.strip())


def _check_contract(sections: dict[str, str]) -> list[str]:
    missing = []
    boundary = sections.get("执行边界", "")
    if not any(m in boundary for m in EXEMPT_MARKERS) or not _filled(boundary):
        missing.append("【执行边界】（含禁止递归编排声明）")
    # Fully populated legacy five-block specs predate the task-type line.
    modes = re.findall(r"(?m)^[ \t*-]*任务类型[ \t]*[:：][ \t]*([^\r\n]*)", boundary)
    if modes:
        if len(modes) != 1 or modes[0].strip() not in TASK_TYPES:
            missing.append("【执行边界】内唯一有效的任务类型")
        elif modes[0].strip() != "IMPLEMENTATION" and "授权单层原生并行" in boundary:
            missing.append("只读任务与内部并行声明冲突，请保留单兵只读")
    if not _filled(sections.get("本任务须激活 SKILL", ""), skills=True):
        missing.append("【本任务须激活 SKILL】共享技能名或明确写无")
    for key in ("目标文件", "接口契约与需求"):
        if not _filled(sections.get(key, "")):
            missing.append(f"【{key}】实际内容")
    checks = [sections[k] for k in ("验收命令与自检闭环", "验收命令") if k in sections]
    if len(checks) != 1 or not _filled(checks[0]):
        missing.append("唯一【验收命令】或【验收命令与自检闭环】及实际检查项")
    return missing


def evaluate(payload: dict) -> tuple[str, str]:
    raw_cmd = _extract_command_line(payload)
    if not raw_cmd:
        return ("allow", "")
    cmd = _normalize_cmd(raw_cmd)
    if not DISPATCH_CMD_RE.search(cmd) or not CODEX_TARGET_RE.search(cmd):
        return ("allow", "")

    tokens = _tokenize(cmd)
    # A missing value must not consume the next option. Detect ambiguous
    # duplicate forms before extracting the first occurrence of each option.
    groups = (
        {"--agent"},
        {"--task-title"},
        {"--model"},
        {"--effort"},
        {"--spec-file", "--prompt-file", "--spec", "--prompt", "--brief"},
    )
    keys = [_strip_outer_quotes(t).split("=", 1)[0].lower() for t in tokens]
    if any(sum(key in group for key in keys) > 1 for group in groups):
        return ("deny", "请勿重复填写代理、任务标题、模型、推理档位或任务说明。")

    spec_text, spec_err = _extract_spec(tokens)
    if spec_err or spec_text is None:
        return (
            "deny",
            f"Orca 派单给 Codex 被全局 PreToolUse 门禁拦截：{spec_err or 'Spec 为空'}。"
            "请使用 `orca-codex-orchestrator/SKILL.md` 标准模板写入可读 `--spec-file`。",
        )

    try:
        sections = _parse_sections(spec_text.lstrip("\ufeff"))
    except ValueError as exc:
        return ("deny", str(exc))
    missing = _check_contract(sections)

    if WORKER_START_RE.search(cmd):
        model_val = _extract_flag_value(tokens, ("--model",))
        effort_val = _extract_flag_value(tokens, ("--effort",))
        if not model_val or not MODEL.fullmatch(model_val) or not effort_val:
            missing.append(
                "显式 --model 与 --effort 参数（请通过 pick_codex_flags.py L0/L1/L2/L3 获取，严禁留空继承 UI 默认）"
            )
        elif effort_val not in HIGH_COST_EFFORTS | set(EFFORT.values()):
            missing.append("有效的 --effort 档位")
        elif effort_val.strip().lower() in HIGH_COST_EFFORTS:
            approval_body = sections.get("高消耗批准", "")
            has_approval = _has_substantive_body(approval_body) or any(
                m in spec_text for m in APPROVAL_TEXT_MARKERS
            )
            if not has_approval:
                missing.append(
                    f"高消耗档位 '{effort_val}' 缺少用户当轮批准标记（须在 Spec 中含【高消耗批准】或「用户当轮已明确批准」）"
                )

    if missing:
        return (
            "deny",
            "Orca 派单给 Codex 被全局 PreToolUse 门禁拦截：缺少 "
            + "、".join(missing)
            + "。请按 `orca-codex-orchestrator/SKILL.md` 标准模板与 4 档显式参数修复后再派发。",
        )

    return ("allow", "")
