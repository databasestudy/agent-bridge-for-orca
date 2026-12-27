"""Read-only file checks for an isolated Windows benchmark. Never start a host or dispatch."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bridge  # noqa: E402

doctor = bridge.doctor


def verify(home, backup_id, pin):
    reason = "installation"
    try:
        report = doctor.diagnose(home, None, bridge.PATHS, bridge.STATE, bridge.PAYLOAD)
        if report["blocked"] or report["installation"] != "managed":
            return reason
        state = home / bridge.STATE
        receipt = doctor.safe(state / "installed.json")
        reason = "manifest"
        doc = doctor.manifest(receipt, bridge.PAYLOAD)
        if not doc["runtime"] or doc.get("layer") != "bundle" or bridge.digest(receipt) != pin:
            return reason
        reason = "policy"
        runtime = home / bridge.PATHS["runtime"]
        if doctor.metadata(doctor.safe(runtime / "policy.json")) != {"mode": "observe"}:
            return reason
        if doctor.safe(runtime / "DEGRADED.txt").exists():
            return reason
        reason = "backup"
        folder = doctor.safe(state / "backup" / backup_id)
        bridge.verify_copy(folder, doc)
        if bridge.digest(doctor.safe(folder / "installed.json")) != pin:
            return reason
        reason = "source"
        if doc["version"] != doctor.metadata(doctor.safe(ROOT / bridge.PLUGIN[0]))["version"]:
            return reason
        # Executables and bindings are built on the target. Verify them against the pinned receipt only.
        copied = {
            name: ROOT / "runtime" / name
            for name in ("profile_gate.py", "compat.py", "local-worker.config.toml")
        }
        copied["bridge_rules.py"] = bridge.PAYLOAD["coordinator"]["scripts/bridge_rules.py"]
        for group, files in doc["files"].items():
            sources = copied if group == "runtime" else bridge.PAYLOAD[group]
            if any(bridge.digest(doctor.safe(path)) != files[name] for name, path in sources.items()):
                return reason
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return reason
    return None


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"schema": 1, "error": "invalid_arguments"}))
        raise SystemExit(2)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--home", type=Path, required=True, action="append")
    parser.add_argument("--backup-id", required=True, action="append")
    parser.add_argument("--manifest-sha256", required=True, action="append")
    args = parser.parse_args()
    if any(len(values) != 1 for values in vars(args).values()):
        parser.error("Repeated argument")
    home, backup_id, pin = args.home[0], args.backup_id[0], args.manifest_sha256[0]
    if not home.is_absolute() or ".." in home.parts or home.anchor.startswith(("//", "\\\\")):
        parser.error("Expected an absolute local path")
    if not re.fullmatch("[a-f0-9]{32}", backup_id) or not re.fullmatch("[a-fA-F0-9]{64}", pin):
        parser.error("Invalid backup ID or SHA-256")
    reason = verify(home, backup_id, pin.lower())
    result = dict(
        schema=1, files="blocked" if reason else "verified", activation="unverified", dispatch_allowed=False
    )
    if reason:
        result["reason"] = reason
    print(json.dumps(result))
    return int(bool(reason))


if __name__ == "__main__":
    raise SystemExit(main())
