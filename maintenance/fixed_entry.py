"""Build an offline, single-destination launcher for an isolated staging folder."""

import _winapi
import hashlib
import os
import subprocess
import tempfile
import uuid
from contextlib import ExitStack
from pathlib import Path

import inventory as inv
import personal

NAME = "launcher-v2.exe"
CS = Path(__file__).resolve().with_name("FixedEntry.cs")
ERROR = "固定入口或绑定目标核验失败。请保持停用并核查恢复记录。"


def _env(temp):
    return {
        "SYSTEMROOT": os.environ["SYSTEMROOT"],
        "WINDIR": os.environ["WINDIR"],
        "TMP": str(temp),
        "TEMP": str(temp),
    }


def _digest(path):
    return hashlib.sha256(inv.read_plain(path)).hexdigest()


def _policy(target):
    data = inv.read_plain(target.with_name("policy.json"))
    if personal.strict(data) != {"mode": "observe"}:
        raise ValueError(ERROR)
    return hashlib.sha256(data).hexdigest()


def build(folder, target):
    """Produce just the bound entry. Return its SHA256 for the encrypted transaction record."""
    try:
        inv.ident(folder.parent)
        if (
            target.name != NAME
            or target.parent.name != "orca-agent-bridge"
            or target.parent.parent.name != ".codex"
            or folder.is_relative_to(target.parent)
            or os.path.lexists(folder)
        ):
            raise ValueError(ERROR)
        pin, policy = _digest(target), _policy(target)
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory(dir=folder.parent) as scratch:
            root = Path(scratch)
            source = root / "Entry.cs"
            source.write_bytes(inv.read_plain(CS))
            binding = root / "Binding.cs"
            binding.write_text(
                f'static class Binding {{ public const string Pin = "{pin}", Policy = "{policy}"; }}',
                "ascii",
            )
            subprocess.run(
                [compiler, "/nologo", "/codepage:65001", "/optimize+", "/out:" + NAME, source, binding],
                env=_env(root),
                cwd=root,
                timeout=30,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            result = _digest(root / NAME)
            if _digest(target) != pin or _policy(target) != policy:
                raise ValueError(ERROR)
            folder.mkdir()
            (root / NAME).rename(folder / NAME)
            return result
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        raise ValueError(ERROR) from None


def verify(folder, target, expected):
    """Never run an untrusted entry or the installed runtime as part of a probe."""
    try:
        if (
            folder.name != "worker-launcher"
            or folder.parent.name != ".codex"
            or target != folder.parent / "orca-agent-bridge" / NAME
        ):
            raise ValueError(ERROR)
        pin, policy = _digest(target), _policy(target)
        entry = folder / NAME
        # No writes or deletions while the verified image is loaded.
        inv.ident(folder)
        with ExitStack() as locks:
            for path in reversed(entry.parents[:-1]):
                handle = _winapi.CreateFile(str(path), 0, 3, 0, 3, 0x02200000, 0)
                locks.callback(_winapi.CloseHandle, handle)
            handle = _winapi.CreateFile(str(entry), 0x80000000, 1, 0, 3, 0x00200000, 0)
            locks.callback(_winapi.CloseHandle, handle)
            if inv.tree(folder) != {NAME: expected}:
                raise ValueError(ERROR)
            nonce = uuid.uuid4().hex
            result = subprocess.run(
                [entry],
                env=dict(_env(folder), ORCA_BRIDGE_ENTRY_PROBE=nonce),
                cwd=folder,
                timeout=8,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if result.stderr or result.stdout != (nonce + ":" + pin + ":" + policy).encode("ascii"):
                raise ValueError(ERROR)
        if inv.tree(folder) != {NAME: expected} or _digest(target) != pin or _policy(target) != policy:
            raise ValueError(ERROR)
    except (OSError, subprocess.SubprocessError, TypeError, ValueError):
        raise ValueError(ERROR) from None
