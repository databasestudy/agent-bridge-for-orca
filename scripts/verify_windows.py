"""Run the complete local Windows checks. No real dispatch, model request or host edit."""

import json
import os
import subprocess as sp
import sys
import tempfile
import time
import unittest
from pathlib import Path

from build import build, load_module

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests/windows"


def verify(folder, *, run_tests=None):
    os.environ["BRIDGE_TEST_ROOT"] = str(folder)
    sys.path.insert(0, str(TESTS))
    from fixtures import PROFILE, STAGE, compile_cs, read

    # A disposable configuration with inert local commands, no accounts or remote plugins.
    config = PROFILE / ".codex/config.toml"
    config.parent.mkdir(parents=True)
    offline = (
        "check_for_update_on_startup = false\n[analytics]\nenabled = false\n"
        "[features]\nremote_plugin = false\nplugins = false\n"
    )
    servers = "".join(
        f"[mcp_servers.{s}]\ncommand = {json.dumps(sys.executable)}\n"
        'args = ["-I", "-S", "-B", "-c", "pass"]\nenabled = true\n'
        for s in ("MCP_DOCKER", "node_repl")
    )
    config.write_text(offline + servers, "utf8")
    build(STAGE, home=PROFILE)
    compile_cs(folder / "orca.exe", TESTS / "OrcaFixture.cs")
    binding = read(STAGE / "binding.json")
    if read(STAGE / "policy.json") != {"mode": "observe"}:
        raise RuntimeError("Unsafe default policy.")
    compat = load_module(STAGE, "compat")
    gate = load_module(STAGE, "profile_gate")
    cli, native = Path(binding["orca"]), Path(binding["codex"])
    env = compat.isolated_env(folder / "version", native)
    version = sp.check_output([cli, "--version"], cwd=folder, env=env, timeout=4).decode().strip()
    compat.CACHE.mkdir()
    for selected in ([], binding["servers"]):
        opts = gate.flags(STAGE / "local-worker.config.toml", selected)
        evidence = compat.probe(cli, native, version, opts, selected, gate.PLUGINS, time.monotonic() + 10)
        print(
            f"Local CLI contract OK. Orca {evidence['orca']}, Codex {evidence['codex']}, "
            f"{len(selected)} optional MCP servers.",
            flush=True,
        )
    suite = unittest.defaultTestLoader.discover(str(TESTS))
    if run_tests is not None:
        return run_tests(suite, {"orca": evidence["orca"], "codex": evidence["codex"]})
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() and result.testsRun else 1


if __name__ == "__main__":
    if not __debug__ or sys.platform != "win32":
        raise SystemExit("Use Windows with Python 3.11+ and assertion checks enabled.")
    with tempfile.TemporaryDirectory(prefix="bridge test ") as tmp:
        # Windows TEMP can use an 8.3 alias. Match the canonical forms reported
        # by the CLI and .NET before comparing paths or compiling a binding.
        raise SystemExit(verify(Path(tmp).resolve()))
