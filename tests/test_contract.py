"""Test the candidate dispatch examples against both existing independent systems. No launch."""

import re
import runpy
import tempfile
import unittest
from pathlib import Path

from test_routing import ROOT, g

new = ROOT / "skills/orca-codex-orchestrator"
guard = runpy.run_path(str(ROOT / "hooks/dispatch_guard.py"))


def read(name):
    return (new / name).read_text("utf-8-sig")


samples = re.findall("~~~text\n(.*?)\n~~~", read("references/dispatch.md"), re.S)


class Compatibility(unittest.TestCase):
    def test_local_examples(self):
        self.assertEqual(len(samples), 5)
        for s in samples:
            with self.subTest(task=s.splitlines()[1]):
                self.assertEqual(g.classify(s), "local")

    def test_missing_full_media(self):
        for s in samples:
            for change in [
                "",
                "工具需求：full",
                "工具需求：local\n需要截图",
                "工具需求：local\n需要联网查证",
                "工具需求：local\n复核文档需 MCP",
            ]:
                self.assertEqual(g.classify(s.replace("工具需求：local", change)), "full")

    def test_guard(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sample.md"
            cmd = f'& $env:ORCA_CLI_COMMAND orchestration worker-start --environment local --spec-file "{p}" --worktree current --agent codex --model sample-model --effort medium --json'

            def evaluate(spec, invocation):
                p.write_text(spec, "utf8")
                payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": invocation}}, "cwd": d}
                return guard["evaluate"](payload)[0]

            for spec in samples:
                with self.subTest(role=spec.splitlines()[1]):
                    for kind in ("local", "full"):
                        s = spec.replace("工具需求：local", "工具需求：" + kind)
                        self.assertEqual(evaluate(s, cmd), "allow")
                        for c in (
                            cmd.replace(" --effort medium", ""),
                            cmd.replace(" --model sample-model", ""),
                            cmd.replace("medium", "ultra"),
                        ):
                            self.assertEqual(evaluate(s, c), "deny")
                        for bad in (s.replace("【目标文件】", ""), s.replace("【验收命令", "【省略")):
                            self.assertEqual(evaluate(bad, cmd), "deny")
                        if "IMPLEMENTATION" not in s:
                            self.assertEqual(
                                evaluate(s.replace("禁止委派或派单", "授权单层原生并行"), cmd), "deny"
                            )

    def test_ambiguous_flags(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "dispatch.md"
            file.write_text(samples[0], "utf8")
            prefix = f'orca orchestration worker-start --agent codex --spec-file "{file}" '
            for flags in (
                "--model --effort medium",
                "--model a --model b --effort low",
                "--model a --effort low --effort ultra",
                "--model a --effort typo",
                "--model a --effort low --task-title first --task-title second",
                '--model a --effort medium --spec-file "second.md"',
            ):
                with self.subTest(flags=flags):
                    actual = guard["evaluate"]({"toolCall": {"args": {"CommandLine": prefix + flags}}})
                    self.assertEqual(actual[0], "deny")

    def test_shape(self):
        skill = read("SKILL.md")
        for expected in ("工具需求：local", "工具需求：full", "run-current", "worker_done"):
            self.assertIn(expected, skill)

    def test_standard_boundary_and_legacy(self):
        from test_routing import SPEC

        generic = SPEC.replace("禁止激活 captain-crew", "禁止递归编排")
        for text in (generic, SPEC):
            self.assertFalse(guard["_check_contract"](guard["_parse_sections"](text)))
            self.assertEqual(g.classify(text), "local")
        self.assertEqual(g.classify(generic.replace("禁止递归编排", "允许递归编排")), "full")
        self.assertNotIn("captain-crew", read("references/dispatch.md"))

    def test_relative_spec_and_model(self):
        from test_routing import SPEC

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "task.md"
            path.write_text(SPEC, "utf8")
            cmd = 'orca orchestration worker-start --environment local --agent codex --worktree current --model good --effort low --spec-file "task.md"'
            payload = {"cwd": d, "toolCall": {"args": {"CommandLine": cmd}}}
            self.assertEqual(guard["evaluate"](payload)[0], "deny")
            invalid = cmd.replace("task.md", str(path)).replace("good", "!invalid")
            self.assertIsNone(g.extract_cmd(invalid, {"ORCA_CLI_COMMAND": "orca"}))

    def test_skills_opt_in(self):
        from test_routing import SPEC

        spec = SPEC.replace("\n无\n", "\ntdd\n")
        self.assertEqual(g.classify(spec), "full")
        self.assertEqual(g.classify(spec, ("tdd",)), "local")
        self.assertEqual(g.classify(spec.replace("tdd", "无,tdd"), ("tdd",)), "full")
        self.assertEqual(g.classify(spec.replace("tdd", "browser"), ("browser",)), "full")


if __name__ == "__main__":
    unittest.main()
