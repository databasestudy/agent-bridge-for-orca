"""Review and reproduce a local source tree. No Git history, network or host access."""

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import stat
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import source_archive as core  # noqa: E402
from verify_ci import PUBLIC_LIST, PUBLIC_PIN  # noqa: E402

MAINT_LIST = "tools/maintenance-files.txt"
MAINT_PIN = "8086492d6029c6d356a4fd085ba6812b5f3f6471868b3a5e33900e5c54ffb4ae"
FROZEN = "compat/legacy-1.0.0/source/"
COMPAT_ZIP = "422cbab4b90ccc937b2fa745853db116abacdeecfe7f46890f73e33eca8c0361"
# Reject accidental restoration of the old review, even under a different public name.
PRIVATE_HISTORY = "03cad416f254c912608786d3b3d0e5ff34f718d5df46464de96bdfb2801fa526"
ZIP = "orca-agent-bridge-public-source.zip"
LOCAL = re.compile(
    rb"(?i)(?:\b[a-z]:[\\/]+(?!fixture[\\/]|windows[\\/]|program files[\\/]|other[\\/]|test[\\/])[\w.-]+[\\/]"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|(?:xox[baprs]-|glpat-|npm_)[a-z0-9-]{24,}"
    rb"|9f3a6b5[0-9a-f]{33}"
    rb"|https?://[^/\s:@]+:[^/\s@]+@)"
)


def require(ok, reason):
    if not ok:
        raise core.Blocked(reason)


def pin(data):
    return hashlib.sha256(data).hexdigest()


def manifest(name, expected):
    data = core.read_file(name)
    require(pin(data) == expected, "manifest")
    names = data.decode("ascii").splitlines()
    require(names == sorted(names) and len({n.casefold() for n in names}) == len(names), "manifest")
    for n in names:
        require(
            all(
                re.fullmatch(r"[\w.-]+", part, re.ASCII)
                and not part.endswith(".")
                and not core.DEVICE.match(part)
                for part in n.split("/")
            ),
            "path",
        )
    return set(names)


def digest(files, names):
    result = hashlib.sha256()
    for name in sorted(names):
        result.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    return result.hexdigest()


def render(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo("orca-agent-bridge/" + name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return stream.getvalue()


def check_links(files, names):
    count = 0
    for name in sorted(names):
        if not name.endswith(".md"):
            continue
        for link in re.findall(r"\]\(([^() \n]+)\)", files[name].decode("utf8")):
            path, _, anchor = unquote(link).partition("#")
            if path.startswith(("https://", "http://")):
                continue
            dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            require(dest in names or any(n.startswith(dest + "/") for n in names), "link")
            if anchor and dest in names and dest.endswith(".md"):
                page = files[dest].decode("utf8")
                anchors = set(re.findall(r'<a (?:id|name)="(.*?)"', page))
                anchors.update(
                    re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")
                    for heading in re.findall(r"^#+ (.+)$", page, re.MULTILINE)
                )
                require(anchor in anchors, "anchor")
            count += 1
    return count


def collect():
    public = manifest(PUBLIC_LIST, PUBLIC_PIN)
    main = manifest(core.MANIFEST, core.REVIEWED_LIST_SHA256)
    maintenance = manifest(MAINT_LIST, MAINT_PIN)
    require(core.REQUIRED <= main <= public and all(map(core.allowed, main)), "core")
    require(maintenance == {n for n in public if n.startswith("maintenance/")}, "maintenance")
    require({n for n in public if n.startswith(".github/workflows/")} == {".github/workflows/ci.yml"}, "ci")
    files = {}
    for name in sorted(public):
        data = core.read_file(name)
        scan = data
        if name == "maintenance/test_occupancy.py":
            scan = data.replace(b"Q:" + rb"\WindowsApps\OpenAI.", b"fixture-")
        require(
            b"\r" not in data and not LOCAL.search(scan) and pin(data) != PRIVATE_HISTORY,
            "private-or-line-ending",
        )
        files[name] = data
    # The archived workflow and source files are text data. Never import or run them.
    original = {
        n[len(FROZEN) : -4]: d for n, d in files.items() if n.startswith(FROZEN) and n.endswith(".txt")
    }
    require(pin(render(original)) == COMPAT_ZIP, "legacy")
    return files, {
        "files": len(files),
        "source_sha256": digest(files, public),
        "core_files": len(main),
        "core_sha256": digest(files, main),
        "maintenance_files": len(maintenance),
        "maintenance_sha256": digest(files, maintenance),
        "legacy_files": len(original),
        "legacy_zip_sha256": COMPAT_ZIP,
        "links": check_links(files, public),
        "core_links": check_links(files, main),
    }


def export(folder, files):
    target = core.safe(folder.absolute())
    require(not os.path.lexists(target), "destination")
    with tempfile.TemporaryDirectory(prefix="source-", dir=target.parent) as tmp:
        stage = Path(tmp) / "tree"
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        verify(stage, files)
        require(not os.path.lexists(target), "destination")
        stage.rename(target)


def verify(folder, files):
    folder = core.safe(folder.absolute())
    require(folder.is_dir(), "destination")
    expected = set(files)
    parents = {p.as_posix() for n in expected for p in Path(n).parents if p != Path(".")}
    pending = [folder]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(folder).as_posix()
            node = core.safe(path).lstat()
            if stat.S_ISDIR(node.st_mode):
                require(name in parents, "unexpected")
                pending.append(path)
            else:
                require(name in expected and stat.S_ISREG(node.st_mode) and node.st_nlink == 1, "unexpected")
                require(node.st_size == len(files[name]) and path.read_bytes() == files[name], "mismatch")
                expected.remove(name)
    require(not expected, "missing")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("check", "export", "verify", "archive", "verify-archive"))
    parser.add_argument("folder", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.action == "check") != (args.folder is None):
        parser.error("Only check takes no folder.")
    try:
        files, report = collect()
        if args.action in ("archive", "verify-archive"):
            data = render(files)
            report["archive_sha256"] = pin(data)
            files = {ZIP: data, ZIP + ".sha256": f"{pin(data)}  {ZIP}\n".encode("ascii")}
        if args.action in ("export", "archive"):
            export(args.folder, files)
        if args.folder is not None:
            verify(args.folder, files)
    except (core.Blocked, OSError, ValueError) as exc:
        print(
            json.dumps({"status": "blocked", "reason": str(exc) if isinstance(exc, core.Blocked) else "io"})
        )
        return 1
    print(json.dumps({"status": "ok", **report}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
