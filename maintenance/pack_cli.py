"""Build a deterministic, local-only npm archive and a matching portable directory."""

import ast
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parent / "scripts"))
import candidate  # noqa: E402
import lifecycle  # noqa: E402
import source_archive  # noqa: E402

NAME = "orca-agent-bridge"
VERSION = lifecycle.CLI_VERSION
# Never glob the working tree. npm's implicit README and LICENSE selection is
# deliberately bypassed as well. Review every addition in both lists.
MODULES = """
    ancestry authorization candidate chain cli drills dynamic_config engine failed_stage
    fixed_entry fixture health inventory lease lifecycle notice occupancy online personal
    slot_loader timed_lab vault wait_exit wizard
""".split()
LOCAL = {
    *(name + ".py" for name in MODULES),
    "Bridge.cmd",
    "FixedEntry.cs",
    "Install.cmd",
    "Rehearse.cmd",
    "README.md",
    "FIELD_GUIDE.md",
    "bridge.js",
    "bridge.sh",
    "package.json",
}
SUMS = "SHA256SUMS.txt"
ALLOWED = LOCAL | {"LICENSE", SUMS, candidate.ARCHIVE, "profile_gate.py"}


def allowed():
    if candidate.ROUTE_SHA != candidate.GATE_SHA:
        return ALLOWED | {"online_gate.py"}
    return ALLOWED


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checksums(files):
    return "".join(f"{sha(files[k])}  {k}\n" for k in sorted(files) if k != SUMS).encode("ascii")


def validate(files):
    tool = lifecycle.version(VERSION)
    route = lifecycle.version(lifecycle.ROUTE_VERSION)
    base = lifecycle.version(lifecycle.RELEASE)
    if not base <= route <= tool or (route > base) != (candidate.ROUTE_SHA != candidate.GATE_SHA):
        raise ValueError("基础、路由和工具版本与随包内容不一致。")
    if set(files) != allowed() or not all(files.values()):
        raise ValueError("包内文件不符合白名单。")
    versions = {
        "RELEASE": lifecycle.RELEASE,
        "ROUTE_VERSION": lifecycle.ROUTE_VERSION,
        "CLI_VERSION": VERSION,
    }
    for node in ast.parse(files["lifecycle.py"]).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in {"RELEASE", "ROUTE_VERSION", "CLI_VERSION"}:
                if versions.pop(name, None) != ast.literal_eval(node.value):
                    raise ValueError("包内组件版本声明不一致。")
    if versions:
        raise ValueError("包内缺少组件版本。")
    for name, data in files.items():
        if name == candidate.ARCHIVE:
            continue
        if len(data) > 2 * 1024 * 1024 or b"\0" in data or source_archive.PRIVATE.search(data):
            raise ValueError("文本含疑似私人信息或格式错误，已停止打包。")
        data.decode("utf8")
    meta = json.loads(files["package.json"])
    payload = sorted(allowed() - {"package.json", "LICENSE"})
    if (
        not isinstance(meta, dict)
        or set(meta)
        != {"name", "version", "description", "private", "os", "cpu", "license", "engines", "bin", "files"}
        or meta["name"] != NAME
        or meta["version"] != VERSION
        or meta["private"] is not True
        or meta["license"] != "MIT"
        or meta["os"] != ["win32"]
        or meta["cpu"] != ["x64"]
        or meta["engines"] != {"node": ">=18"}
        or meta["bin"] != {NAME: "bridge.js"}
        or sorted(meta["files"]) != payload
    ):
        raise ValueError("npm 清单与独立维护包不一致。")
    if (
        sha(files[candidate.ARCHIVE]) != candidate.ZIP
        or sha(files.get("online_gate.py", files["profile_gate.py"])) != candidate.ROUTE_SHA
        or files[SUMS] != checksums(files)
    ):
        raise ValueError("候选归档或分发文件摘要有误。")
    candidate.assemble_boot(files["profile_gate.py"], files["slot_loader.py"])


def read(path):
    return candidate._plain(path, False).read_bytes()


def collect():
    # Match the repository's LF checkout even on worktrees with old CRLF copies.
    files = {name: read(HERE / name).replace(b"\r\n", b"\n") for name in LOCAL}
    files["profile_gate.py"] = candidate.gate_bytes()
    if candidate.ROUTE_SHA != candidate.GATE_SHA:
        files["online_gate.py"] = candidate.route_bytes()
    files["LICENSE"] = read(HERE.parent / "LICENSE")
    files[candidate.ARCHIVE] = candidate.archive_bytes()
    files[SUMS] = checksums(files)
    validate(files)
    return files


def archive(files):
    validate(files)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(mode="w", fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
            for name, data in sorted(files.items()):
                info = tarfile.TarInfo("package/" + name)
                info.size = len(data)
                info.mode = 0o755 if name in ("bridge.js", "bridge.sh") else 0o644
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def build(root, files):
    candidate._plain(root)
    blob = archive(files)
    stem = f"{NAME}-{VERSION}-{sha(blob)[:12]}"
    folder, tgz = root / stem, root / (stem + ".tgz")
    if os.path.lexists(folder):
        candidate._plain(folder)
        if {p.name for p in folder.iterdir()} != allowed() or any(
            read(folder / k) != v for k, v in files.items()
        ):
            raise ValueError("同名便携目录含额外文件或已有变化，不覆盖。")
    if os.path.lexists(tgz) and read(tgz) != blob:
        raise ValueError("同名包内容已变化，不覆盖。")
    # Windows rename fails when the target already exists.
    with tempfile.TemporaryDirectory(dir=root, prefix="pack-") as tmp:
        if not os.path.lexists(folder):
            stage = Path(tmp) / stem
            stage.mkdir()
            for key, data in files.items():
                (stage / key).write_bytes(data)
            stage.rename(folder)
        if not os.path.lexists(tgz):
            pending = Path(tmp) / tgz.name
            pending.write_bytes(blob)
            pending.rename(tgz)
    candidate._plain(folder)
    if (
        read(tgz) != blob
        or {p.name for p in folder.iterdir()} != allowed()
        or any(read(folder / k) != v for k, v in files.items())
    ):
        raise ValueError("打包后复核未通过。")
    return folder, tgz


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("打包程序不接受额外路径或参数。")
    payload = collect()
    output = HERE.parent / "dist"
    output.mkdir(exist_ok=True)
    directory, package = build(output, payload)
    print(f"dist/{directory.name}/  共 {len(payload)} 项")
    print("dist/" + package.name)
    print("SHA-256", sha(read(package)))
