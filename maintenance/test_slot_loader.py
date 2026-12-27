"""Windows-only version routing in disposable roots, without a host process."""

import _winapi
import base64
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import slot_loader as loader  # noqa: E402
import vault  # noqa: E402

ROOT = HERE.parent
GATE = ROOT / "runtime/profile_gate.py"
LOADER = HERE / "slot_loader.py"
BASE = {"version": "1.1.0", "sha256": ""}
PAYLOAD = b"""from pathlib import Path
import sys
assert __name__ == '__main__'
Path(__file__).with_name('selected-' + sys.argv[1]).write_text('hot', 'ascii')
print('local')
"""


class SlotLoader(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="slot loader "))).resolve()
        self.runtime = self.root / "fixed"
        (self.runtime / "runtime").mkdir(parents=True)
        (self.runtime / "logs").mkdir()
        self.folder = self.runtime / "runtime/online-v1"
        self.pointer = self.folder / "active.dpapi"
        self.gate = self.runtime / "profile_gate.py"
        source = GATE.read_bytes()
        footer = b'if __name__ == "__main__":\n    run()\n'
        self.assertTrue(source.endswith(footer))
        source = source.removesuffix(footer) + LOADER.read_bytes()
        self.gate.write_bytes(source)
        self.anchor = hashlib.sha256(source).hexdigest()
        shutil.copyfile(
            ROOT / "skills/orca-codex-orchestrator/scripts/bridge_rules.py", self.runtime / "bridge_rules.py"
        )
        (self.runtime / "binding.json").write_bytes(b"{}")
        (self.runtime / "policy.json").write_bytes(b'{"mode":"observe"}')
        self.sid = str(uuid.uuid4())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCA_", "CODEX_"))}
        self.env.update(
            USERPROFILE=str(self.root),
            ORCA_AGENT_SESSION_ID=self.sid,
            ORCA_STRUCTURED_SESSION="1",
            ORCA_TERMINAL_HANDLE="structworker_" + str(uuid.uuid4()),
        )

    def publish(self, raw=PAYLOAD):
        digest = hashlib.sha256(raw).hexdigest()
        release = {"version": "1.1.1", "sha256": digest}
        folder = self.folder / "versions" / digest
        folder.mkdir(parents=True)
        self.payload = folder / "profile_gate.py"
        self.payload.write_bytes(raw)
        self.state = {"schema": 1, "anchor": self.anchor, "active": release, "history": [BASE]}
        self.pointer.write_bytes(vault.dpapi(json.dumps(self.state).encode(), True))
        return release

    def invoke(self, sid, action="decide", structured=True):
        env = dict(self.env, ORCA_AGENT_SESSION_ID=sid, ORCA_STRUCTURED_SESSION=str(int(structured)))
        args = [action]
        if action == "decide":
            args.append("synthetic")
        elif action == "hook":
            env.pop("ORCA_TERMINAL_HANDLE")
        return subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", self.gate, *args],
            env=env,
            input=b"{}",
            capture_output=True,
            timeout=8,
            check=True,
        ).stdout.strip()

    def test_packed_gate_runs_verified_bytes_only_for_new_session(self):
        self.assertEqual(self.invoke(self.sid), b"full")
        self.assertTrue(list((self.runtime / "logs").glob("route-*.jsonl")))
        self.publish()
        signal = self.runtime / "selected-decide"
        self.assertEqual(self.invoke(self.sid), b"full")
        self.assertFalse(signal.exists())
        other = str(uuid.uuid4())
        self.assertEqual(self.invoke(other), b"full")
        self.assertEqual(signal.read_bytes(), b"hot")
        signal.unlink()
        self.assertEqual(self.invoke(self.sid, "hook"), b"{}")
        hook = self.runtime / "selected-hook"
        self.assertEqual(hook.read_bytes(), b"hot")
        hook.unlink()
        self.pointer.unlink()
        self.assertEqual(self.invoke(self.sid, "hook"), b"{}")
        self.assertFalse(hook.exists())
        self.assertEqual(self.invoke(str(uuid.uuid4())), b"full")
        self.assertFalse(signal.exists())
        self.assertEqual(self.invoke(other), b"full")
        self.assertEqual(signal.read_bytes(), b"hot")

    def test_state_is_read_only_and_anchored(self):
        self.assertEqual(loader.slot_base(), BASE)
        base = {"schema": 1, "anchor": self.anchor, "active": BASE, "history": []}
        self.assertEqual(loader.slot_state(self.runtime), base)
        self.assertEqual(loader.slot_select(self.runtime, None), BASE)
        self.assertIsNone(loader.slot_bytes(self.runtime, BASE))
        self.assertFalse(self.folder.exists())
        hot = self.publish()
        self.pointer.write_bytes(loader.slot_pack(self.state))
        self.assertEqual(loader.slot_state(self.runtime), self.state)
        self.assertEqual(loader.slot_select(self.runtime, None), hot)
        self.assertFalse((self.folder / "sessions").exists())
        self.assertEqual(loader.slot_bytes(self.runtime, hot), PAYLOAD)
        self.gate.write_bytes(self.gate.read_bytes() + b"\n")
        with self.assertRaises(ValueError):
            loader.slot_state(self.runtime)

    def test_bad_pointer_shape_and_version_order(self):
        hot = self.publish()
        value = json.dumps(self.state).encode()
        for blob in (value, b"corrupt", vault.dpapi(b'{"schema":1,' + value[1:], True)):
            self.pointer.write_bytes(blob)
            with self.assertRaises(ValueError):
                loader.slot_state(self.runtime)
        for change in (
            {"schema": True},
            {"schema": 2},
            {"history": []},
            {"history": [BASE, hot]},
            {"history": [BASE, dict(hot, version="1.1.2")]},
            {"extra": "path"},
            {"active": dict(hot, sha256="")},
            {"active": dict(hot, sha256="A" * 64)},
            {"active": dict(hot, version="1.1.0")},
            {"active": dict(hot, version="1.01.1")},
            {"active": dict(hot, version="1.1")},
            {"active": dict(hot, version="1.1.1-dev")},
            {"active": dict(hot, version="1.0.9")},
            {"active": dict(hot, path="other")},
        ):
            with self.subTest(change=change):
                state = dict(self.state, **change)
                with self.assertRaises(ValueError):
                    loader.slot_pack(state)
                self.pointer.write_bytes(vault.dpapi(json.dumps(state).encode(), True))
                with self.assertRaises(ValueError):
                    loader.slot_state(self.runtime)

    def test_bad_session_cannot_fall_back_or_be_transferred(self):
        self.publish()
        loader.slot_select(self.runtime, self.sid)
        folder = self.folder / "sessions"
        (binding,) = folder.glob("*.dpapi")
        raw = binding.read_bytes()
        self.assertNotIn(self.sid, binding.name)
        self.assertNotIn(self.sid.encode(), vault.dpapi(raw, False))
        other = str(uuid.uuid4())
        copy = folder / (hashlib.sha256(other.encode()).hexdigest() + ".dpapi")
        copy.write_bytes(raw)
        with self.assertRaises(ValueError):
            loader.slot_select(self.runtime, other)
        for corrupt in (b"bad", self.pointer.read_bytes()):
            binding.write_bytes(corrupt)
            with self.assertRaises(ValueError):
                loader.slot_select(self.runtime, self.sid)
            self.assertEqual(binding.read_bytes(), corrupt)
        self.pointer.write_bytes(raw)
        with self.assertRaises(ValueError):
            loader.slot_state(self.runtime)

    def test_tamper_and_limits_do_not_execute(self):
        release = self.publish()
        for corrupt in (PAYLOAD + b"\n", b"Z" * 2097153):
            self.payload.write_bytes(corrupt)
            with self.assertRaises(ValueError):
                loader.slot_bytes(self.runtime, release)
            self.assertEqual(self.invoke(self.sid), b"full")
            self.assertEqual(self.invoke(self.sid, "hook"), b"{}")
            self.assertFalse(list((self.folder / "sessions").glob("*.dpapi")))
        self.payload.write_bytes(PAYLOAD)
        self.pointer.write_bytes(b"Z" * 262145)
        self.assertEqual(self.invoke(self.sid), b"full")
        self.assertFalse(list(self.runtime.glob("selected-*")))

    def test_failed_session_publication_is_recoverable(self):
        release = self.publish()
        with patch.object(Path, "rename", side_effect=PermissionError("simulated sharing violation")):
            with self.assertRaises(PermissionError):
                loader.slot_select(self.runtime, self.sid)
        self.assertEqual(list((self.folder / "sessions").iterdir()), [])
        self.assertEqual(loader.slot_select(self.runtime, self.sid), release)

    def test_atomic_pointer_replacement_just_before_open(self):
        self.publish()
        base = {"schema": 1, "anchor": self.anchor, "active": BASE, "history": []}
        replacement = self.folder / "prepared"
        replacement.write_bytes(loader.slot_pack(base))
        original = Path.open

        def replace_on_open(path, *args, **kwargs):
            if path == self.pointer and replacement.exists():
                replacement.replace(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", replace_on_open):
            self.assertEqual(loader.slot_state(self.runtime), base)
        self.assertFalse(replacement.exists())

    def test_exit_and_exception_still_have_one_observe_response(self):
        self.publish(
            b"import sys\nprint('local')\n"
            b"if sys.argv[1] == 'hook': raise SystemExit(8)\n"
            b"raise RuntimeError('synthetic')\n"
        )
        self.assertEqual(self.invoke(self.sid), b"full")
        self.assertEqual(self.invoke(self.sid, "hook"), b"{}")

    def test_an_extra_data_stream_prevents_loading(self):
        hot = self.publish()
        Path(str(self.payload) + ":unexpected").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            loader.slot_bytes(self.runtime, hot)

    def test_hard_links_and_junctions_blocked(self):
        hot = self.publish()
        loader.slot_select(self.runtime, self.sid)
        (binding,) = (self.folder / "sessions").glob("*.dpapi")
        for item, call in (
            (self.pointer, lambda: loader.slot_state(self.runtime)),
            (self.payload, lambda: loader.slot_bytes(self.runtime, hot)),
            (binding, lambda: loader.slot_select(self.runtime, self.sid)),
        ):
            link = self.root / "alias"
            link.hardlink_to(item)
            with self.assertRaises(ValueError):
                call()
            link.unlink()
        for folder, call in (
            (self.payload.parent, lambda: loader.slot_bytes(self.runtime, hot)),
            (binding.parent, lambda: loader.slot_select(self.runtime, self.sid)),
            (self.folder, lambda: loader.slot_state(self.runtime)),
        ):
            moved = self.root / "elsewhere"
            folder.rename(moved)
            _winapi.CreateJunction(str(moved), str(folder))
            try:
                with self.assertRaises(ValueError):
                    call()
            finally:
                folder.rmdir()
                moved.rename(folder)

    def test_policy_and_native_resolution_are_fixed(self):
        self.publish()
        self.assertEqual(self.invoke(self.sid, structured=False), b"full")
        (self.runtime / "compat.py").write_bytes(b"def installed_native(inputs): return 'fixture-native'\n")
        self.assertEqual(base64.b64decode(self.invoke(self.sid, "resolve")), b"fixture-native")
        for policy in (b'{"mode":"enabled"}', b'{"mode":"off","mode":"observe"}'):
            (self.runtime / "policy.json").write_bytes(policy)
            self.assertEqual(self.invoke(self.sid), b"full")
            self.assertEqual(self.invoke(self.sid, "hook"), b"{}")
        self.assertFalse(list(self.runtime.glob("selected-*")))
        self.assertFalse((self.folder / "sessions").exists())

    def test_execution_uses_verified_bytes_even_if_disk_changes(self):
        self.publish()
        read = loader._slot_read
        reads = []

        def swap(path, *args):
            data = read(path, *args)
            if path == self.payload:
                reads.append(path)
                self.payload.write_bytes(PAYLOAD.replace(b"'hot'", b"'replaced'"))
            return data

        stdout = io.StringIO()
        with (
            patch.object(loader, "_slot_read", side_effect=swap),
            patch.object(loader, "__file__", str(self.gate)),
            patch.object(sys, "argv", [str(self.gate), "decide", "synthetic"]),
            patch.dict(os.environ, self.env, clear=True),
            contextlib.redirect_stdout(stdout),
        ):
            loader.slot_entry()
        self.assertEqual(stdout.getvalue().strip(), "full")
        self.assertEqual(reads, [self.payload])
        self.assertEqual((self.runtime / "selected-decide").read_bytes(), b"hot")

    def test_concurrent_windows_session_uses_one_durable_choice(self):
        hot = self.publish()
        source = (
            "import sys, pathlib; sys.path.insert(0,sys.argv[1]); import slot_loader as s; "
            "print(s.slot_select(pathlib.Path(sys.argv[2]),sys.argv[3])['version'])"
        )

        def select(_):
            return subprocess.check_output(
                [sys.executable, "-I", "-S", "-B", "-c", source, str(HERE), str(self.runtime), self.sid],
                env=self.env,
                timeout=8,
                text=True,
            ).strip()

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            first = list(pool.map(select, range(8)))
            self.pointer.unlink()
            after = list(pool.map(select, range(4)))
        self.assertEqual(first + after, [hot["version"]] * 12)
        self.assertEqual(len(list((self.folder / "sessions").iterdir())), 1)
        self.assertEqual(loader.slot_select(self.runtime, str(uuid.uuid4())), BASE)
