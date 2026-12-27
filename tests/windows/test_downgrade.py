import multiprocessing
import os
import time
import unittest

from build import load_module
from fixtures import lab, write

EVENTS = (("compat", "cached-ok"), ("hook", "registered-local"), ("launch", "matched-local"))


def _write_routes(folder, ready, worker):
    gate = load_module(folder, "profile_gate")
    for batch in range(4):
        for event, reason in EVENTS:
            ready.wait(timeout=10)
            gate.record(event, reason, f"{worker:08x}{batch:08x}", 0.08, "enabled")


class RouteLog(unittest.TestCase):
    def test_observe_paged_startup_and_bad_second_page(self):
        with lab(version="1.4.322") as h:
            write(h.here / "policy.json", {"mode": "observe"})
            index = h.add(extra="\n不要尝试写入、联网或测试权限边界。")
            h.hook(index)
            self.assertIn("registered-local", h.stats()["reasons"])
            task = h.tasks[index]
            task["task_title"] = task.pop("title")
            del task["spec_truncated"]
            tasks = {"runId": h.run, "tasks": [task], "count": 1, "legacyReadOnly": False}
            write(h.here / "task-list.json", {"result": tasks})
            rows = [{"dispatchId": f"historical-{i}", "workerState": "succeeded"} for i in range(188)]
            first = {
                "workers": rows[:100],
                "page": {"limit": 100, "total": 189, "hasMore": True, "nextCursor": "opaque+/=100"},
            }
            second = {
                "workers": rows[100:],
                "page": {"limit": 100, "total": 189, "hasMore": False, "nextCursor": None},
            }
            write(h.here / "worker-list.json", {"result": first})
            write(h.here / "worker-list-next.json", {"result": second})
            self.assertEqual(h.decide(index)[0], "full")
            self.assertEqual(h.stats()["reasons"][-1], "partial-workers")
            second["workers"].append(h.workers[index])
            write(h.here / "worker-list-next.json", {"result": second})
            self.assertEqual(h.decide(index)[0], "full")
            self.assertEqual(h.stats()["reasons"][-1], "would-local")
            self.assertEqual(h.calls("call-worker-list"), 4)

    def test_log_open_failure_keeps_full_and_hook_neutral(self):
        with lab() as h:
            h.hook()
            self.assertIn("registered-local", h.stats()["reasons"])
            (h.here / "logs").rename(h.here / "saved-logs")
            self.assertEqual(h.decide()[0], "full")
            h.hook(h.add())
            self.assertFalse((h.here / "logs").exists())

    def test_hook_removes_only_expired_route_logs(self):
        with lab() as h:
            logs = h.here / "logs"
            expired = logs / "route-20000101.jsonl"
            recent = logs / "route-20000102.jsonl"
            other = logs / "other-20000101.jsonl"
            for path, days in ((expired, 15), (recent, 13), (other, 15)):
                path.touch()
                stamp = time.time() - days * 86400
                os.utime(path, (stamp, stamp))
            h.hook()
            self.assertFalse(expired.exists())
            self.assertTrue(recent.exists())
            self.assertTrue(other.exists())
            rows = h.routes()
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual(set(row), {"utc", "event", "reason", "id", "ms", "mode"})

    def test_concurrent_appends_keep_every_event(self):
        with lab() as h:
            ctx = multiprocessing.get_context("spawn")
            ready = ctx.Barrier(4)
            writers = []
            try:
                for worker in range(4):
                    process = ctx.Process(target=_write_routes, args=(h.here, ready, worker))
                    process.start()
                    writers.append(process)
                for process in writers:
                    process.join(timeout=20)
                    self.assertEqual(process.exitcode, 0)
            finally:
                for process in writers:
                    if process.is_alive():
                        process.terminate()
                        process.join()
                    process.close()

            rows = h.routes()
            self.assertEqual(len(rows), 48)
            self.assertCountEqual(
                [(row["event"], row["reason"], row["id"]) for row in rows],
                [
                    (event, reason, f"{worker:08x}{batch:08x}")
                    for worker in range(4)
                    for batch in range(4)
                    for event, reason in EVENTS
                ],
            )


class Downgrade(unittest.TestCase):
    def test_01_explicit_local_never_silent_if_hook_vanished(self):
        with lab() as h:
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").is_file())

    def test_02_unmarked_or_explicit_full_do_not_alert(self):
        with lab() as h:
            for text in ["工具需求：full", ""]:
                h.tasks[0]["spec"] = h.tasks[0]["spec"].replace("工具需求：local", text)
                h.flush()
                self.assertEqual(h.decide()[0], "full")
            self.assertFalse((h.here / "DEGRADED.txt").exists())

    def test_03_non_orca_has_no_effect(self):
        with lab() as h:
            h.env.pop("ORCA_APP_VERSION")
            h.env.pop("ORCA_STRUCTURED_SESSION")
            h.hook()
            self.assertEqual(h.calls("call"), 0)
            self.assertFalse((h.here / "DEGRADED.txt").exists())

    def test_04_other_home_cannot_inherit_verified_preset(self):
        with lab() as h:
            h.hook()
            home = h.here / "another-account"
            home.mkdir()
            (home / "config.toml").write_text("", "utf8")
            h.env["CODEX_HOME"] = str(home)
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").exists())

    def test_05_no_mcp_transport(self):
        with lab() as h:
            focus = h.here / "changed-profile"
            dest = focus / ".codex"
            dest.mkdir(parents=True)
            (dest / "config.toml").write_text('[mcp_servers.MCP_DOCKER]\ncommand="sample"\n', "utf8")
            h.env.update(USERPROFILE=str(focus), CODEX_HOME=str(dest))
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertIn("mcp-config", (h.here / "DEGRADED.txt").read_text("utf-8-sig"))

    def test_06_corrupt_cached_result_cannot_authorize(self):
        with lab() as h:
            h.hook()
            f = next(v for v in (h.here / "compat-cache").glob("*.json") if len(v.stem) == 64)
            f.write_text('{"ok":true}', "ascii")
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").exists())

    def test_07_missing_host_provider_or_role(self):
        with lab() as h:
            h.hook()
            h.workers[0]["projection"].pop("host")
            self.assertEqual(h.workers[0]["projection"]["role"], "worker")
            h.flush()
            self.assertEqual(h.decide()[0], "full")

    def test_08_transient_error_no_permanent_failure(self):
        with lab() as h:
            path = h.here / "worker-start.help"
            old = path.read_bytes()
            path.write_text("missing", "ascii")
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").is_file())
            h.hook(0)
            self.assertEqual(h.calls("version"), 1)
            h.version("1.4.324")
            path.write_bytes(old)
            i = h.add(extra="\n同一工作区的新派单")
            h.hook(i)
            self.assertEqual(h.decide(i)[0], "local", h.stats())
            self.assertFalse((h.here / "DEGRADED.txt").exists())
            self.assertEqual(h.calls("version"), 2)

    def test_09_changed_between_hook_and_worker(self):
        with lab() as h:
            h.hook()
            h.version("1.5.0")
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").is_file())

    def test_10_version_swap_back_reuses_success(self):
        with lab() as h:
            for n, ver in enumerate(["1.4.323", "1.5.0", "1.4.323"]):
                h.version(ver)
                i = h.add(extra="\n验收 " + str(n))
                h.hook(i)
                self.assertEqual(h.decide(i)[0], "local", h.stats())
            self.assertEqual(h.calls("version"), 2)

    def test_11_no_sensitive_log_fields(self):
        with lab() as h:
            h.hook()
            self.assertEqual(h.decide()[0], "local")
            for base in ["logs", "runtime", "compat-cache"]:
                for p in (h.here / base).iterdir():
                    if p.is_file():
                        log = p.read_text("utf8", errors="ignore")
                        for item in [
                            str(h.here),
                            "price.ts",
                            "quote",
                            "ORCA_CLI_COMMAND",
                            h.run,
                            h.sessions[0],
                            h.workers[0]["dispatchId"],
                            h.workers[0]["agentTerminalHandle"],
                        ]:
                            self.assertNotIn(item, log)

    def test_12_bad_profile_no_charge_and_warn(self):
        with lab() as h:
            focus = h.here / "changed-profile"
            dest = focus / ".codex"
            dest.mkdir(parents=True)
            (dest / "config.toml").write_text("", "utf8")
            (h.here / "local-worker.config.toml").write_text('model="unexpected"', "utf8")
            h.env.update(USERPROFILE=str(focus), CODEX_HOME=str(dest))
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").is_file())
            self.assertEqual(h.calls("version"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
