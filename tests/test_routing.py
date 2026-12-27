import concurrent.futures as cf
import contextlib
import importlib.util
import json
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
s = importlib.util.spec_from_file_location("gate", ROOT / "runtime/profile_gate.py")
g = importlib.util.module_from_spec(s)
s.loader.exec_module(g)
SPEC = """【执行边界】
任务类型：READONLY
工具需求：local
能力范围：本地文本、源码、测试
单兵只读。禁止激活 captain-crew，禁止委派。
【本任务须激活 SKILL】
无
【接口契约与需求】
只读本地合成用例，不写盘，核对边界 29817。
【目标文件】
demo.py
【验收命令与自检闭环】
读 demo.py 核对零值，回报返回值及行号。"""


class GateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="orca route ")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.ticket = self.path / "state"
        self.ticket.mkdir()
        self.cfg = {
            "root": self.ticket,
            "mode": "enabled",
            "version": "1.4.322",
            "pilot_dir": str(self.path),
            "cwd": str(self.path),
        }
        self.coord = {
            "ORCA_STRUCTURED_SESSION": "1",
            "ORCA_AGENT_SESSION_ID": str(uuid.uuid4()),
            "ORCA_APP_VERSION": "1.4.322",
            "ORCA_CLI_COMMAND": "orca.exe",
        }
        self.worker = dict(
            self.coord,
            ORCA_AGENT_SESSION_ID=str(uuid.uuid4()),
            ORCA_TERMINAL_HANDLE="structworker_" + str(uuid.uuid4()),
        )
        self.run = "run_" + uuid.uuid4().hex
        self.row = {
            "agentTerminalHandle": self.worker["ORCA_TERMINAL_HANDLE"],
            "dispatchId": "dispatch_" + uuid.uuid4().hex,
            "runId": self.run,
            "taskId": "task_" + uuid.uuid4().hex,
            "workerState": "starting",
            "dispatchStatus": "active",
            "coordinatedFrom": None,
            "projection": {
                "provider": "codex",
                "stage": "dispatch_input",
                "role": "worker",
                "host": {"kind": "local", "id": "local"},
            },
        }
        self.title = "bridge-" + uuid.uuid4().hex
        self.task = {
            "id": self.row["taskId"],
            "spec": SPEC,
            "title": self.title,
            "run_id": self.run,
            "spec_truncated": False,
        }
        self.prior = []
        self.extra = []
        self.cursor = None
        self.rows = [self.row]
        self.file = self.path / "a b.md"
        self.file.write_text(SPEC, encoding="utf-8-sig")
        self.cmd = (
            '& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "'
            + str(self.file)
            + '" --worktree current --agent codex --model sample-model --effort medium --json'
            + " --task-title "
            + self.title
        )

    def lookup(self, *args):
        if args[0] == "run-current":
            return {"run": {"id": self.run}}
        if args[0] == "worker-list":
            return {"workers": self.rows, "nextCursor": self.cursor}
        if args[0] == "task-list":
            self.assertIn(self.run, args)
            return {"tasks": [self.task, *self.extra]}
        raise AssertionError(str(args))

    def send(self, spec=SPEC, cmd=None, coord=None, prior_page=None):
        self.file.write_text(spec, encoding="utf-8-sig")
        self.task["spec"] = spec
        return g.pre(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "fake_ag",
                "cwd": str(self.path),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd or self.cmd}},
            },
            self.cfg,
            coord or self.coord,
            lambda *args: (
                (prior_page or {"tasks": self.prior}) if args[0] == "task-list" else self.lookup(*args)
            ),
        )

    def result(self):
        return g.decide(self.cfg, self.worker, self.lookup)[0]

    def test_01_valid(self):
        self.assertEqual(self.send(), "registered-local")
        self.assertEqual(self.result(), "local")

    def test_02_observer(self):
        self.cfg["mode"] = "observe"
        self.send()
        self.assertEqual(g.decide(self.cfg, self.worker, self.lookup)[:2], ("full", "would-local"))

    def test_03_local_profile_only(self):
        args = g.flags(ROOT / "runtime/local-worker.config.toml")
        self.assertEqual(len(args), 36)
        self.assertEqual(args[:2], ["--disable", "apps"])
        self.assertEqual(sum(x.startswith("mcp_servers.") for x in args), 2)
        self.assertEqual(sum(x.startswith("plugins.") for x in args), 10)
        self.assertTrue(all(x.endswith(".enabled=false") for x in args[3:26:2]))

    def test_04_no_auth_overrides(self):
        original = (ROOT / "runtime/local-worker.config.toml").read_text("utf8")
        for x in [
            'approval_policy="never"\n' + original,
            original + "\n[evil]\na=true",
            original.replace("enabled = false", "enabled = true"),
            original.replace("MCP_DOCKER", "foreign"),
            original.replace("apps = false", "apps = 0"),
        ]:
            self.file.write_text(x, "utf8")
            self.assertFalse(g.flags(self.file))

    def test_05_unrelated_env(self):
        self.send()
        for k in self.worker:
            env = dict(self.worker)
            env.pop(k)
            self.assertEqual(g.decide(self.cfg, env, self.lookup)[0], "full", k)

    def test_06_need_host(self):
        self.send()
        self.rows = []
        self.assertEqual(self.result(), "full")

    def test_07_duplicate_dispatch(self):
        self.send()
        self.rows.append(dict(self.row, dispatchId="other"))
        self.assertEqual(self.result(), "full")

    def test_08_cannot_reuse(self):
        self.send()
        self.assertEqual(self.result(), "local")
        self.row["dispatchId"] = "new-dispatch"
        self.assertEqual(self.result(), "full")

    def test_09_unrelated_run(self):
        self.send()
        self.run = self.row["runId"] = "another-run"
        self.assertEqual(self.result(), "full")

    def test_10_spec_race(self):
        self.send()
        self.task["spec"] += "changed"
        self.assertEqual(self.result(), "full")

    def test_11_immutable(self):
        self.send()
        self.assertEqual(self.result(), "local")
        self.assertEqual(self.result(), "local")

    def test_12_feature_fallback(self):
        for word in [
            "Playwright",
            "MCP_DOCKER",
            "PDF",
            "用户需要浏览器操作",
            "Excel",
            "截图",
            "node_repl",
            "连接应用",
            "调用外部工具",
            "E2E",
            "幻灯片",
            "pptx",
            "Figma",
            "网页抓取",
            "Chrome",
            "电脑操作",
            "生成图片",
            "查官方在线文档",
        ]:
            self.send(SPEC.replace("只读本地合成用例", word))
            self.assertEqual(self.result(), "full", word)

    def test_13_overrides(self):
        for marker in [
            "工具需求：full",
            "",
            "工具需求：local\n工具需求：full",
            "工具需求：local --foo",
            "工具需求：auto",
            "工具需求：LOCAL\n工具需求：local",
        ]:
            self.send(SPEC.replace("工具需求：local", marker))
            self.assertEqual(self.result(), "full", marker)

    def test_14_command_validation(self):
        for cmd in [
            self.cmd + " --on other",
            self.cmd.replace(" --environment local", ""),
            self.cmd.replace(" --effort medium", ""),
            self.cmd.replace("worker-start", "dispatch"),
            self.cmd.replace(" --agent codex", " --agent other"),
            self.cmd.replace("--worktree current", "--terminal x"),
            self.cmd + " --model extra",
            self.cmd + "; echo hi",
            "echo " + self.cmd,
            self.cmd.replace(" --model sample-model", ""),
            self.cmd.replace("medium", "ultra"),
        ]:
            self.send(cmd=cmd)
            self.assertEqual(self.result(), "full", cmd)

    def test_15_pilot(self):
        self.cfg["mode"] = "pilot"
        self.send()
        self.cfg["cwd"] = str(ROOT)
        self.assertEqual(self.result(), "full")
        self.cfg["cwd"] = str(self.path)
        self.assertEqual(self.result(), "local")

    def test_16_cli_timeout(self):
        self.send()

        def bad(*a):
            raise TimeoutError()

        self.assertEqual(g.decide(self.cfg, self.worker, bad)[0], "full")

    def test_17_expired(self):
        self.send()
        for p in self.ticket.rglob("*.json"):
            d = json.loads(p.read_bytes())
            d["expires"] = time.time() - 1
            p.write_text(json.dumps(d), "utf8")
        self.assertEqual(self.result(), "full")

    def test_18_redaction(self):
        self.send()
        self.result()
        logs = "".join(x.read_text("utf8") for x in self.ticket.rglob("*") if x.is_file())
        for key in [
            "29817",
            "demo.py",
            "fake_ag",
            self.run,
            self.row["dispatchId"],
            self.worker["ORCA_TERMINAL_HANDLE"],
            str(self.path),
        ]:
            self.assertNotIn(key, logs)

    def test_19_secondary_hook(self):
        self.send(coord=self.worker)
        self.assertEqual(self.result(), "full")

    def test_20_wrong_origin(self):
        self.send()
        for change in [
            {"dispatchStatus": "completed"},
            {"workerState": "failed"},
            {"coordinatedFrom": "remote"},
            {"agentTerminalHandle": "other"},
            {"taskId": "missing"},
        ]:
            self.rows = [dict(self.row, **change)]
            self.assertEqual(self.result(), "full")

    def test_21_bad_version(self):
        self.send()
        self.worker["ORCA_APP_VERSION"] = "other"
        self.assertEqual(self.result(), "full")

    def test_22_parallel(self):
        self.send()
        many = [
            dict(
                self.row,
                agentTerminalHandle="structworker_" + str(uuid.uuid4()),
                dispatchId=str(uuid.uuid4()),
            )
            for _ in range(8)
        ]
        self.rows = many
        with cf.ThreadPoolExecutor(8) as pool:
            results = list(
                pool.map(
                    lambda r: g.decide(
                        self.cfg,
                        dict(
                            self.worker,
                            ORCA_TERMINAL_HANDLE=r["agentTerminalHandle"],
                            ORCA_AGENT_SESSION_ID=str(uuid.uuid4()),
                        ),
                        self.lookup,
                    )[0],
                    many,
                )
            )
        # Eight competing dispatches for one Task are ambiguous.
        self.assertEqual(results.count("local"), 0)

    def test_concurrent_single_dispatch(self):
        self.send()

        start = threading.Barrier(8)

        def claim(i):
            start.wait(timeout=5)
            return g.decide(self.cfg, dict(self.worker, ORCA_AGENT_SESSION_ID=str(i)), self.lookup)[0]

        with cf.ThreadPoolExecutor(8) as pool:
            self.assertEqual(list(pool.map(claim, range(8))).count("local"), 1)
        self.assertEqual(len(list(self.ticket.glob("bound-*.json"))), 1)

    def test_claim_survives_replayed_intent_with_new_dispatch(self):
        self.send()
        original_dispatch = self.row["dispatchId"]
        (intent,) = self.ticket.glob("intent-*.json")
        original = intent.read_bytes()
        self.assertEqual(self.result(), "local")
        # A stale copy must not let another dispatch claim the same intent.
        intent.write_bytes(original)
        other = dict(self.worker, ORCA_AGENT_SESSION_ID=str(uuid.uuid4()))
        self.row["dispatchId"] = "another-dispatch"
        self.assertEqual(g.decide(self.cfg, other, self.lookup)[0], "full")
        self.row["dispatchId"] = original_dispatch
        self.assertEqual(g.decide(self.cfg, self.worker, self.lookup)[:2], ("local", "same-session"))

    def test_missing_title_falls_back(self):
        self.send(cmd=self.cmd.split(" --task-title")[0])
        self.assertEqual(self.result(), "full")

    def test_same_body_another_task(self):
        self.send()
        self.row["taskId"] = "other-task"
        self.task.update(id="other-task", title="bridge-" + uuid.uuid4().hex)
        self.assertEqual(self.result(), "full")

    def test_duplicate_title(self):
        self.send()
        self.extra.append(dict(self.task, id="different"))
        self.assertEqual(self.result(), "full")

    def test_already_used_title(self):
        self.prior.append(dict(self.task, id="earlier"))
        self.send()
        self.assertEqual(self.result(), "full")

    def test_duplicate_registration(self):
        self.send()
        self.send()
        self.assertEqual(self.result(), "full")

    def test_other_worktree(self):
        self.send()
        self.cfg["cwd"] = str(ROOT)
        self.assertEqual(self.result(), "full")

    def test_partial_worker_list(self):
        self.send()
        self.cursor = "next"
        self.assertEqual(self.result(), "full")

    def worker_pages(self, total, target=0):
        workers = [
            {"dispatchId": f"historical-{i}", "taskId": f"old-{i}", "workerState": "succeeded"}
            for i in range(total)
        ]
        workers[target] = self.row
        return [
            {
                "workers": workers[i : i + 100],
                "scope": {"source": "all"},
                "page": {
                    "limit": 100,
                    "total": total,
                    "hasMore": i + 100 < total,
                    "nextCursor": f"opaque+/={i + 100}" if i + 100 < total else None,
                },
            }
            for i in range(0, total, 100)
        ]

    def paged_result(self, pages, task_result=None):
        calls = []

        def query(*args):
            if args[0] != "worker-list":
                return task_result if task_result is not None else self.lookup(*args)
            calls.append(args)
            page = pages[len(calls) - 1]
            if isinstance(page, Exception):
                raise page
            return page

        outcome = g.decide(self.cfg, self.worker, query)
        self.assertEqual(calls[0], ("worker-list", "--limit", "100"))
        if len(calls) > 1:
            self.assertEqual(calls[1], (*calls[0], "--cursor", "opaque+/=100"))
        return outcome[:2]

    def test_complete_orca_pages(self):
        self.cfg["mode"] = "observe"
        for count, index in ((100, 0), (189, 0), (189, 188), (200, 100), (301, 300)):
            with self.subTest(count=count, index=index):
                self.set_title()
                self.row["dispatchId"] = uuid.uuid4().hex
                self.assertEqual(self.send(), "registered-local")
                self.assertEqual(self.paged_result(self.worker_pages(count, index)), ("full", "would-local"))

    def test_bad_page_never_claims_intent(self):
        self.send()
        for label, change in (
            ("inconsistent total", lambda pages: pages[1]["page"].update(total=190)),
            ("short page", lambda pages: pages[0]["workers"].pop()),
            ("lost metadata", lambda pages: pages[1].pop("page")),
            ("changed scope", lambda pages: pages[1]["scope"].update(source="bound")),
            ("overlap", lambda pages: pages[1]["workers"].__setitem__(1, pages[0]["workers"][4])),
            ("missing cursor", lambda pages: pages[0]["page"].pop("nextCursor")),
            ("missing total", lambda pages: pages[0]["page"].pop("total")),
            ("flag as cursor", lambda pages: pages[0]["page"].update(nextCursor="--include-remote")),
            ("premature end", lambda pages: pages[0]["page"].update(hasMore=False)),
            ("ambiguous cursor", lambda pages: pages[0].update(next_cursor="different")),
            ("overrun", lambda pages: pages[1]["page"].update(nextCursor="extra")),
        ):
            with self.subTest(label=label):
                pages = self.worker_pages(189)
                change(pages)
                self.assertEqual(self.paged_result(pages), ("full", "partial-workers"))
        pages = self.worker_pages(301)
        pages[1]["page"]["nextCursor"] = pages[0]["page"]["nextCursor"]
        self.assertEqual(self.paged_result(pages[:2]), ("full", "partial-workers"))
        self.assertEqual(self.paged_result([pages[0], TimeoutError()]), ("full", "timeout"))
        self.assertEqual(self.paged_result([{"workers": pages[0]["workers"]}]), ("full", "partial-workers"))
        self.assertEqual(self.paged_result(self.worker_pages(189))[0], "local")

    def test_conflict_on_other_worker_page(self):
        self.send()
        for key in ("taskId", "dispatchId", "agentTerminalHandle"):
            with self.subTest(key=key):
                pages = self.worker_pages(189)
                pages[1]["workers"][-1][key] = self.row[key]
                self.assertEqual(self.paged_result(pages)[0], "full")

    def full_tasks(self, *tasks):
        return {"tasks": list(tasks), "runId": self.run, "count": len(tasks), "legacyReadOnly": False}

    def test_orca_full_task_and_prior_titles(self):
        prior = {"id": "prior", "run_id": self.run, "task_title": "existing", "spec": SPEC}
        self.assertEqual(self.send(prior_page=self.full_tasks(prior)), "registered-local")
        current = {"id": self.row["taskId"], "run_id": self.run, "spec": SPEC, "task_title": self.title}
        self.assertEqual(
            self.paged_result(self.worker_pages(189), self.full_tasks(prior, current))[0], "local"
        )
        self.set_title()
        prior["task_title"] = self.title
        self.assertEqual(self.send(prior_page=self.full_tasks(prior)), "prior-title")

    def test_orca_task_proof_still_required(self):
        self.send()
        current = {"id": self.row["taskId"], "run_id": self.run, "spec": SPEC, "task_title": self.title}
        for change in (
            {"spec": SPEC[:-1]},
            {"spec_truncated": True},
            {"specTruncated": True},
            {"title": "different"},
            {"worktree_path": str(ROOT)},
            {"retryOfDispatchId": "prior"},
        ):
            with self.subTest(change=change):
                result = self.full_tasks(dict(current, **change))
                self.assertEqual(self.paged_result(self.worker_pages(1), result)[0], "full")
        for change in (
            {"count": 2},
            {"count": True},
            {"legacyReadOnly": True},
            {"page": {"total": 3}},
            {"runId": "other"},
            {"page": {"hasMore": True}},
            {"nextCursor": "unexpected"},
            {"page": {"next_cursor": "unexpected"}},
        ):
            with self.subTest(change=change):
                result = dict(self.full_tasks(current), **change)
                self.assertEqual(self.paged_result(self.worker_pages(1), result)[0], "full")
        self.assertEqual(self.paged_result(self.worker_pages(1), {"tasks": [current]})[0], "full")
        self.assertEqual(self.paged_result(self.worker_pages(1), self.full_tasks(current))[0], "local")

    def test_projection_must_agree_with_paged_worker(self):
        self.send()
        for field in ("dispatchId", "taskId", "runId"):
            with self.subTest(field=field):
                self.row["projection"][field] = "other"
                self.assertEqual(self.paged_result(self.worker_pages(189))[0], "full")
                self.row["projection"][field] = self.row[field]
        self.row["projection"]["workspace"] = {"kind": "folder_or_worktree", "path": str(ROOT)}
        self.assertEqual(self.paged_result(self.worker_pages(189))[0], "full")
        self.row["projection"]["workspace"]["path"] = str(self.path)
        self.assertEqual(self.paged_result(self.worker_pages(189))[0], "local")

    def test_local_network_prohibition_is_not_a_request(self):
        for phrase in ("禁止联网。", "不要尝试写入、联网或测试权限边界。", "只读，禁止联网，不写盘。"):
            with self.subTest(phrase=phrase):
                self.assertEqual(g.classify(SPEC + "\n" + phrase), "local")
        for phrase in (
            "禁止联网。但需要联网搜索。",
            "禁止联网，但仍需访问 API。",
            "禁止联网，运行 curl 命令。",
            "不是禁止联网。",
            "不要禁止联网。",
            "不得不联网。",
            "禁止联网吗？",
            "禁止联网限制。",
            "禁止联网。若失败则联网。",
            "不要尝试写入、联网或测试权限边界。还要查询官网。",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(g.classify(SPEC + "\n" + phrase), "full")

    def test_paged_task_list_is_not_unique(self):
        for key in ("nextCursor", "next_cursor"):
            with self.subTest(key=key, phase="registration"):
                self.set_title()
                self.assertNotEqual(self.send(prior_page={"tasks": [], key: "next"}), "registered-local")

        self.set_title()
        self.assertEqual(self.send(), "registered-local")
        for method in ("worker-list", "task-list"):
            with self.subTest(method=method):

                def paged(*args):
                    result = self.lookup(*args)
                    if args[0] == method:
                        result["next_cursor"] = "next"
                    return result

                self.assertEqual(g.decide(self.cfg, self.worker, paged)[0], "full")

    def test_retry_metadata(self):
        self.send()
        self.row["retryOf"] = "prev"
        self.assertEqual(self.result(), "full")

    def test_retry_on_task(self):
        self.send()
        self.task["retry_of"] = "old_dispatch"
        self.assertEqual(self.result(), "full")

    def test_duplicate_title_cannot_resume_binding(self):
        self.send()
        self.assertEqual(self.result(), "local")
        self.send()
        self.assertEqual(self.result(), "full")

    def test_intent_requires_own_reservation(self):
        self.send()
        for path in self.ticket.glob("reserved-*.json"):
            path.unlink()
        self.assertEqual(self.result(), "full")

    def test_binding_cannot_move_to_another_task(self):
        self.send()
        self.assertEqual(self.result(), "local")
        self.task["id"] = self.row["taskId"] = "new"
        self.assertEqual(self.result(), "full")

    def test_distinct_titles_same_body(self):
        self.send()
        first = self.task.copy()
        new = "bridge-" + uuid.uuid4().hex
        self.task = dict(first, id="other", title=new)
        other = dict(
            self.row,
            taskId="other",
            dispatchId="second",
            agentTerminalHandle="structworker_" + str(uuid.uuid4()),
        )
        self.rows.append(other)
        self.extra.append(first)
        self.send(cmd=self.cmd.replace(self.title, new))
        self.assertEqual(self.result(), "local")
        self.assertEqual(
            g.decide(
                self.cfg, dict(self.worker, ORCA_TERMINAL_HANDLE=other["agentTerminalHandle"]), self.lookup
            )[0],
            "local",
        )

    def test_23_full_does_not_interfere(self):
        self.send()
        other = dict(
            self.row,
            taskId="other-task",
            agentTerminalHandle="structworker_" + str(uuid.uuid4()),
            dispatchId=str(uuid.uuid4()),
        )
        self.rows.append(other)
        full = SPEC.replace("local", "full")
        self.send(full)
        self.task["id"] = other["taskId"]
        self.assertEqual(
            g.decide(
                self.cfg, dict(self.worker, ORCA_TERMINAL_HANDLE=other["agentTerminalHandle"]), self.lookup
            )[0],
            "full",
        )
        self.task.update(id=self.row["taskId"], spec=SPEC)
        self.assertEqual(self.result(), "local")

    def test_24_dynamic_shell(self):
        self.send(cmd=self.cmd.replace(str(self.file), "$env:TEMP\\x.md"))
        self.assertEqual(self.result(), "full")

    def test_25_unknown_skill(self):
        self.send(SPEC.replace("\n无\n", "\ncustom-dependency\n"))
        self.assertEqual(self.result(), "full")

    def test_26_unannounced(self):
        self.assertEqual(self.result(), "full")

    def test_27_host_projection_and_windows_newlines(self):
        self.send()
        self.row.update(
            dispatchStatus="pending",
            projection={
                "provider": {"id": "codex", "model": "sample-model"},
                "host": {"id": "local", "kind": "local"},
                "role": "worker",
            },
        )
        self.task["spec"] = SPEC.replace("\n", "\r\n")
        self.assertEqual(self.result(), "local")

    def test_28_reject_foreign_host(self):
        self.send()
        self.row.update(
            projection={"provider": "codex", "role": "worker", "host": {"kind": "remote", "id": "other"}}
        )
        self.assertEqual(self.result(), "full")

    def test_29_provider_must_be_codex(self):
        self.send()
        for provider in [None, "antigravity", {"id": "other"}]:
            self.row.update(
                projection={"provider": provider, "role": "worker", "host": {"kind": "local", "id": "local"}}
            )
            self.assertEqual(self.result(), "full")

    def test_30_plain_text_has_no_media_or_search(self):
        args = g.flags(ROOT / "runtime/local-worker.config.toml")
        for flag in ("view_image", "image_generation", "browser_use", "in_app_browser"):
            self.assertIn(flag, args)
            self.assertEqual(args[args.index(flag) - 1], "--disable")
        self.assertIn('web_search="disabled"', args)

    def test_31_keep_external_capabilities(self):
        for word in (
            "示意图.png",
            "打开图片",
            "看图",
            "分析本地照片",
            "查看设计稿",
            "图形界面",
            "查阅官网",
            "搜索互联网",
            "web_search",
            "网络搜索",
            "image generator",
            "visual review",
            "image.jpg",
            "外部网站",
            "访问链接",
            "远程资料",
            "解析本地表格",
            "本地 .csv 截图",
            "render page",
            "upload file",
            "API 文档",
            "外部服务",
            "抓包",
        ):
            self.send(SPEC.replace("只读本地合成用例", word))
            self.assertEqual(self.result(), "full", word)

    def test_32_guard_auto(self):
        local = SPEC.replace("工具需求：local", "工具需求：auto\n范围限定：仅本地源代码与测试")
        self.send(local)
        self.assertEqual(self.result(), "full")  # release requires explicit local, even with a local scope
        self.send(local.replace("核对边界", "查阅官网"))
        self.assertEqual(self.result(), "full")

    def test_33_return_only_to_same_run(self):
        self.send()
        self.task.update(run_id="wrong")
        self.assertEqual(self.result(), "full")

    def test_34_missing_profile_proof(self):
        self.send()
        self.row.update(projection=None)
        self.assertEqual(self.result(), "full")

    def test_35_unknown_host_or_role(self):
        self.send()
        for change in ({"host": {"kind": "wsl", "id": "local"}}, {"role": "coordinator"}):
            self.row["projection"].update(change)
            self.assertEqual(self.result(), "full")

    def test_36_no_active_on_read_only_pending(self):
        self.send()
        self.row["workerState"] = "ready"
        self.assertEqual(self.result(), "full")

    def test_37_external_or_unclear(self):
        for word in (
            "远程调用",
            "外部 API",
            "调用第三方接口",
            "访问公网",
            "访问云端",
            "搜索引擎",
            "Slack",
            "Notion",
            "Google Docs",
            "search the web",
            "look up online",
            "fetch a URL",
            "send an email",
            "查看附件",
            "查看原图",
            "读取设计图",
            "连接外部数据库",
            "非纯本地",
            "非本地任务",
            "download a file",
        ):
            with self.subTest(word=word):
                self.send(SPEC.replace("只读本地合成用例", word))
                self.assertEqual(self.result(), "full", word)

    def test_38_unique_type_and_marker(self):
        for s in (
            SPEC.replace("工具需求：local", "任务类型：IMPLEMENTATION\n工具需求：local"),
            SPEC.replace("工具需求：local", "工具需求：local\n工具需求 ：full"),
            SPEC.replace("工具需求：local", "工具需求：local\n工具需求: auto"),
        ):
            self.assertEqual(g.classify(s), "full")

    def test_39_optional_servers(self):
        profile = ROOT / "runtime/local-worker.config.toml"
        for servers in [(), ("node_repl",), ("MCP_DOCKER",)]:
            with self.subTest(servers=servers):
                opts = g.flags(profile, servers)
                self.assertIn("apps", opts)
                self.assertEqual(
                    [k for k in opts if k.startswith("mcp_servers.")],
                    ["mcp_servers." + k + ".enabled=false" for k in servers],
                )
        self.assertFalse(g.flags(profile, ("foreign",)))

    def test_local_capability_contract(self):
        plain = SPEC.replace("能力范围：本地文本、源码、测试\n", "")
        self.assertEqual(g.classify(plain), "full")
        for scope in ("本地文本、源码、测试", "源码", "本地文本、测试"):
            self.assertEqual(
                g.classify(plain.replace("工具需求：local", "工具需求：local\n能力范围：" + scope)), "local"
            )
        for scope in ("", "未知", "源码、API", "测试、测试", "源码\n能力范围：测试"):
            self.assertEqual(
                g.classify(plain.replace("工具需求：local", "工具需求：local\n能力范围：" + scope)), "full"
            )

    def test_external_conflict(self):
        local = SPEC
        for phrase in (
            "用 Bing 查询今日新闻",
            "从 GitHub 获取最新 release",
            "调用云服务翻译",
            "工具需求待确认",
            "下载依赖",
            "查询最新消息",
            "使用 curl 请求接口",
            "需要访问 API",
            "use a cloud service",
            "look up the latest release",
            "工具待定",
            "需要视频",
            "访问百度",
            "git fetch origin",
            "npm install",
            "需调用第三方服务",
            "使用ＧｉｔＨｕｂ",
            "工作范围不确定",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(g.classify(local.replace("只读本地合成用例", phrase)), "full")
        self.assertEqual(g.classify(local), "local")

    def test_explicit_service_requests_keep_full_tools(self):
        for phrase in (
            "用 Google 搜索今日汇率",
            "调用 OpenAI API 翻译",
            "使用 Invoke-RestMethod 请求服务",
            "Use Invoke-WebRequest to retrieve the page",
            "call the OpenAI API",
        ):
            with self.subTest(phrase=phrase):
                self.set_title()
                self.row["dispatchId"] = uuid.uuid4().hex
                self.assertEqual(self.send(SPEC.replace("只读本地合成用例", phrase)), "registered-full")
                self.assertEqual(self.result(), "full")
        self.set_title()
        self.row["dispatchId"] = uuid.uuid4().hex
        self.send(SPEC.replace("只读本地合成用例", "搜索本地源码，核对 API 客户端的模拟测试"))
        self.assertEqual(self.result(), "local")

    def test_incomplete_task_proof(self):
        for missing in ("run_id", "spec_truncated", "title"):
            with self.subTest(missing=missing):
                self.set_title()
                self.row["dispatchId"] = uuid.uuid4().hex
                self.send()
                original = self.task.pop(missing)
                try:
                    self.assertEqual(self.result(), "full")
                finally:
                    self.task[missing] = original

    def set_title(self):
        fresh = "bridge-" + uuid.uuid4().hex
        self.cmd = self.cmd.replace(self.title, fresh)
        self.task["title"] = self.title = fresh

    def test_ambiguous_worktree_cannot_use_current_directory(self):
        with contextlib.chdir(self.path):
            self.assertEqual(self.send(), "registered-local")
            for record, field, value in (
                (self.task, "worktree_path", ""),
                (self.row, "worktreePath", "."),
                (self.row["projection"], "worktreePath", "state/.."),
            ):
                with self.subTest(field=field, value=value):
                    record[field] = value
                    self.assertEqual(self.result(), "full")
                del record[field]
            self.row["worktreePath"] = str(self.path.resolve())
            self.assertEqual(self.result(), "local")
            self.task["worktree_path"] = "."
            self.assertEqual(self.result(), "full")

    def test_conflicting_worker_worktree(self):
        self.send()
        self.row["worktreePath"] = str(ROOT)
        self.assertEqual(self.result(), "full")

    def test_registered_in_other_directory(self):
        self.cfg["cwd"] = str(ROOT)
        self.assertNotEqual(self.send(), "registered-local")

    def test_redact_task_title(self):
        self.send()
        self.assertEqual(self.result(), "local")
        self.assertTrue(all(self.title not in p.read_text("ascii") for p in self.ticket.iterdir()))

    def test_runtime_preference_revoked(self):
        self.cfg["local_skills"] = ("tdd",)
        self.send(SPEC.replace("\n无\n", "\ntdd\n"))
        self.cfg["local_skills"] = ()
        self.assertEqual(self.result(), "full")


if __name__ == "__main__":
    unittest.main()
