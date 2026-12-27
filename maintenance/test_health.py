"""Static health reports on disposable profiles and inert tool binaries."""

import _winapi
import hashlib
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate
import fixture
import health
import inventory
import personal


class Versions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.paths = {
            name: [self.root / (name + ".exe")] for name in ("orca", "codex", "agy", "python", "node")
        }
        self.paths["orca"].append(self.root / "app.asar")
        self.paths["codex"] += [self.root / "codex.js", self.root / "package.json"]
        for files in self.paths.values():
            for path in files:
                fixture.put(path, b"stub")
        self.package = self.root / "package.json"
        self.package.write_bytes(b'{"name":"@openai/codex","version":"0.180.0"}')

    def test_version_artifact_and_path_changes(self):
        before = health.snapshot(self.paths)
        self.assertTrue(health.complete(before))
        self.assertEqual(before, json.loads(json.dumps(before)))
        self.assertNotIn(self.root.name, json.dumps(before))
        self.assertEqual(before["codex"]["version"], "0.180.0")
        self.assertEqual(before, health.snapshot(self.paths))
        for key, files in self.paths.items():
            for p in files:
                with self.subTest(key=key, part=p.name):
                    old = p.read_bytes()
                    p.write_bytes(old.replace(b"0.180.0", b"0.181.0") if p == self.package else b"STUB")
                    now = health.snapshot(self.paths)
                    self.assertEqual([name for name in before if now[name] != before[name]], [key])
                    self.assertTrue(health.complete(now))
                    p.write_bytes(old)
        moved = self.root / "moved.exe"
        moved.write_bytes(b"stub")
        self.assertNotEqual(health.snapshot({**self.paths, "node": [moved]}), before)

    def test_missing_broken_and_linked_artifacts_cannot_certify(self):
        for case in (None, {}, {"orca": True}, {"orca": {"sha256": "x" * 64}}):
            self.assertFalse(health.complete(case))
        self.package.write_bytes(b'{"name":"@openai/codex","version":"private-value"}')
        result = health.snapshot(self.paths)
        self.assertNotIn("private-value", json.dumps(result))
        self.assertIsNone(result["codex"])
        self.paths["node"][0].unlink()
        self.assertIsNone(health.snapshot(self.paths)["node"])
        origin = self.root / "origin"
        fixture.put(origin / "agy.exe", b"must not follow")
        linked = self.root / "linked"
        _winapi.CreateJunction(str(origin), str(linked))
        self.paths["agy"] = [linked / "agy.exe"]
        self.assertIsNone(health.snapshot(self.paths)["agy"])

    def test_local_installation_metadata_is_usable_without_running_tools(self):
        result = health.snapshot()
        self.assertTrue(health.complete(result), [k for k, value in result.items() if value is None])
        self.assertRegex(result["orca"]["version"], r"^[0-9]+\.")
        self.assertRegex(result["codex"]["version"], r"^[0-9]+\.")
        self.assertRegex(result["python"]["version"], r"^3\.")


class HealthReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.home = cls.root / "profile"
        ui = fixture.seed(cls.root)
        changed = personal.derive(cls.home, inventory.capture(cls.home, ui)["files"])
        for n, key in enumerate((fixture.LINK, fixture.SHARED, fixture.OLD, fixture.LAUNCH)):
            (cls.home / key).rename(cls.root / f"parked-{n}")
        for key, raw in changed.items():
            path = cls.home / key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(raw)
        candidate.stage(cls.root)
        candidate.manage(cls.root, cls.home, "install", True)
        cls.entry = cls.home / fixture.LAUNCH / "launcher-v2.exe"
        fixture.put(cls.entry, b"never execute the health probe target")
        cls.entry_sha = hashlib.sha256(cls.entry.read_bytes()).hexdigest()
        cls.paths = {
            name: [cls.root / (name + ".exe")] for name in ("orca", "codex", "agy", "node", "python")
        }
        for group in cls.paths.values():
            fixture.put(group[0], b"never execute this file")
        cls.baseline = health.snapshot(cls.paths)

    @contextmanager
    def change(self, path, data):
        prior = path.read_bytes() if path.is_file() else None
        if data is None:
            path.unlink()
        else:
            path.write_bytes(data)
        try:
            yield
        finally:
            if prior is None:
                path.unlink()
            else:
                path.write_bytes(prior)

    def check(self, status, *, baseline=None, entry=None):
        result = health.inspect(
            self.home,
            self.baseline if baseline is None else baseline,
            self.entry_sha if entry is None else entry,
            paths=self.paths,
        )
        self.assertEqual(result["status"], status, result)
        output = "\n".join(result["lines"])
        for sensitive in ("private-value", self.root.name, self.entry_sha):
            self.assertNotIn(sensitive, output)
        self.assertIn("未验证", output)
        if status != "ok":
            self.assertIn("暂停", output)
        return output

    def test_passive_health_and_mutable_logs(self):
        output = self.check("ok")
        for label in ("派单", "主控", "Worker", "Review", "固定入口", "observe", "设置"):
            self.assertIn(label, output)
        with self.change(self.home / fixture.RUNTIME / "logs/route-sample.jsonl", b"private-value"):
            self.check("ok")

    def test_gate_must_be_an_exact_known_release_even_with_matching_receipts(self):
        active = self.home / fixture.RUNTIME / "profile_gate.py"
        state = self.home / ".orca-agent-bridge"
        (backup,) = (state / "backup").iterdir()
        manifest = json.loads((state / "installed.json").read_bytes())
        original = candidate._read_archive()["runtime/profile_gate.py"]
        self.assertNotEqual(active.read_bytes(), original)
        self.check("ok")
        self.assertEqual(hashlib.sha256(active.read_bytes()).hexdigest(), candidate.BOOT_SHA)
        for gate, expected in (
            (original, "ok"),
            (candidate.gate_bytes(), "ok"),
            (original + b"# private-value", "blocked"),
            (active.read_bytes() + b"# private-value", "blocked"),
        ):
            manifest["files"]["runtime"]["profile_gate.py"] = hashlib.sha256(gate).hexdigest()
            data = json.dumps(manifest).encode("utf8")
            with (
                self.change(active, gate),
                self.change(backup / "runtime/profile_gate.py", gate),
                self.change(backup / "installed.json", data),
                self.change(state / "installed.json", data),
            ):
                self.check(expected)

    def test_no_rebaseline_on_update_and_no_success_without_a_baseline(self):
        self.check("blocked", baseline={})
        self.check("blocked", entry="0" * 64)
        for name, group in self.paths.items():
            with self.subTest(name=name), self.change(group[0], b"updated"):
                self.assertIn("完整工具", self.check("warning"))
                self.check("warning")
            with self.subTest(name=name), self.change(group[0], None):
                self.check("blocked")
        self.check("ok")

    def test_block_on_drift_or_unsafe_policy(self):
        h = self.home
        for p, data in [
            (self.entry, b"private-value"),
            (self.entry, None),
            (self.entry.with_name("profile_gate.py"), b"old code"),
            (h / ".orca-agent-bridge/installed.json", b'{"project":"private-value"}'),
            (h / ".orca-agent-bridge/operation.lock", b"private-value"),
            (h / fixture.RUNTIME / "launcher-v2.exe", b"arbitrary"),
            (h / fixture.RUNTIME / "policy.json", b'{"mode":"enabled"}'),
            (h / fixture.RUNTIME / "policy.json", b'{ "mode": "observe" }'),
            (h / fixture.RUNTIME / "DEGRADED.txt", b"private-value"),
            (h / fixture.RUNTIME / "runtime.py", b"private-value"),
            (h / personal.MANAGED / "hooks.json", None),
            (h / personal.MANAGED / "skills/orca-codex-orchestrator/SKILL.md", b"private-value"),
            (h / ".codex/skills/orca-worker/SKILL.md", None),
            (h / ".codex/skills/orca-review/SKILL.md", b"unexpected"),
            (h / personal.NEW / "hooks.json", personal.encode({**personal.KEEP, **personal.LEGACY})),
            (h / personal.USER, b'{"orca-status":{}}'),
            (
                h / personal.USER,
                b'{"orca-status": ["PreInvocation","PostInvocation","Stop","PreToolUse","PostToolUse"]}',
            ),
            (h / personal.CONFIG, b'{"plugins":{"orca-agent-bridge":{"enabled":false}}}'),
        ]:
            with self.subTest(name=p.name), self.change(p, data):
                self.check("blocked")

    def test_duplicate_skill_or_untrusted_hook_blocks(self):
        extra = self.home / ".agents/skills/orca-worker"
        extra.mkdir()
        try:
            self.check("blocked")
        finally:
            extra.rmdir()
        plugin = self.home / fixture.PLUGINS / "unrelated"
        fixture.put(plugin / "plugin.json", {"name": plugin.name})
        try:
            with self.change(plugin / "hooks.json", personal.encode(personal.LEGACY)):
                self.check("blocked")
        finally:
            (plugin / "plugin.json").unlink()
            plugin.rmdir()


if __name__ == "__main__":
    unittest.main(verbosity=2)
