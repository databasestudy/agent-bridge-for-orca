"""Local tool preset selection for a new Orca Chat worker. No model calls or permissions."""

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import unicodedata
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Installed launchers carry their own copy. Source tests use the skill's original.
sys.path.insert(
    0,
    str(
        HERE.parent / "skills/orca-codex-orchestrator/scripts"
        if HERE.name == "runtime" and not (HERE / "binding.json").exists()
        else HERE
    ),
)
from bridge_rules import BOUNDARIES, EFFORT, MODEL, TASK_TYPES, read_config  # noqa: E402

DEFAULT = ("full", "unproven", None)
SERVERS = ("MCP_DOCKER", "node_repl")
PLUGINS = (
    "unified-computer-use@openai-bundled",
    "computer-use@openai-bundled",
    "chrome@openai-bundled",
    "diagram-design@diagram-design",
    "documents@openai-primary-runtime",
    "pdf@openai-primary-runtime",
    "presentations@openai-primary-runtime",
    "spreadsheets@openai-primary-runtime",
    "template-creator@openai-primary-runtime",
    "visualize@openai-bundled",
)
# A missing/changed file, override, unfamiliar skill or role cannot make a task lean.
EXTERNAL = re.compile(
    r"github|gitlab|bing|百度|新闻|最新消息|下载|上传|云服务|第三方服务|视频|音频|邮件|"
    r"(?:工具|能力|范围|需求|任务|是否)[^\n。]{0,12}待确认|不确定|待定|未明确|不清楚|尚未确定|视情况|"
    r"(?:访问|请求|调用|查询|\bcall\b|\bquery\b)(?:\s*|[^\n。；;]{1,32})(?:API|接口)|"
    r"(?:google|谷歌)\s*(?:搜索|查询|检索|search)|search\s+google|"
    r"Invoke-(?:RestMethod|WebRequest)|curl\b|wget\b|git\s+(?:fetch|pull|push|clone)|"
    r"(?:npm|pnpm|yarn|pip3?)\s+(?:install|add|ci)\b|cloud service|look up|latest release|"
    r"\b(?:network|uncertain|undecided|unknown tools|tbd|web browsing|http request)\b|"
    r"playwright|puppeteer|selenium|chrome|firefox|browser|mcp|node[_ -]?repl|computer.use|"
    r"figma|office|word文档|excel|powerpoint|pdf|\.?pptx?|xlsx?|docx?|spreadsheets?|"
    r"presentations?|documents?@|visualize|diagram.design|e2e|web.?search|imagegen|"
    r"浏览器|网页|截图|联网|上网|外部工具|连接应用|在线|电脑操作|操作桌面|桌面控制|"
    r"幻灯片|工作簿|电子表格|演示文稿|文档排版|生成图片|图片生成|生图|生成视频|真机|"
    r"官方文档|外网|https?://|插件|可视化|动画制作|图像|图片|照片|看图|设计稿|视觉|"
    r"图形界面|截图|官网|互联网|联网|网络|外部网站|访问链接|远程资料|表格|API\s*文档|"
    r"外部服务|抓包|谷歌表格|飞书|钉钉|网站|网页|外部数据|浏览网页|查阅资料|"
    r"远程|外部|第三方接口|非纯?本地|公网|云端|搜索引擎|附件|原图|设计图|"
    r"\b(?:slack|notion|online|internet|email|remote|download|gmail|gdrive|outlook)\b|"
    r"google\s*(docs|drive|slides|sheets)|search\s+(the\s+)?web|fetch\s+(a\s+)?url|"
    r"web[_ -]?search|image[ _-]?(?:generation|generator)|visual review|render page|upload file|"
    r"view[_ -]?image|screenshot|\.(?:png|jpeg|jpg|gif|webp|bmp|avif|tiff|heic|svg)\b",
    re.I,
)
# Only standalone prohibitions. Do not discard a whole sentence or modify the
# spec used for the intent digest. An extra request still forces full tools.
NO_NETWORK = re.compile(
    r"(?m)(?:^|(?<=[。,;!]))[ \t]*(?:禁止|严禁|不得|不要)(?:尝试)?(?:写入、)?联网"
    r"(?:或测试权限边界)?[ \t]*(?=$|[。,;!])"
)


def h(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def normalized(text):
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()


def flags(profile, servers=SERVERS):
    """Only compile a complete, exact allowlist. Never forward TOML values as command text."""
    try:
        if not isinstance(servers, (list, tuple)) or tuple(servers) != tuple(
            s for s in SERVERS if s in servers
        ):
            return []
        t = tomllib.loads(profile.read_text(encoding="utf-8-sig"))
        if (
            set(t) != {"features", "mcp_servers", "plugins"}
            or set(t["features"]) != {"apps"}
            or t["features"]["apps"] is not False
        ):
            return []
        result = ["--disable", "apps"]
        for section, names in [("mcp_servers", SERVERS), ("plugins", PLUGINS)]:
            if set(t[section]) != set(names):
                return []
            for name in names:
                entry = t[section][name]
                if set(entry) != {"enabled"} or entry["enabled"] is not False:
                    return []
                if section == "mcp_servers" and name not in servers:
                    continue
                result += ["-c", section + "." + name + ".enabled=false"]
        # For explicitly local text checks only. Do not change the CLI's ordinary local-worker profile.
        return result + [
            "--disable",
            "image_generation",
            "--disable",
            "view_image",
            "--disable",
            "browser_use",
            "--disable",
            "in_app_browser",
            "-c",
            'web_search="disabled"',
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def classify(spec, local_skills=()):
    headings = list(re.finditer(r"(?m)^[ \t]*【([^】\r\n]+)】[^\n]*$", spec))
    if [m[1] for m in headings] not in (
        ["执行边界", "本任务须激活 SKILL", "接口契约与需求", "目标文件", "验收命令与自检闭环"],
        ["执行边界", "本任务须激活 SKILL", "接口契约与需求", "目标文件", "验收命令"],
    ):
        return "full"
    parts = [
        spec[m.end() : headings[i + 1].start() if i + 1 < len(headings) else None].strip()
        for i, m in enumerate(headings)
    ]
    if not all(parts) or not any(marker in parts[0] for marker in BOUNDARIES):
        return "full"
    task = re.match(r"任务类型[：:][ \t]*(\w+)[ \t]*\n", parts[0])
    if not task or task[1] not in TASK_TYPES:
        return "full"
    if task[1] != "IMPLEMENTATION" and "授权单层原生并行" in parts[0]:
        return "full"
    hint = r"(?m)^[ \t]*工具需求[：:][ \t]*([^\n]+?)\s*$"
    fields = re.findall(hint, parts[0])
    if any(len(re.findall(label + r"[ \t]*[：:]", spec)) != 1 for label in ("工具需求", "任务类型")):
        return "full"
    if fields != ["local"] or not re.fullmatch(r"工具需求[：:][ \t]*local[ \t]*", parts[0].splitlines()[1]):
        return "full"
    if parts[1] != "无" and not set(re.split(r"[,、，\s]+", parts[1])) <= set(local_skills):
        return "full"
    boundary = parts[0].splitlines()
    if len(boundary) < 3 or spec.count("能力范围") != 1:
        return "full"
    scope = re.fullmatch(r"能力范围[：:][ \t]*(.+)", boundary[2])
    if not scope:
        return "full"
    names = re.split(r"\s*[,、，]\s*", scope[1].strip())
    if len(names) != len(set(names)) or not set(names) <= {"本地文本", "源码", "测试"}:
        return "full"
    if EXTERNAL.search(NO_NETWORK.sub("", unicodedata.normalize("NFKC", spec))):
        return "full"
    return "local"


def valid_host(env, cfg):
    return (
        env.get("ORCA_STRUCTURED_SESSION") == "1"
        and env.get("ORCA_AGENT_SESSION_ID")
        and env.get("ORCA_CLI_COMMAND")
        and env.get("ORCA_APP_VERSION") == cfg["version"]
    )


def check_mode(cfg):
    mode = cfg.get("mode")
    if mode == "pilot" and (
        not cfg.get("pilot_dir") or Path(cfg["cwd"]).resolve() != Path(cfg["pilot_dir"]).resolve()
    ):
        return "off"
    return mode if mode in ("pilot", "observe", "enabled") else "off"


def lookup_factory(cli, timeout):
    # The CLI is the one installed by Orca. No shell, no messages, no brief/receipt mutation.
    deadline = time.monotonic() + timeout

    def query(method, *args):
        if method not in ("run-current", "worker-list", "task-list"):
            raise ValueError()
        remaining = deadline - time.monotonic()
        if remaining < 0.04:
            raise TimeoutError()
        p = subprocess.run(
            [cli, "orchestration", method, "--environment", "local", *args, "--json", "--full"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=remaining,
            check=True,
        )
        if len(p.stdout) > 8 * 1024 * 1024:
            raise ValueError()
        return json.loads(p.stdout)["result"]

    return query


def extract_cmd(cmd, env):
    # Accept exactly one invocation in the documented local format. No variable expansion or shell execution.
    cmd = re.sub(r"\x60[ \t]*\r?\n", " ", cmd).strip()
    if any(x in cmd for x in ("\n", "\r", "\x00", "|", ";", "\x60", ">", "<")):
        return
    if cmd.startswith("&"):
        cmd = cmd[1:].lstrip()
    tokens = re.findall(r"""(?:[^\s"']+|"[^"]*"|'[^']*')+""", cmd)
    if " ".join(tokens).split() != cmd.split() or len(tokens) < 4:
        return

    def literal(t):
        if t[0] in "\"'" and t[-1] == t[0]:
            t = t[1:-1]
        if any(ch in t for ch in ('"', "'", "&")):
            raise ValueError()
        return t

    exe = literal(tokens[0]).lower()
    if exe not in ("$env:orca_cli_command", str(env["ORCA_CLI_COMMAND"]).lower(), "orca", "orca.exe"):
        return
    if tokens[1:3] != ["orchestration", "worker-start"]:
        return
    options = {}
    i = 3
    while i < len(tokens):
        k = tokens[i]
        i += 1
        if k in options:
            return
        if k in ("--json", "--full", "--keep-open"):
            options[k] = True
            continue
        if k not in (
            "--environment",
            "--spec-file",
            "--worktree",
            "--agent",
            "--model",
            "--effort",
            "--task-title",
            "--run",
            "--timeout-ms",
        ) or i == len(tokens):
            return
        val = literal(tokens[i])
        i += 1
        if not val or "$" in val or val.startswith("--"):
            return
        options[k] = val
    if any(
        options.get(k) != v
        for k, v in [("--environment", "local"), ("--agent", "codex"), ("--worktree", "current")]
    ):
        return
    if not MODEL.fullmatch(options.get("--model", "")) or options.get("--effort") not in EFFORT.values():
        return
    p = Path(options.get("--spec-file", ""))
    if (
        not p.is_absolute()
        or str(p).startswith("\\\\")
        or p.suffix.lower() not in (".md", ".txt")
        or not p.is_file()
        or p.stat().st_size > 131072
    ):
        return
    return p, options.get("--run"), options.get("--task-title")


TITLE = re.compile(r"bridge-[0-9a-f]{32}")
RETRY_FIELDS = (
    "retryOf",
    "retry_of",
    "retryOfDispatchId",
    "retry_of_dispatch_id",
    "retryRequestId",
    "retry_request_id",
)


def intent_key(run, spec, title, cwd):
    directory = Path(cwd)
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("workspace")
    return h("\0".join((run, spec, title, os.path.normcase(str(directory.resolve(strict=True))))))


def reserve(root, token):
    # Keep a separate exclusive reservation so consuming an intent never reopens its title.
    try:
        with (root / ("reserved-" + token + ".json")).open("x", encoding="ascii") as stream:
            json.dump({"expires": time.time() + 900}, stream)
        return True
    except FileExistsError:
        atomic(root / ("collision-" + token + ".json"), {"expires": time.time() + 900})
        return False


def read_json(f):
    return json.loads(f.read_bytes())


def atomic(p, obj):
    temp = p.with_name(uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(obj, ensure_ascii=True, separators=(",", ":")), "ascii")
        os.replace(temp, p)
    finally:
        temp.unlink(missing_ok=True)


def cleanup(root):
    now = time.time()
    for f in list(root.glob("*.json"))[:192]:
        try:
            if (
                f.stem.startswith(("intent-", "used-", "bound-", "reserved-", "collision-"))
                and f.stat().st_mtime < now - 900
                and read_json(f)["expires"] < now
            ):
                f.unlink(missing_ok=True)
        except Exception:
            continue


def has_next_page(result):
    return any(result.get(key) for key in ("nextCursor", "next_cursor", "hasMore", "has_more"))


def worker_rows(query):
    """Exhaust the local scope under lookup_factory's single shared deadline."""
    workers = []
    seen, cursors = set(), set()
    args = ()
    # Bound work even if a faulty host keeps inventing cursors.
    for i in range(16):
        result = query("worker-list", "--limit", "100", *args)
        rows = result["workers"]
        if not isinstance(rows, list) or has_next_page(result):
            return None
        if "page" not in result:
            # Legacy unpaged payload: a full first page is not proof of EOF.
            return rows if not i and len(rows) < 100 else None
        page = result["page"]
        if not isinstance(page, dict) or "next_cursor" in page or "has_more" in page:
            return None
        if not i:
            scope, total = result.get("scope"), page.get("total")
        if (
            result.get("scope") != scope
            or type(page.get("total")) is not int
            or page["total"] != total
            or not 0 <= total <= 1600
            or page.get("limit") != 100
            or len(rows) != min(100, total - len(workers))
        ):
            return None
        for row in rows:
            dispatch = row.get("dispatchId")
            if not isinstance(dispatch, str) or not dispatch or dispatch in seen:
                return None
            seen.add(dispatch)
        workers.extend(rows)
        more = len(workers) < total
        cursor = page.get("nextCursor")
        if page.get("hasMore") is not more:
            return None
        if not more:
            return workers if cursor is None else None
        if (
            not isinstance(cursor, str)
            or not 0 < len(cursor) <= 4096
            or cursor.startswith("-")
            or not cursor.isprintable()
            or cursor in cursors
        ):
            return None
        cursors.add(cursor)
        args = ("--cursor", cursor)
    return None


def task_title(task):
    title = task.get("task_title", task.get("title"))
    return title if isinstance(title, str) and task.get("title", title) == title else None


def complete_task_list(result, run):
    # task-list has no cursor option. Never infer title uniqueness from a prefix.
    tasks = result["tasks"]
    page = result.get("page", {})
    return (
        isinstance(tasks, list)
        and isinstance(page, dict)
        and result.get("legacyReadOnly", False) is False
        and all(
            type(record[key]) is int and record[key] == len(tasks)
            for record in (result, page)
            for key in ("count", "total")
            if key in record
        )
        and result.get("runId", run) == run
        and not has_next_page(result)
        and not has_next_page(page)
    )


def full_spec(task, result):
    if task.get("specTruncated", False) is not False:
        return False
    if "spec_truncated" in task:
        return task["spec_truncated"] is False
    # Orca 1.4.322 --full omits the legacy flag. Only accept its counted,
    # run-scoped envelope. The intent key still binds every byte of the
    # normalized specification, title, Run and resolved working directory.
    return "task_title" in task and "title" not in task and "runId" in result and "count" in result


def pre(payload, cfg, env, query):
    call = payload.get("toolCall") or {}
    cmd = next(
        (
            call.get("args", {}).get(k)
            for k in ("CommandLine", "commandLine", "command", "cmd")
            if call.get("args", {}).get(k)
        ),
        "",
    )
    if call.get("name") != "run_command" or "worker-start" not in cmd:
        return "ignored"
    if payload.get("hookEventName") != "PreToolUse" or not payload.get("conversationId"):
        return "not-native"
    if not valid_host(env, cfg) or env.get("ORCA_TERMINAL_HANDLE"):
        return "not-coordinator"
    if check_mode(cfg) == "off":
        return "inactive"
    parsed = extract_cmd(cmd, env)
    if not parsed:
        return "unsupported-command"
    p, requested, title = parsed
    spec = normalized(p.read_text(encoding="utf-8-sig"))
    kind = classify(spec, cfg.get("local_skills", ()))
    bound = query("run-current").get("run") or {}
    run = bound.get("id")
    if not run or (requested and requested != run):
        return "no-run"
    root = cfg["root"]
    cleanup(root)
    # No task content, user paths, CLI/environment values or host handles are persisted.
    if kind == "local":
        if not title or not TITLE.fullmatch(title) or not payload.get("cwd"):
            return "unproven-title"
        if Path(payload["cwd"]) != Path(cfg["cwd"]):
            return "other-workspace"
        token = h(run + "\0" + title)
        if not reserve(root, token):
            return "duplicate-title"
        previous = query("task-list", "--run", run)
        if not complete_task_list(previous, run) or any(
            not task_title(t) or task_title(t) == title for t in previous["tasks"]
        ):
            return "prior-title"
    key = intent_key(run, spec, title if kind == "local" else "", cfg["cwd"])
    if kind == "local" and cfg.get("check"):
        if not cfg["check"](True):
            kind = "full"
    record = {"preset": kind, "expires": time.time() + 100, "created": time.time(), "stamp": cfg.get("stamp")}
    atomic(root / ("intent-" + key + ".json"), record)
    return "registered-" + kind


def local_provider(row):
    pr = row.get("projection") or {}
    provider = pr.get("provider")
    if isinstance(provider, dict):
        provider = provider.get("id")
    host = pr.get("host") or {}
    return (
        provider == "codex"
        and host.get("kind") == "local"
        and host.get("id") == "local"
        and pr.get("role") == "worker"
        and all(pr.get(k, row[k]) == row[k] for k in ("runId", "taskId", "dispatchId"))
    )


def decide(cfg, env, query):
    try:
        mode = check_mode(cfg)
        handle = env.get("ORCA_TERMINAL_HANDLE", "")
        if not valid_host(env, cfg) or not re.fullmatch(r"structworker_[0-9a-fA-F-]{36}", handle):
            return DEFAULT
        if mode == "off":
            return ("full", "inactive", None)
        workers = worker_rows(query)
        if workers is None:
            return ("full", "partial-workers", None)
        rows = [
            r
            for r in workers
            if r.get("agentTerminalHandle") == handle
            and not r.get("coordinatedFrom")
            and r.get("dispatchStatus") in ("active", "dispatched", "pending", "starting", "in_progress")
            and r.get("workerState") in ("starting", "ready", "running", "active")
            and local_provider(r)
        ]
        if len(rows) != 1:
            relevant = [r for r in workers if r.get("agentTerminalHandle") == handle]
            state = (
                "-".join(str(relevant[0].get(k, "")) for k in ["workerState", "dispatchStatus"])
                if len(relevant) == 1
                else "count" + str(len(relevant))
            )
            return ("full", "host-" + (state if re.fullmatch("[a-z_0-9-]{1,44}", state) else "unknown"), None)
        r = rows[0]
        run = r["runId"]
        task = r["taskId"]
        disp = r["dispatchId"]
        if not all(
            isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,150}", x) for x in (run, task, disp)
        ):
            return DEFAULT
        proof = h(disp)[:16]
        if any(
            other is not r
            and (
                other.get("taskId") == task
                or other.get("dispatchId") == disp
                or other.get("agentTerminalHandle") == handle
            )
            for other in workers
        ):
            return ("full", "ambiguous-dispatch", proof)
        root = cfg["root"]
        binding = root / ("bound-" + h(disp + "\0" + env["ORCA_AGENT_SESSION_ID"]) + ".json")
        tasks = query("task-list", "--run", run)
        found = [
            t
            for t in tasks["tasks"]
            if t.get("id") == task and t.get("run_id") == run and full_spec(t, tasks)
        ]
        if len(found) != 1 or not complete_task_list(tasks, run):
            return ("full", "no-task", proof)
        spec = normalized(found[0]["spec"])
        eligible = classify(spec, cfg.get("local_skills", ())) == "local"
        title = ""
        token = None
        if eligible:
            workspace = r["projection"].get("workspace", {})
            for record in (r, found[0], r["projection"], workspace):
                if any(record.get(field) for field in RETRY_FIELDS):
                    return ("full", "retry", proof)
                for field in ("worktreePath", "worktree_path", "path"):
                    if field == "path" and record is not workspace:
                        continue
                    if field not in record:
                        continue
                    directory = Path(record[field])
                    if not directory.is_absolute() or directory.resolve(strict=True) != Path(
                        cfg["cwd"]
                    ).resolve(strict=True):
                        return ("full", "other-workspace", proof)
            title = task_title(found[0])
            if (
                not title
                or not TITLE.fullmatch(title)
                or any(
                    t is not found[0] and (not task_title(t) or task_title(t) == title or t.get("id") == task)
                    for t in tasks["tasks"]
                )
            ):
                return ("full", "ambiguous-title", proof)
            token = h(run + "\0" + title)
            if (root / ("collision-" + token + ".json")).exists():
                return ("full", "duplicate-title", proof)
        key = intent_key(run, spec, title, cfg["cwd"])
        scope = h("\0".join((key, task, handle)))
        if binding.is_file():
            b = read_json(binding)
            if (
                b.get("scope") == scope
                and b["expires"] > time.time()
                and b["preset"] == "local"
                and mode in ("pilot", "enabled")
                and eligible
            ):
                if cfg.get("check") and (not cfg["check"](False) or cfg.get("stamp") != b.get("stamp")):
                    return ("full", "compatibility", proof)
                return ("local", "same-session", proof)
            return ("full", "unchanged", proof)
        source = root / ("intent-" + key + ".json")
        if not source.is_file():
            return ("full", "no-local-intent" if eligible else "no-intent", proof)
        hint = read_json(source)
        if not 0 < hint["expires"] - time.time() <= 101:
            return ("full", "expired", proof)
        if r.get("workerState") != "starting":
            return ("full", "already-open", proof)
        if token and read_json(root / ("reserved-" + token + ".json"))["expires"] <= time.time():
            return ("full", "expired", proof)
        # Concurrent Windows renames to the same destination can all report success.
        # A local title is single-use across dispatches. Full tasks may share a body.
        claim = key if token else h(disp + "\0" + key)
        used = root / ("used-" + claim + ".json")
        try:
            with used.open("x", encoding="ascii") as stream:
                json.dump({"expires": hint["expires"]}, stream)
        except FileExistsError:
            return ("full", "already-claimed", proof)
        actual = read_json(source)
        if hint != actual or actual["expires"] <= time.time():
            return ("full", "changed", proof)
        kind = "local" if actual.get("preset") == "local" and eligible else "full"
        if kind == "local" and cfg.get("check"):
            if not cfg["check"](False) or cfg.get("stamp") != actual.get("stamp"):
                return ("full", "compatibility", proof)
        effective = "local" if mode in ("pilot", "enabled") and kind == "local" else "full"
        atomic(
            binding,
            {"preset": effective, "scope": scope, "expires": time.time() + 28800, "stamp": cfg.get("stamp")},
        )
        return (effective, ("would-" if mode == "observe" else "matched-") + kind, proof)
    except (TimeoutError, subprocess.TimeoutExpired):
        return ("full", "timeout", None)
    except Exception as e:
        return ("full", "query-" + type(e).__name__, None)


def _append_windows(path, data):
    """Let Windows append at EOF in one write, without a competing seek."""
    import ctypes as ct
    from ctypes import wintypes as wt

    api = ct.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
    api.CreateFileW.restype = wt.HANDLE
    api.WriteFile.argtypes = (wt.HANDLE, wt.LPCVOID, wt.DWORD, wt.LPDWORD, wt.LPVOID)
    api.CloseHandle.argtypes = (wt.HANDLE,)
    # FILE_APPEND_DATA only (no FILE_WRITE_DATA) forces local writes to the end of the file.
    append_data, share_read_write, open_always = 0x0004, 0x0003, 4
    handle = api.CreateFileW(str(path), append_data, share_read_write, None, open_always, 0, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        written = wt.DWORD()
        if not api.WriteFile(handle, data, len(data), ct.byref(written), None):
            raise ct.WinError(ct.get_last_error())
        if written.value != len(data):
            raise OSError("Incomplete route log write")
    finally:
        api.CloseHandle(handle)


def record(kind, reason, proof, elapsed, mode):
    if reason == "ignored":
        return
    line = {
        "utc": round(time.time(), 3),
        "event": kind,
        "reason": reason,
        "id": proof,
        "ms": int(elapsed * 1000),
        "mode": mode,
    }
    path = HERE / "logs" / ("route-" + time.strftime("%Y%m%d", time.gmtime()) + ".jsonl")
    text = json.dumps(line, separators=(",", ":"))
    if os.name == "nt":
        _append_windows(path, (text + "\r\n").encode("ascii"))
    else:
        with path.open("a", encoding="ascii") as stream:
            stream.write(text + "\n")
    if kind == "hook":
        for f in path.parent.glob("route-????????.jsonl"):
            try:
                if time.time() - f.stat().st_mtime > 14 * 86400:
                    f.unlink()
            except OSError:
                pass


def compatibility():
    source = importlib.util.spec_from_file_location("local_compat", HERE / "compat.py")
    obj = importlib.util.module_from_spec(source)
    source.loader.exec_module(obj)
    return obj


def run():
    start = time.monotonic()
    hook = sys.argv[1:] == ["hook"]
    resolving = sys.argv[1:] == ["resolve"]
    result = "{}" if hook else ("" if resolving else "full")
    reason = "ignored"
    proof = None
    mode = "off"
    helper = None
    cfg = {}
    try:
        if resolving:
            import base64

            result = base64.b64encode(
                str(compatibility().installed_native(read_json(HERE / "binding.json"))).encode("utf8")
            ).decode("ascii")
            return
        if not hook and (len(sys.argv) != 3 or sys.argv[1] != "decide"):
            return
        payload = json.loads(sys.stdin.buffer.read(1048576)) if hook else {}
        if hook and "worker-start" not in str(payload.get("toolCall", {})):
            return
        policy = read_json(HERE / "policy.json")
        ver = os.environ.get("ORCA_APP_VERSION", "")
        cfg = {
            "root": HERE / "runtime",
            "mode": policy["mode"],
            "version": ver,
            "pilot_dir": policy.get("pilot_dir"),
            "cwd": payload.get("cwd") or os.getcwd(),
        }
        mode = check_mode(cfg)
        if mode == "off":
            return
        if os.environ.get("ORCA_STRUCTURED_SESSION") != "1" or not os.environ.get("ORCA_AGENT_SESSION_ID"):
            return
        helper = compatibility()
        cfg["local_skills"] = read_config().get("routing", {}).get("local_skills", [])
        inputs = read_json(HERE / "binding.json")
        helper.version_of(ver)
        cli = helper.host_cli(inputs, os.environ)

        def qualify(cold):
            servers = inputs.get("servers")
            opts = flags(HERE / "local-worker.config.toml", servers)
            if not opts:
                raise helper.Problem("profile-changed")
            helper.check_profile(servers, SERVERS)
            native = helper.installed_native(inputs)
            if not cold and native != Path(sys.argv[2]):
                raise helper.Problem("native-changed")
            sig = helper.signature(cli, native, ver, opts)
            cfg["stamp"] = sig
            if cold:
                verdict, origin = helper.certify(sig, cli, native, ver, opts, servers, PLUGINS, start + 3.12)
                record(
                    "compat",
                    origin + "-" + ("ok" if verdict["ok"] else verdict["reason"]),
                    sig[:16],
                    time.monotonic() - start,
                    mode,
                )
            else:
                verdict = helper.state(sig, ver)
            if not verdict or not verdict.get("ok"):
                helper.notice((verdict or {}).get("reason", "unverified-change"), sig)
                return False
            return True

        def check(cold):
            try:
                return qualify(cold)
            except helper.Problem as exc:
                helper.notice(str(exc), cfg.get("stamp", ""))
                return False

        cfg["check"] = check
        query = lookup_factory(str(cli), 1.0 if hook else 0.72)
        if hook:
            reason = pre(payload, cfg, os.environ, query)
        else:
            result, reason, proof = decide(cfg, os.environ, query)
            if result == "local" and (HERE / "DEGRADED.txt").exists():
                helper.notice(None)
            elif reason.startswith(("query-", "host-")) or reason in (
                "timeout",
                "no-task",
                "compatibility",
                "no-local-intent",
            ):
                if reason not in ("compatibility", "no-local-intent") or not (HERE / "DEGRADED.txt").exists():
                    helper.notice("dispatch-" + reason.lower(), cfg.get("stamp", ""))
    except Exception as exc:
        reason = "error-" + type(exc).__name__
        if helper is not None and not resolving:
            if isinstance(exc, helper.Problem):
                reason = str(exc)
            helper.notice(reason.lower(), cfg.get("stamp", ""))
    finally:
        try:
            if not resolving:
                record("hook" if hook else "launch", reason, proof, time.monotonic() - start, mode)
        except OSError:
            result = "{}" if hook else "full"
        print(result)


if __name__ == "__main__":
    run()
