"""Check a single Codex skills/list result from stdin. Never start a host or authorize dispatch."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_candidate import Parser, doctor  # noqa: E402
from report import unique_keys  # noqa: E402

WORKERS = {"orca-review", "orca-worker"}


def verify(result, home, cwd, phase):
    (entry,) = result["data"]
    if not doctor.safe(home).is_dir() or not doctor.safe(cwd).is_dir() or Path(entry["cwd"]) != cwd:
        return "evidence"
    if entry["errors"] != [] or not isinstance(entry["skills"], list) or not entry["skills"]:
        return "evidence"
    root = home / ".codex/skills"
    expected = WORKERS if phase == "candidate" else set()
    found = set()
    names = set()
    paths = set()
    for skill in entry["skills"]:
        name, path = skill["name"], Path(skill["path"])
        if not isinstance(name, str) or not name.strip():
            return "evidence"
        if skill["enabled"] is not True or name.casefold() in names or path in paths:
            return "source"
        names.add(name.casefold())
        paths.add(path)
        if skill["scope"] == "system":
            if (
                name.casefold() in WORKERS | {"orca-codex-orchestrator"}
                or path.parent.parent != root / ".system"
            ):
                return "source"
        elif skill["scope"] == "user" and name in expected and path == root / name / "SKILL.md":
            found.add(name)
        else:
            return "source"
        if path.name != "SKILL.md" or not doctor.safe(path).is_file() or path.stat().st_nlink != 1:
            return "source"
    return None if found == expected else "source"


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--home", type=Path, required=True, action="append")
    parser.add_argument("--cwd", type=Path, required=True, action="append")
    parser.add_argument("--phase", choices=("blank", "candidate"), required=True, action="append")
    args = parser.parse_args()
    if any(len(values) != 1 for values in vars(args).values()):
        parser.error("Repeated argument")
    try:
        result = json.load(sys.stdin.buffer, object_pairs_hook=unique_keys)
        reason = verify(result, args.home[0], args.cwd[0], args.phase[0])
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        reason = "evidence"
    report = dict(
        schema=1, sources="blocked" if reason else "verified", activation="unverified", dispatch_allowed=False
    )
    if reason:
        report["reason"] = reason
    print(json.dumps(report))
    return int(bool(reason))


if __name__ == "__main__":
    raise SystemExit(main())
