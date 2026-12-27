"""Exercise the D6f source check without starting Orca, Codex or a model."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "benchmarks/check_skill_sources.py"


class SkillSources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private-source-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "测试 用户"
        self.cwd = self.root / "workspace"
        self.cwd.mkdir()
        self.skills = self.home / ".codex/skills"
        self.system = self.skill("system", "builtin", self.skills / ".system")
        self.workers = [self.skill("user", name, self.skills) for name in ("orca-review", "orca-worker")]

    @staticmethod
    def skill(scope, name, folder):
        path = folder / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fixture")
        return dict(scope=scope, name=name, enabled=True, path=str(path))

    def invoke(self, rows, phase="candidate", code=0, **changes):
        entry = dict(cwd=str(self.cwd), skills=rows, errors=[])
        data = json.dumps({"data": [{**entry, **changes}]}).encode()
        return self.run_check(data, phase, code)

    def run_check(self, data, phase, code, *extra):
        p = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                CLI,
                "--home",
                self.home,
                "--cwd",
                self.cwd,
                "--phase",
                phase,
                *extra,
            ],
            input=data,
            capture_output=True,
            cwd=self.cwd,
            timeout=5,
        )
        self.assertEqual(p.returncode, code, p.stderr)
        self.assertEqual(p.stderr, b"")
        self.assertNotIn(b"private-source-", p.stdout)
        report = json.loads(p.stdout)
        if code == 2:
            return report
        self.assertIs(report["dispatch_allowed"], False)
        self.assertEqual(report["activation"], "unverified")
        self.assertEqual(report["sources"], "verified" if code == 0 else "blocked")
        return report

    def test_clean_control_and_candidate(self):
        self.invoke([self.system], "blank")
        self.invoke([self.system, *self.workers])
        self.assertFalse(list(self.cwd.iterdir()))

    def test_shared_user_skills_even_when_count_delta_is_two(self):
        shared = self.skill("user", "orca-codex-orchestrator", self.root / "daily/.agents/skills")
        control = [self.system, shared]
        for phase, rows in (("blank", control), ("candidate", [*control, *self.workers])):
            with self.subTest(phase=phase):
                self.assertEqual(self.invoke(rows, phase, 1)["reason"], "source")

    def test_reject_missing_duplicate_disabled_or_wrong_scope(self):
        review, worker = self.workers
        for index, rows in enumerate(
            (
                [],
                [self.system],
                [review],
                [review, worker, worker],
                [review, dict(worker, enabled=False)],
                [review, dict(worker, enabled=1)],
                [review, dict(worker, scope="repo")],
                [review, dict(worker, path=review["path"])],
                [review, worker, self.system, self.system],
                [review, worker, dict(self.system, name="orca-codex-orchestrator")],
            )
        ):
            with self.subTest(index=index):
                self.invoke(rows, code=1)
        self.invoke([], "blank", 1)
        self.invoke([self.system, review], "blank", 1)

    def test_require_local_regular_files(self):
        path = Path(self.system["path"])
        original = path.read_bytes()
        path.unlink()
        self.invoke([self.system], "blank", 1)
        path.write_bytes(original)
        for bad in (path.parent / ".." / path.parent.name / path.name, path.parent, path.parent / "other.md"):
            with self.subTest(path=bad):
                self.invoke([dict(self.system, path=str(bad))], "blank", 1)
        other = self.root / "shared-file"
        other.hardlink_to(path)
        self.invoke([self.system], "blank", 1)

    def test_bad_or_ambiguous_evidence(self):
        for change in ({"cwd": str(self.root)}, {"errors": ["private-source-"]}, {"errors": None}):
            with self.subTest(field=list(change)):
                self.invoke([self.system], "blank", 1, **change)
        for name in (None, "", "  "):
            with self.subTest(name=name):
                self.invoke([dict(self.system, name=name)], "blank", 1)
        entry = dict(cwd=str(self.cwd), skills=[self.system], errors=[])
        valid = json.dumps({"data": [entry]}).encode()
        for data in (
            b"{",
            b'{"data": [],' + valid[1:],
            json.dumps({"data": [entry, entry]}).encode(),
            valid.replace(b'"errors": []', b'"errors": ["private-source-"],"errors": []'),
        ):
            with self.subTest(size=len(data)):
                self.run_check(data, "blank", 1)

    def test_reject_ambiguous_arguments(self):
        for option in ("--home", "--cwd", "--phase"):
            with self.subTest(option=option):
                self.assertEqual(
                    self.run_check(b"{}", "blank", 2, option, "blank"),
                    {"schema": 1, "error": "invalid_arguments"},
                )
