"""The three entry points only ever see a disposable, non-writing CLI in these tests."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pack_cli  # noqa: E402

STUB = b"""import sys
from pathlib import Path
assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode and sys.flags.utf8_mode
assert sys.version_info[:2] == (3, 12)
assert len(sys.argv) == 2
print('ORIGIN:' + ('npx' if '_npx' in Path(__file__).parts else 'portable'))
print('PROBE:' + sys.argv[1] + ':' + sys.stdin.readline().strip())
sys.exit(23 if sys.argv[1] in ('repair', 'online-rollback') else 0)
"""


# Distinct Python processes load only the delivered package. No substitution of
# online.payload or the version constant in a running install, upgrade or rollback.
PACKAGE_SWITCH = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import candidate, engine, fixture, online, slot_loader
work = Path(sys.argv[2])
op, pin = sys.argv[3:]
assert work == Path.cwd() / "isolated" and not work.is_relative_to(Path.home() / ".codex")
runtime = work / "profile" / engine.TARGETS["runtime"]
base = slot_loader.slot_base()
hot = {"version": "1.1.1", "sha256": pin}
if op == "install":
    ui = fixture.seed(work)
    ui["capture"] = "fixed"
    engine.install(work, ui)
else:
    assert engine.load(work)["plan"] is None
    if op == "update":
        assert online.perform(work, op) == "updated"
        assert slot_loader.slot_select(runtime, "during") == hot
        assert slot_loader.slot_bytes(runtime, hot) == candidate.route_bytes()
    else:
        assert op == "rollback" and online.perform(work, op) == "rolled-back"
        assert slot_loader.slot_select(runtime, "after") == base
        assert slot_loader.slot_select(runtime, "during") == hot
assert slot_loader.slot_select(runtime, "before") == base
assert (runtime / "profile_gate.py").read_bytes() == candidate.boot_bytes()
assert engine.load(work)["release"] == "1.1.0"
print(op)
"""


class PackCLI(unittest.TestCase):
    def test_compatibility_pins_survive_document_replacement(self):
        # Witness for the original document. No original text needed by the public builder.
        history = bytes.fromhex("03cad416f254c912608786d3b3d0e5ff34f718d5df46464de96bdfb2801fa526")
        c = pack_cli.candidate
        source = c._read_archive()
        self.assertNotEqual(hashlib.sha256(source["docs/history.md"]).digest(), history)
        for gate, public, old in zip(
            (source[c.GATE], c.gate_bytes(), c.boot_bytes()),
            c.PUBLIC_SOURCES,
            c.RECOVERY_SOURCES,
            strict=True,
        ):
            files = {**source, c.GATE: gate}
            self.assertEqual(c._digest(files), public)
            hashes = {k: hashlib.sha256(v).digest() for k, v in files.items()}
            hashes["docs/history.md"] = history
            wire = b"".join(k.encode() + b"\0" + v for k, v in sorted(hashes.items()))
            self.assertEqual(hashlib.sha256(wire).hexdigest(), old)

    def test_recomputed_checksums_do_not_authorize_mismatched_component_versions(self):
        files = pack_cli.collect()
        for marker in (b"CLI_VERSION", b"ROUTE_VERSION", b"RELEASE"):
            with self.subTest(marker=marker):
                changed = {**files, "lifecycle.py": files["lifecycle.py"] + b"\n" + marker + b' = "9.0.0"\n'}
                changed["SHA256SUMS.txt"] = pack_cli.checksums(changed)
                with self.assertRaises(ValueError):
                    pack_cli.archive(changed)

    def test_gate_patch_is_required_and_independently_pinned(self):
        files = pack_cli.collect()
        name = "profile_gate.py"
        self.assertIn(name, set(files))
        self.assertEqual(files[name], (HERE.parent / "runtime" / name).read_bytes())
        self.assertTrue({"online.py", "slot_loader.py"} <= set(files))
        self.assertEqual(json.loads(files["package.json"])["version"], "1.1.1")
        changed = {**files, "slot_loader.py": files["slot_loader.py"] + b"# unknown loader\n"}
        changed["SHA256SUMS.txt"] = pack_cli.checksums(changed)
        with self.assertRaises(ValueError):
            pack_cli.archive(changed)
        for replacement in (b"# unknown patch\n", pack_cli.candidate._read_archive()["runtime/" + name]):
            changed = {**files, name: replacement}
            changed["SHA256SUMS.txt"] = pack_cli.checksums(changed)
            with self.assertRaises(ValueError):
                pack_cli.archive(changed)

    def test_portable_stage_uses_its_own_pinned_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder, _ = pack_cli.build(root, pack_cli.collect())
            work = root / "isolated"
            work.mkdir()
            code = (
                "import sys,pathlib;sys.path.insert(0,sys.argv[1]);import candidate;"
                "candidate.stage(pathlib.Path(sys.argv[2]))"
            )
            command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, folder, work]
            gate = folder / "profile_gate.py"
            pinned = gate.read_bytes()
            gate.write_bytes(b"# unexpected\n")
            bad = subprocess.run(command, cwd=root, capture_output=True, timeout=10)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("路由补丁摘要不匹配", bad.stderr.decode("utf8"))
            self.assertFalse((work / "source").exists())
            gate.write_bytes(pinned)
            loader = folder / "slot_loader.py"
            original = loader.read_bytes()
            loader.write_bytes(original + b"# unexpected\n")
            bad = subprocess.run(command, cwd=root, capture_output=True, timeout=10)
            self.assertNotEqual(bad.returncode, 0)
            self.assertFalse((work / "source").exists())
            loader.write_bytes(original)
            good = subprocess.run(command, cwd=root, capture_output=True, timeout=10)
            self.assertEqual(good.returncode, 0, good.stderr.decode("utf8"))
            assembled = (work / "source/runtime/profile_gate.py").read_bytes()
            self.assertEqual(hashlib.sha256(assembled).hexdigest(), pack_cli.candidate.BOOT_SHA)
            self.assertTrue(assembled.endswith(original))

    def test_exact_manifest_and_pinned_source(self):
        files = pack_cli.collect()
        manifest = json.loads(files["package.json"])
        self.assertEqual(set(files), {"package.json", "LICENSE", *manifest["files"]})
        self.assertEqual(manifest["bin"], {"orca-agent-bridge": "bridge.js"})
        self.assertTrue(manifest["private"])
        self.assertFalse(set(manifest) & {"scripts", "dependencies", "devDependencies"})
        self.assertTrue({"cli.py", "Install.cmd", "Bridge.cmd", "bridge.sh"} <= set(files))
        self.assertFalse(any(s.startswith(("test_", "window")) for s in files))
        self.assertFalse(any(s.endswith((".dpapi", ".log", ".exe", ".toml", ".txt.bak")) for s in files))
        self.assertEqual(
            hashlib.sha256(files[pack_cli.candidate.ARCHIVE]).hexdigest(), pack_cli.candidate.ZIP
        )
        self.assertEqual(pack_cli.archive(files), pack_cli.archive(files))
        with tarfile.open(fileobj=io.BytesIO(pack_cli.archive(files)), mode="r:gz") as tar:
            self.assertEqual(set(tar.getnames()), {"package/" + key for key in files})
            for entry in tar:
                self.assertTrue(entry.isfile())
                self.assertEqual(tar.extractfile(entry).read(), files[entry.name[8:]])
                if entry.name in ("package/bridge.js", "package/bridge.sh"):
                    self.assertTrue(entry.mode & 0o111)
        checks = dict(line.split("  ", 1)[::-1] for line in files["SHA256SUMS.txt"].decode().splitlines())
        self.assertEqual(
            checks, {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k != "SHA256SUMS.txt"}
        )

    def test_unexpected_payload_or_scripts_rejected(self):
        files = pack_cli.collect()
        for extra in ("window.json", "auth.json", "../escape.py", ".npmrc"):
            with self.subTest(name=extra), self.assertRaises(ValueError):
                pack_cli.archive({**files, extra: b""})
        for extra in ({"scripts": {"preinstall": "ignored"}}, {"files": ["*"]}):
            changed = {**json.loads(files["package.json"]), **extra}
            with self.subTest(keys=list(extra)), self.assertRaises(ValueError):
                pack_cli.archive({**files, "package.json": json.dumps(changed).encode()})
        for content in (b"sk-" + b"x" * 28, b"\x00", b"\xff", b"c:/" + b"users/fixture/"):
            with self.subTest(content_size=len(content)), self.assertRaises(ValueError):
                changed = {**files, "README.md": content}
                changed["SHA256SUMS.txt"] = pack_cli.checksums(changed)
                pack_cli.archive(changed)
        with patch.object(pack_cli.candidate, "ZIP", "a" * 64), self.assertRaises(ValueError):
            pack_cli.collect()

    def test_separate_online_gate_requires_manifest_and_its_own_pin(self):
        files = pack_cli.collect()
        self.assertNotIn("online_gate.py", files)
        payload = b"# standalone online payload\n"
        extra = {**files, "online_gate.py": payload}
        extra["SHA256SUMS.txt"] = pack_cli.checksums(extra)
        with self.assertRaises(ValueError):
            pack_cli.archive(extra)
        with patch.object(pack_cli.candidate, "ROUTE_SHA", pack_cli.sha(payload)):
            with self.assertRaises(ValueError):
                pack_cli.archive(files)
            with self.assertRaises(ValueError):
                pack_cli.archive(extra)
            meta = json.loads(extra["package.json"])
            meta["files"].append("online_gate.py")
            extra["package.json"] = json.dumps(meta).encode("utf8")
            extra["SHA256SUMS.txt"] = pack_cli.checksums(extra)
            with self.assertRaises(ValueError):
                pack_cli.archive(extra)
            with (
                patch.object(pack_cli, "VERSION", "1.1.2"),
                patch.object(pack_cli.lifecycle, "ROUTE_VERSION", "1.1.1"),
            ):
                with self.assertRaises(ValueError):
                    pack_cli.archive(extra)
                meta["version"] = "1.1.2"
                extra["package.json"] = json.dumps(meta).encode("utf8")
                extra["lifecycle.py"] = (
                    files["lifecycle.py"]
                    .replace(b'ROUTE_VERSION = "1.1.0"', b'ROUTE_VERSION = "1.1.1"')
                    .replace(b'CLI_VERSION = "1.1.1"', b'CLI_VERSION = "1.1.2"')
                )
                extra["SHA256SUMS.txt"] = pack_cli.checksums(extra)
                self.assertTrue(pack_cli.archive(extra))
                extra["online_gate.py"] = payload + b"# unknown\n"
                extra["SHA256SUMS.txt"] = pack_cli.checksums(extra)
                with self.assertRaises(ValueError):
                    pack_cli.archive(extra)

    def test_independent_offline_build_of_future_online_payload(self):
        files = pack_cli.collect()
        gate = files["profile_gate.py"]
        payload = gate + b"# reviewed synthetic update\n"
        pin = pack_cli.sha(payload)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            here = root / "maintenance"
            here.mkdir()
            for name in pack_cli.LOCAL:
                (here / name).write_bytes(files[name])
            (root / "LICENSE").write_bytes(files["LICENSE"])
            (root / "runtime").mkdir()
            (root / "runtime/profile_gate.py").write_bytes(gate)
            shutil.copytree(HERE.parent / "compat", root / "compat")
            (here / "online_gate.py").write_bytes(payload)
            meta = json.loads(files["package.json"])
            meta["version"] = "1.1.2"
            meta["files"].append("online_gate.py")
            (here / "package.json").write_text(json.dumps(meta), encoding="utf8")
            (here / "candidate.py").write_bytes(
                files["candidate.py"].replace(b"ROUTE_SHA = GATE_SHA", f'ROUTE_SHA = "{pin}"'.encode())
            )
            (here / "lifecycle.py").write_bytes(
                files["lifecycle.py"]
                .replace(b'ROUTE_VERSION = "1.1.0"', b'ROUTE_VERSION = "1.1.1"')
                .replace(b'CLI_VERSION = "1.1.1"', b'CLI_VERSION = "1.1.2"')
            )
            with (
                patch.object(pack_cli, "HERE", here),
                patch.object(pack_cli, "VERSION", "1.1.2"),
                patch.object(pack_cli.lifecycle, "ROUTE_VERSION", "1.1.1"),
                patch.object(pack_cli.candidate, "__file__", str(here / "candidate.py")),
                patch.object(pack_cli.candidate, "ROUTE_SHA", pin),
            ):
                portable, _ = pack_cli.build(root, pack_cli.collect())
            code = (
                "import sys,hashlib;sys.path.insert(0,sys.argv[1]);import candidate, online;"
                "release,raw=online.payload(); print(release,hashlib.sha256(raw).hexdigest(),"
                "hashlib.sha256(candidate.boot_bytes()).hexdigest())"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", code, portable],
                cwd=root,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf8"))
            self.assertEqual(result.stdout.decode().split(), ["1.1.1", pin, pack_cli.candidate.BOOT_SHA])
            base, _ = pack_cli.build(root, files)
            work = root / "isolated"
            work.mkdir()
            for folder, operation in ((base, "install"), (portable, "update"), (base, "rollback")):
                with self.subTest(operation=operation):
                    probe = subprocess.run(
                        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-", folder, work, operation, pin],
                        cwd=root,
                        input=PACKAGE_SWITCH.encode(),
                        capture_output=True,
                        timeout=90,
                    )
                    self.assertEqual(probe.returncode, 0, probe.stderr.decode("utf8"))
                    self.assertEqual(probe.stdout.strip(), operation.encode())

    def test_no_overwrite_on_changed_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            files = pack_cli.collect()
            folder, tgz = pack_cli.build(root, files)
            self.assertEqual(tgz.read_bytes(), pack_cli.archive(files))
            self.assertEqual(pack_cli.build(root, files), (folder, tgz))
            (folder / "window.json").write_bytes(b"private")
            with self.assertRaises(ValueError):
                pack_cli.build(root, files)
            self.assertEqual((folder / "window.json").read_bytes(), b"private")


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="bridge-cli-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve() / "有空格 的目录"
        cls.root.mkdir()
        files = pack_cli.collect()
        files["cli.py"] = STUB
        files["SHA256SUMS.txt"] = pack_cli.checksums(files)
        cls.folder, cls.tgz = pack_cli.build(cls.root, files)
        cls.cmd = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
        cls.npx = Path(os.environ["ProgramFiles"]) / "nodejs/npx.cmd"
        git = Path(shutil.which("git.exe")).resolve()
        cls.bash = git.parent.parent / "bin/bash.exe"
        cls.env = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
        cls.env.pop("BASH_ENV", None)
        cls.env.pop("NODE_OPTIONS", None)
        cls.env.update(
            npm_config_cache=str(cls.root / "cache"),
            npm_config_userconfig=str(cls.root / "empty-user-config"),
            npm_config_globalconfig=str(cls.root / "empty-global-config"),
            npm_config_offline="true",
            npm_config_ignore_scripts="true",
            npm_config_update_notifier="false",
            npm_config_audit="false",
            npm_config_fund="false",
        )

    def run_probe(self, command, *args, expected=None, code=0):
        p = subprocess.run(
            [*command, *args],
            cwd=self.folder,
            env=self.env,
            input="中文\n",
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=40,
        )
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        if expected is None:
            self.assertNotIn("PROBE:", p.stdout)
        else:
            self.assertIn("PROBE:" + expected + ":中文", p.stdout)
            self.assertIn("ORIGIN:" + ("npx" if command[0] == self.npx else "portable"), p.stdout)

    def test_cmd_and_double_click(self):
        cmd = [self.cmd, "/d", "/c", "Bridge.cmd"]
        for action in [
            "install",
            "status",
            "update",
            "repair",
            "rollback",
            "uninstall",
            "rehearse",
            "--help",
        ]:
            self.run_probe(cmd, action, expected=action, code=23 if action == "repair" else 0)
        self.run_probe(cmd, "bogus", code=2)
        self.run_probe(cmd, "install", "--force", code=2)
        self.run_probe([self.cmd, "/d", "/c", "Install.cmd"], expected="install")

    def test_online_commands_are_forwarded_verbatim(self):
        for command in (
            [self.cmd, "/d", "/c", "Bridge.cmd"],
            [self.bash, "--noprofile", "--norc", "./bridge.sh"],
            [self.npx, "--yes", "--offline", "--package=" + str(self.tgz), pack_cli.NAME],
        ):
            with self.subTest(entry=command[0].name):
                self.run_probe(command, "online-update", expected="online-update")
                self.run_probe(command, "online-rollback", expected="online-rollback", code=23)
                self.run_probe(command, "online-update", "--force", code=2)

    def test_git_bash(self):
        command = [self.bash, "--noprofile", "--norc", "./bridge.sh"]
        self.run_probe(command, expected="--help")
        self.run_probe(command, "status", expected="status")
        self.run_probe(command, "repair", expected="repair", code=23)
        self.run_probe(command, "install", "--force", code=2)
        self.run_probe(command, "bogus", code=2)

    def test_npx_local_only(self):
        command = [self.npx, "--yes", "--offline", "--package=" + str(self.tgz), pack_cli.NAME]
        self.run_probe(command, expected="--help")
        self.run_probe(command, "status", expected="status")
        self.run_probe([self.npx, "--yes", "--offline", "../" + self.tgz.name], "status", expected="status")
        self.run_probe(command, "repair", expected="repair", code=23)
        self.run_probe(command, "install", "--force", code=2)
        self.run_probe(command, "bogus", code=2)

    def test_unmodified_package_loads_without_checkout(self):
        # npx does not change the caller's directory. This directory contains a
        # Bridge.cmd test double, so the genuine npm bin must use a distinct name.
        _, tgz = pack_cli.build(self.root, pack_cli.collect())
        result = subprocess.run(
            [self.npx, "--yes", "--offline", "--package=" + str(tgz), pack_cli.NAME],
            cwd=self.folder,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("PROBE:", result.stdout)
        self.assertIn(pack_cli.VERSION, result.stdout)
        for verb in (
            "install",
            "status",
            "update",
            "repair",
            "rollback",
            "uninstall",
            "rehearse",
            "online-update",
            "online-rollback",
        ):
            self.assertIn(verb, result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
