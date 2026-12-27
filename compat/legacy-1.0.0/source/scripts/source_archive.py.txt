"""Build or verify a local source archive. Does not install software or publish files."""

import argparse
import hashlib
import io
import json
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MANIFEST = "scripts/source-files.txt"
# Pin names, not contents. Review the list separately when files enter or leave the distribution.
REVIEWED_LIST_SHA256 = "51e91212e26e9d51f7d6d7b32e9bb00b16fbf5c19c59d920764e1f6c22e36485"
ARCHIVE = "orca-agent-bridge-source.zip"
REQUIRED = {
    MANIFEST,
    "scripts/source_archive.py",
    "README.md",
    "LICENSE",
    "bridge.py",
    ".antigravity-plugin/plugin.json",
    "hooks.json",
    "skills/orca-codex-orchestrator/SKILL.md",
    "skills/orca-worker/SKILL.md",
    "skills/orca-review/SKILL.md",
}


class Blocked(Exception):
    """A fixed error code without local paths or input content."""


SPECIAL = REQUIRED | {
    ".gitattributes",
    ".gitignore",
    ".github/workflows/ci.yml",
    ".github/ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "assets/logo.svg",
    "ruff.toml",
    "benchmarks/example.json",
    "benchmarks/controls.example.json",
    "benchmarks/preflight.example.json",
    "benchmarks/preflight.meter.example.json",
    "examples/config.example.toml",
    "runtime/local-worker.config.toml",
}
PUBLIC = re.compile(
    r"(?:docs|benchmarks|hooks|runtime|scripts|skills|tests)/(?:[\w-]+/)*[\w-]+(?:\.[\w-]+)*\.(?:md|py|cs)",
    re.ASCII,
)
DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\.|$)", re.IGNORECASE)
PRIVATE = re.compile(
    rb"(?i)(?:[a-z]:[\\/]+users[\\/]|/(?:users|home)/[^/ \r\n]+/|gh[pousr]_[a-z0-9]{20,}|github_pat_[a-z0-9_]{12,}"
    rb"|sk-[a-z0-9_-]{20,}|AIza[a-z0-9_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|(?:password|api[_-]?key|access[_-]?token|client[_-]?secret)[\"']?\s*[:=]\s*[\"']?[a-z0-9/+_-]{8,}"
    rb"|authorization:\s*bearer\s+\S+)"
)


def allowed(name):
    return name in SPECIAL or (
        PUBLIC.fullmatch(name)
        and name != "docs/candidate-0.2.md"
        and not any(DEVICE.match(part) for part in name.split("/"))
    )


def safe(path):
    # The builder may read an incomplete tree. Do not import modules from it.
    if not path.is_absolute() or ".." in path.parts or path.anchor.startswith(("//", "\\\\")):
        raise ValueError("Nonlocal path")
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):
            raise ValueError("Nonlocal drive")
    for node in (*reversed(path.parents), path):
        try:
            info = node.lstat()
        except FileNotFoundError:
            break
        if (
            stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("Link in path")
        if node != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("Not a directory")
    return path


def read_file(name):
    path = safe(ROOT / name)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Blocked("source")
    limit = 2 * 1024 * 1024
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit or b"\x00" in data or PRIVATE.search(data):
        raise Blocked("manifest" if name == MANIFEST else "content")
    try:
        data.decode("utf8")
    except UnicodeError:
        raise Blocked("content") from None
    return data


def source():
    manifest = read_file(MANIFEST)
    names = manifest.decode("utf8").splitlines()
    if (
        hashlib.sha256(manifest).hexdigest() != REVIEWED_LIST_SHA256
        or not REQUIRED.issubset(names)
        or names != sorted(names)
        or len({p.casefold() for p in names}) != len(names)
        or not all(allowed(p) for p in names)
    ):
        raise Blocked("manifest")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in names:
            data = manifest if name == MANIFEST else read_file(name)
            info = zipfile.ZipInfo("orca-agent-bridge/" + name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return len(names), buf.getvalue()


def publish_local(folder, files):
    try:
        dest = safe(folder.absolute())
        if dest.exists():
            raise Blocked("destination")
        # Keep partial writes outside the requested directory. Never replace a prior build.
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix="bridge-build-") as tmp:
            stage = Path(tmp) / "output"
            stage.mkdir()
            for name, data in files.items():
                with (stage / name).open("xb") as handle:
                    handle.write(data)
            stage.rename(dest)
    except (OSError, ValueError):
        raise Blocked("destination") from None


def verify_local(folder, files):
    for name, data in files.items():
        reason = "archive" if name == ARCHIVE else "checksum"
        try:
            path = safe(folder.absolute() / name)
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(data):
                raise Blocked(reason)
            # Compare against a rebuild without opening or extracting the received ZIP.
            with path.open("rb") as handle:
                if handle.read(len(data) + 1) != data:
                    raise Blocked(reason)
        except (OSError, ValueError):
            raise Blocked(reason) from None


def run(args):
    count, payload = source()
    digest = hashlib.sha256(payload).hexdigest()
    checksum = f"{digest}  {ARCHIVE}\n".encode("ascii")
    files = {ARCHIVE: payload, ARCHIVE + ".sha256": checksum}
    if args.action == "build":
        publish_local(args.folder, files)
    verify_local(args.folder, files)
    return {"status": "built" if args.action == "build" else "verified", "files": count, "sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        result = run(args)
    except (Blocked, OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, Blocked) else "source"
        result = {"status": "blocked", "reason": reason}
    print(json.dumps(result))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
