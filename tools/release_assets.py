"""Rebuild a Windows release kit offline. Never installs, extracts received assets or publishes."""

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(1, str(ROOT / "maintenance"))
import pack_cli as pack  # noqa: E402
import public_source as source  # noqa: E402
from ci_suite import complete  # noqa: E402
from public_source import core, pin, require  # noqa: E402
from verify_ci import INTEGRATION, OFFLINE  # noqa: E402

MANIFEST = "release-manifest.json"
SUMMARY = "verification-summary.json"
REPOSITORY = "databasestudy/agent-bridge-for-orca"


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def portable(folder, payload):
    """Keep the TGZ's exact validated payload under a single versioned directory."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, content in sorted(payload.items()):
            member = zipfile.ZipInfo(folder + "/" + name)
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, content)
    return stream.getvalue()


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate-field")
    return result


def passed(value):
    return type(value.get("exit_code")) is int and value["exit_code"] == 0


def read_profile(folder, profile, expected):
    """Read only the two raw verification receipts. No arbitrary messages enter the summary."""
    path = core.safe(folder.absolute() / (profile + ".json"))
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 65536, "report-file")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    require(len(raw) == info.st_size, "report-file")
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    require(
        type(doc["schema"]) is int
        and doc["schema"] == 1
        and doc["profile"] == profile
        and doc["source_sha256"] == expected
        and passed(doc),
        "report",
    )
    checks = doc["checks"]
    require(set(checks) == {*OFFLINE, *INTEGRATION, "live"}, "checks")
    require(checks["live"] == dict(status="not_run", exit_code=None, reason="requires_authorization"), "live")
    integration = profile == "integration"
    for name in INTEGRATION if integration else OFFLINE:
        require(checks[name]["status"] == "passed" and passed(checks[name]), "failed-check")
    for name in OFFLINE if integration else INTEGRATION:
        require(checks[name] == dict(status="not_run", exit_code=None, reason="not_selected"), "scope")
    tests = checks["windows" if integration else "base"]["tests"]
    require(
        set(tests)
        == {"run", "passed", "package_passed", "failures", "skipped", "errors", "expected_failures"}
        and all(type(n) is int and n >= 0 for n in tests.values())
        and complete(tests),
        "tests",
    )
    if integration:
        require(
            doc["platform"]["system"] == "Windows"
            and doc["platform"]["machine"].lower() in ("amd64", "x86_64")
            and 0 < tests["package_passed"] <= tests["passed"],
            "integration",
        )
        for key, count in [("plugin_source", 3), ("plugin_installed", 1)]:
            item = checks[key]
            require(
                type(item["skills"]) is int
                and type(item["hooks"]) is int
                and (item["skills"], item["hooks"]) == (count, 1),
                "plugin",
            )
    else:
        require(tests["package_passed"] == 0, "package-scope")
    return dict(passed=tests["passed"], package_passed=tests["package_passed"], report_sha256=pin(raw))


def bind_commit(commit, files):
    """Allow binding only to an exact, fully reviewed public Git tree, never a private superset."""
    require(re.fullmatch("[a-f0-9]{40}", commit) is not None and (ROOT / ".git").exists(), "commit")

    def read_git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "--no-replace-objects", "-C", str(ROOT), *args],
            env={
                **os.environ,
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ALLOW_PROTOCOL": "",
            },
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )

    require(read_git("rev-parse", "HEAD").decode().strip() == commit, "head")
    tree = read_git("ls-tree", "-rz", "--full-tree", commit).split(b"\0")
    expected = []
    for name, data in files.items():
        oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        expected.append(f"100644 blob {oid}\t{name}".encode())
    require(tree[-1] == b"" and sorted(tree[:-1]) == sorted(expected), "git-tree")
    return commit


def bundle(args):
    files, scope = source.collect()
    require(args.source_sha256 == scope["source_sha256"], "source-pin")
    payload = pack.collect()
    for name in pack.LOCAL:
        require(payload[name] == files["maintenance/" + name], "payload")
    require(payload["LICENSE"] == files["LICENSE"], "license")
    require(
        payload[core.ARCHIVE]
        == source.render(
            {
                n[len(source.FROZEN) : -4]: v
                for n, v in files.items()
                if n.startswith(source.FROZEN) and n.endswith(".txt")
            }
        ),
        "compat",
    )
    require(payload["profile_gate.py"] == files[pack.candidate.GATE], "gate")
    if "online_gate.py" in payload:
        require(payload["online_gate.py"] == files["maintenance/online_gate.py"], "route")
    plugin = json.loads(files[".antigravity-plugin/plugin.json"])
    require(
        plugin["name"] == pack.NAME and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", plugin["version"]), "plugin"
    )
    life = pack.lifecycle
    version = life.CLI_VERSION
    components = dict(cli=version, base=life.RELEASE, route=life.ROUTE_VERSION, plugin=plugin["version"])
    stem = f"{pack.NAME}-{version}"
    folder = stem + "-win-x64"
    tgz = pack.archive(payload)
    assets = {
        folder + ".zip": portable(folder, payload),
        f"{stem}-{pin(tgz)[:12]}.tgz": tgz,
        source.ZIP: source.render(files),
        core.ARCHIVE: source.render(
            {n: files[n] for n in source.manifest(core.MANIFEST, core.REVIEWED_LIST_SHA256)}
        ),
    }
    require(pin(payload[core.ARCHIVE]) != pin(assets[core.ARCHIVE]), "archive-scope")
    profiles = {}
    if args.reports is not None:
        profiles = {k: read_profile(args.reports, k, args.source_sha256) for k in ("offline", "integration")}
    require(args.commit is None or profiles, "missing-reports")
    commit = bind_commit(args.commit, files) if args.commit is not None else None
    summary = dict(
        schema=1,
        source_sha256=args.source_sha256,
        profiles=profiles,
        live="not_run",
        checks=dict(portable_files=len(payload), public_files=len(files), core_files=scope["core_files"]),
        excluded=["deployment", "host_session", "publication", "network_download"],
    )
    assets[SUMMARY] = encode(summary)
    manifest = dict(
        schema=1,
        repository=REPOSITORY,
        product=pack.NAME,
        release=version,
        tag="v" + version,
        stage="candidate",
        commit=commit,
        source_sha256=args.source_sha256,
        components=components,
        platform="windows-x64",
        defaultPolicy="observe",
        automaticUpdate=False,
        requirements={
            "python": "3.12",
            "launcher": "py.exe",
            "node": ">=18",
            "compiler": ".NET Framework 4.x",
        },
        compatibility={
            "managed_from": ["1.0.0", "1.0.1", "1.1.0"],
            "base_update": "interactive-downtime",
            "cli_only": "side-by-side",
            "route_patch": "online_gate.py" in payload,
            "rollback": "preserve-original-package-and-transaction",
        },
        assets={n: dict(bytes=len(v), sha256=pin(v)) for n, v in assets.items()},
    )
    assets[MANIFEST] = encode(manifest)
    assets[pack.SUMS] = pack.checksums(assets)
    require(source.collect()[1] == scope, "source-changed")
    return assets


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("build", "verify"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--reports", type=Path, help="Directory with offline.json and integration.json")
    parser.add_argument("--commit", help="Full Git HEAD identifier of the reviewed public checkout")
    args = parser.parse_args()
    try:
        require(".." not in args.directory.parts, "destination")
        folder = core.safe(args.directory.absolute())
        assets = bundle(args)
        if args.action == "build":
            source.export(folder, assets)
        source.verify(folder, assets)
    except (
        core.Blocked,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        print(
            json.dumps(
                dict(status="blocked", reason=str(exc) if isinstance(exc, core.Blocked) else "invalid-input")
            )
        )
        return 1
    print(
        json.dumps(
            dict(
                status="ok",
                action=args.action,
                source_sha256=args.source_sha256,
                manifest_sha256=pin(assets[MANIFEST]),
                assets=len(assets),
            )
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
