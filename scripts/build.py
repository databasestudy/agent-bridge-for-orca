"""Local Windows build with no downloads or changes to the host configuration."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "runtime"
COMPILER = "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def orca_locations(program_files):
    override = os.getenv("ORCA_CLI_COMMAND")
    if override:
        return (Path(override),)
    return (
        Path.home() / "AppData/Local/Programs/orca/resources/bin/orca.exe",
        program_files / "Orca/resources/bin/orca.exe",
    )


def load_module(folder, name):
    spec = importlib.util.spec_from_file_location(name, folder / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inputs(home):
    if sys.platform != "win32" or sys.version_info < (3, 11):
        raise RuntimeError("The launcher requires Windows and Python 3.11 or later.")
    compat = load_module(SOURCE, "compat")
    gate = load_module(SOURCE, "profile_gate")
    try:
        roots = list(dict.fromkeys(compat.npm_roots(Path.home() / "codex.exe")))
        packages = [
            p
            for p in roots
            if (p / "bin/codex.js").is_file()
            and compat.read(p / "package.json").get("name") == "@openai/codex"
        ]
        if not packages:
            raise RuntimeError("Cannot locate the registered npm installation of @openai/codex.")
        native = compat.installed_native({"codex": str(packages[0] / "bin/codex.exe")})
        package = next((p for p in packages if native.is_relative_to(p)), packages[0])
        program_files = Path(os.environ["ProgramFiles"])
        orca = next((p for p in orca_locations(program_files) if p.is_file()), None)
        if orca is None:
            raise RuntimeError("Run inside Orca or provide the absolute path in ORCA_CLI_COMMAND.")
        orca = compat.host_cli({"orca": str(orca)}, {"ORCA_CLI_COMMAND": str(orca)})
        paths = {
            "Codex": native,
            "Node": program_files / "nodejs/node.exe",
            "CliJs": package / "bin/codex.js",
            "Python": Path(sys.executable),
            "Orca": orca,
        }
        for key, path in paths.items():
            if not compat.local_path(path).is_file():
                raise RuntimeError(f"Missing local build input: {key}")
        servers = compat.configured_servers(gate.SERVERS, home)
    except compat.Problem as exc:
        raise RuntimeError(str(exc)) from exc
    flags = gate.flags(SOURCE / "local-worker.config.toml", servers)
    if not flags:
        raise RuntimeError("Unexpected local tool profile.")
    return paths, flags, servers


def build(out, *, home, where=None):
    """Compile into a new staging area. Only the test suite supplies a substitute executable."""
    paths, flags, servers = inputs(home)
    if where is not None:
        paths["Codex"] = where
    csc = Path(os.environ["WINDIR"]) / COMPILER
    if not csc.is_file():
        raise RuntimeError("Missing .NET Framework 4.x C# compiler.")
    out.mkdir(parents=True, exist_ok=True)

    def literal(val):
        return '@"' + str(val).replace('"', '""') + '"'

    bindings = ["internal static class Binding {"]
    for key, value in paths.items():
        bindings.append(f"  public const string {key}={literal(value)};")
    bindings += ["  public static readonly string[] Flags={" + ",".join(map(literal, flags)) + "};", "}"]
    with tempfile.TemporaryDirectory() as temp:
        cs = Path(temp) / "Binding.cs"
        cs.write_text("\n".join(bindings), "utf-8-sig")

        def compile_cs(output, *args):
            try:
                subprocess.run(
                    [csc, "/nologo", "/codepage:65001", "/optimize+", "/out:" + str(out / output), *args],
                    check=True,
                    cwd=temp,
                    timeout=30,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except subprocess.SubprocessError as exc:
                raise RuntimeError(f"Compilation failed: {output}") from exc

        compile_cs("launcher-v2.exe", "/target:exe", SOURCE / "Launcher.cs", cs)
        if where is None:
            compile_cs(
                "notify.exe",
                "/target:winexe",
                "/r:System.Drawing.dll",
                "/r:System.Windows.Forms.dll",
                SOURCE / "Notify.cs",
            )
    binding = {k.lower(): str(paths[k]) for k in ("Orca", "Codex", "Python")}
    binding["servers"] = servers
    (out / "binding.json").write_text(json.dumps(binding, indent=2), "ascii")
    (out / "policy.json").write_text('{"mode":"observe"}\n', "ascii")
    for item in ("profile_gate.py", "compat.py", "local-worker.config.toml"):
        shutil.copyfile(SOURCE / item, out / item)
    shutil.copyfile(
        SOURCE.parent / "skills/orca-codex-orchestrator/scripts/bridge_rules.py", out / "bridge_rules.py"
    )
    for item in ("runtime", "logs"):
        (out / item).mkdir(exist_ok=True)
    return out / "launcher-v2.exe"
