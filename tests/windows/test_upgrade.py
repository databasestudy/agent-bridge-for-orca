import concurrent.futures as cf
import unittest

from fixtures import lab


class Upgrade(unittest.TestCase):
    def test_01_accepted_patch_on_real_codex(self):
        with lab() as h:
            h.hook()
            self.assertEqual(h.decide()[0], "local", h.stats())
            self.assertGreaterEqual(h.calls("help"), 4)
            self.assertGreater(h.calls("version"), 0)

    def test_02_invalid_orca_contract_same_version(self):
        with lab(version="1.4.322") as h:
            (h.here / "worker-list.help").write_text("orca orchestration worker-list --json", "ascii")
            h.hook()
            self.assertEqual(h.decide()[0], "full", h.stats())
            self.assertTrue((h.here / "DEGRADED.txt").is_file())

    def test_03_no_repeat_probe(self):
        with lab() as h:
            i = h.add(extra="\n另一份本地检查。")
            h.hook()
            self.assertEqual(h.decide()[0], "local")
            start = h.calls("help")
            self.assertTrue(start)
            h.hook(i)
            self.assertEqual(h.decide(i)[0], "local")
            self.assertEqual(h.calls("help"), start)
            self.assertEqual(h.calls("version"), 1)

    def test_04_full_task_no_probe(self):
        with lab() as h:
            h.hook(1)
            self.assertEqual(h.decide(1)[0], "full")
            self.assertEqual(h.calls("help"), 0)
            self.assertFalse((h.here / "DEGRADED.txt").exists())

    def test_05_version_mismatch_no_local(self):
        with lab(version="1.4.322") as h:
            (h.here / "version.txt").write_text("1.6.1", "ascii")
            h.hook()
            self.assertEqual(h.decide()[0], "full")
            self.assertTrue((h.here / "DEGRADED.txt").is_file())

    def test_06_simultaneous(self):
        with lab() as h:
            indices = [0] + [h.add(extra="\n核对样例 " + str(i)) for i in range(3)]
            with cf.ThreadPoolExecutor(4) as pool:
                timings = list(pool.map(h.hook, indices))
                self.assertEqual([x[0] for x in pool.map(h.decide, indices)], ["local"] * 4, h.stats())
            self.assertEqual(h.calls("version"), 1)
            self.assertTrue(max(timings) < 3950, timings)

    def test_07_new_project_metadata_does_not_invalidate_a_build(self):
        with lab() as h:
            profile = h.here / "user"
            root = profile / ".codex"
            root.mkdir(parents=True)
            cfg = root / "config.toml"
            cfg.write_text(
                '[mcp_servers.MCP_DOCKER]\ncommand="x"\n[mcp_servers.node_repl]\ncommand="y"\n', "utf8"
            )
            h.env.update(USERPROFILE=str(profile), CODEX_HOME=str(root))
            h.hook()
            with cfg.open("a", encoding="utf8") as f:
                f.write("\n[projects.example]\n# local metadata\n")
            self.assertEqual(h.decide()[0], "local", h.stats())
            again = h.add()
            h.hook(again)
            self.assertEqual(h.decide(again)[0], "local")
            self.assertEqual(h.calls("version"), 1)

    def test_08_config_and_same_body_pair(self):
        with lab() as h:
            other = h.add()
            # Same body, separate titles. Simulate a revoked skill before the second start.
            config = h.profile / ".orca-agent-bridge/config.toml"
            config.parent.mkdir()
            config.write_text('schema_version=1\n[routing]\nlocal_skills=["project-check"]\n', "utf8")
            for index in (0, other):
                spec = h.tasks[index]["spec"].replace("\n无\n", "\nproject-check\n")
                h.tasks[index]["spec"] = spec
                (h.here / f"派单 {index}.md").write_text(spec, "utf8")
            h.flush()
            h.hook(0)
            h.hook(other)
            self.assertEqual(h.decide(other)[0], "local", h.stats())
            config.write_text("schema_version=1\n", "utf8")
            self.assertEqual(h.decide(0)[0], "full", h.stats())
            config.write_text('schema_version=1\n[routing]\nmode="enabled"\n', "utf8")
            self.assertEqual(h.decide(other)[0], "full", h.stats())

    def test_09_title_mismatch(self):
        with lab() as h:
            h.hook()
            h.tasks[0]["title"] = h.tasks[1]["title"]
            h.flush()
            self.assertEqual(h.decide()[0], "full", h.stats())
            self.assertIn("ambiguous-title", h.stats()["reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
