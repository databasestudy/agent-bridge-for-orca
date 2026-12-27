"""Manage an Orca Agent Bridge installation. Preview unless --apply was supplied."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts"))
import doctor  # noqa: E402

COORDINATOR = Path(".agents/skills/orca-codex-orchestrator")
STATE = Path(".orca-agent-bridge")
PATHS = {
    "coordinator": COORDINATOR,
    "plugin": Path(".gemini/config/plugins/orca-agent-bridge"),
    "worker": Path(".codex/skills/orca-worker"),
    "review": Path(".codex/skills/orca-review"),
    "runtime": Path(".codex/orca-agent-bridge"),
}
PLUGIN = (
    ".antigravity-plugin/plugin.json",
    "assets/logo.svg",
    "hooks.json",
    "hooks/dispatch_guard.py",
    "hooks/pre_tool_use.py",
    "skills/orca-codex-orchestrator/SKILL.md",
    "skills/orca-codex-orchestrator/references/dispatch.md",
    "skills/orca-codex-orchestrator/scripts/pick_codex_flags.py",
    "skills/orca-codex-orchestrator/scripts/bridge_rules.py",
)
PAYLOAD = {
    "coordinator": {
        p.removeprefix("skills/orca-codex-orchestrator/"): ROOT / p for p in PLUGIN if p.startswith("skills/")
    },
    "plugin": {p: ROOT / p for p in PLUGIN},
    "worker": {"SKILL.md": ROOT / "skills/orca-worker/SKILL.md"},
    "review": {"SKILL.md": ROOT / "skills/orca-review/SKILL.md"},
}


def checked(home, relative):
    """Never follow a directory junction out of the target profile."""
    current = home
    for part in relative.parts:
        current /= part
        try:
            node = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(node.st_mode) or getattr(node, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Refusing link or junction: {current}")
    return current


def inventory(folder, runtime):
    files = {}
    for path in folder.rglob("*"):
        rel = path.relative_to(folder)
        checked(folder, rel)
        if runtime and (
            rel.parts[0] in {"runtime", "logs", "compat-cache"}
            or rel.as_posix() in {"DEGRADED.txt", "policy.json", "observe.flag"}
        ):
            continue
        if path.is_file():
            files[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


PENDING = "Active or unfinished operation. Wait for exit, then preview with recover --home."


def verify_owner(lock, token):
    if doctor.safe(lock).is_file():
        with lock.open("rb") as stream:
            if stream.read(len(token) + 1) == token.encode("ascii"):
                return
    raise RuntimeError("Lost operation lock. " + PENDING)


@contextmanager
def operation_lock(lock, token):
    try:
        with lock.open("x", encoding="ascii") as stream:
            stream.write(token)
    except FileExistsError:
        raise ValueError(PENDING) from None
    try:
        yield
    finally:
        verify_owner(lock, token)
        lock.unlink()


def check_pending(home, *, owner=None, stage=None):
    lock = checked(home, STATE / "operation.lock")
    if owner:
        verify_owner(lock, owner)
    if (
        (not owner and lock.exists())
        or checked(home, STATE / "operation.json").exists()
        or any(doctor.stages(lock.parent, stage))
    ):
        raise ValueError(PENDING)
    return lock


def inspect(home, managed, selected):
    state = checked(home, STATE / "installed.json")
    if managed:
        if not state.is_file():
            raise ValueError("No managed installation found.")
        try:
            previous = doctor.manifest(state, PAYLOAD)
        except (ValueError, RecursionError):
            raise ValueError(
                "Invalid installed.json. Preserve all files, run doctor --home and compare with your backup."
            ) from None
        selected = previous["files"]
    elif state.exists():
        raise ValueError("This profile already has a managed installation.")
    targets = {}
    for name, path in PATHS.items():
        if name not in selected:
            continue
        dest = checked(home, path)
        if managed:
            if not dest.is_dir() or doctor.differences(dest, previous["files"][name], name == "runtime"):
                raise ValueError(f"Missing or modified files. Preserving all directories: {dest}")
        elif dest.exists():
            raise ValueError(f"Destination exists. Nothing will be overwritten: {dest}")
        targets[name] = dest
    return state, targets, previous if managed else None


def show_recovery(completed, pending):
    print("Preview only. Confirm no active operation and back up both locations first.")
    if pending:
        for line in [*reversed(completed), *pending]:
            print(line)
    else:
        print("All moves complete. Verify installation and archive before manual cleanup.")


def replacement_preview(home, record, token):
    archive = checked(home, STATE / "archive" / token)
    stage = checked(home, STATE / ("stage-" + token))
    live = checked(home, STATE / "installed.json")
    old = checked(archive, Path(live.name))
    new = checked(stage, Path(live.name))
    # The receipt moves last in each phase.
    old = old if old.exists() else live
    new = new if new.exists() else live
    outgoing = doctor.manifest(old, PAYLOAD)
    incoming = doctor.manifest(new, PAYLOAD)
    if (
        digest(old) != record.get("prior")
        or digest(new) != record.get("digest")
        or outgoing["files"].keys() != incoming["files"].keys()
    ):
        raise ValueError("Replacement receipts changed. Preserve all files.")
    mode = record.get("mode")
    if mode not in ("off", "observe"):
        raise ValueError("Invalid replacement policy.")
    verify_backup(home, record, incoming, mode)

    # Each component can only be in one of these three location pairs.
    phases = {(False, True, True): 0, (True, False, True): 1, (True, True, False): 2}
    moves = []
    for name in [n for n in PATHS if n in outgoing["files"]] + [live.name]:
        saved = checked(archive, Path(name))
        active = live if name == live.name else checked(home, PATHS[name])
        staged = checked(stage, Path(name))
        phase = phases.get((saved.exists(), active.exists(), staged.exists()))
        if phase is None:
            raise ValueError(f"Recovery conflict: {name}. Keep all locations.")
        if name != live.name:
            for path, doc in (
                (saved if phase else active, outgoing),
                (active if phase == 2 else staged, incoming),
            ):
                verify_move(path, name, doc["files"][name])
        if name == "runtime" and doctor.policy(active if phase == 2 else staged) != mode:
            raise ValueError("Replacement policy changed. Preserve all files.")
        moves.append((name, phase, active, saved, staged))

    completed, pending = [], []
    for label, step in (("archive", 1), ("deploy", 2)):
        for name, phase, active, saved, staged in moves:
            src, dest = (active, saved) if step == 1 else (staged, active)
            if phase < step:
                pending.append(f"Pending {label} {name}: {src}")
            elif pending:
                raise ValueError("Inconsistent replacement order. Preserve all files.")
            else:
                completed.append(f"Reverse {label} {name}: {dest} -> {src}")
    show_recovery(completed, pending)


def verify_backup(home, record, doc, mode="observe"):
    folder = checked(home, STATE / "backup" / record["token"])
    verify_copy(folder, doc, mode)
    if digest(doctor.safe(folder / "installed.json")) != record["digest"]:
        raise ValueError("Changed backup receipt. Preserve all files.")


def recovery_preview(home):
    """Reconstruct progress from both ends, even after termination between renames."""
    home = doctor.safe(home.absolute())
    journal = checked(home, STATE / "operation.json")
    if not journal.is_file():
        print("Check operation.lock and stage-* in", journal.parent)
        for stage in doctor.stages(journal.parent):
            if re.fullmatch("stage-[0-9a-f]{32}", stage.name):
                print("Staging:", stage.name)
        raise ValueError("No usable journal. Run doctor --home to check the installation.")
    record = doctor.metadata(journal)
    if not isinstance(record, dict) or record.get("action") not in (
        "install",
        "rollback",
        "upgrade",
        "restore",
    ):
        raise ValueError("Invalid operation record.")
    token = record.get("token")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("Invalid operation ID.")
    replacing = record["action"] in ("upgrade", "restore")
    fields = {"action", "token", "digest"}
    if replacing:
        fields.update(("prior", "mode"))
    if record.keys() != fields:
        raise ValueError("Invalid operation fields.")
    if replacing:
        return replacement_preview(home, record, token)
    rollback = record["action"] == "rollback"
    folder = checked(home, STATE / "archive" / token if rollback else STATE / ("stage-" + token))
    state = checked(home, STATE / "installed.json")
    other = checked(folder, Path(state.name))
    if state.exists() == other.exists():
        raise ValueError("Conflicting or missing receipts. Keep both locations.")
    receipt = state if state.exists() else other
    doc = doctor.manifest(receipt, PAYLOAD)
    if digest(receipt) != record["digest"]:
        raise ValueError("Receipt changed. Preserve all files.")
    if not rollback:
        verify_backup(home, record, doc)
    completed = []
    pending = []
    for name in [n for n in PATHS if n in doc["files"]] + [state.name]:
        live = checked(home, PATHS[name]) if name != state.name else state
        parked = checked(folder, Path(name))
        src, dest = (live, parked) if rollback else (parked, live)
        if src.exists() == dest.exists() or (pending and dest.exists()):
            raise ValueError(f"Recovery conflict: {name}. Keep both locations.")
        current = dest if dest.exists() else src
        if name != state.name:
            verify_move(current, name, doc["files"][name])
        if dest.exists():
            completed.append(f"Reverse {name}: {dest} -> {src}")
        else:
            pending.append(f"Pending {name}: {src}")
    show_recovery(completed, pending)


def verify_move(path, name, expected):
    doctor.safe(path)
    if name == "installed.json":
        changed = not path.is_file() or digest(path) != expected
    else:
        changed = doctor.differences(path, expected, name == "runtime")
    if changed:
        raise ValueError(f"Changed component: {name}. Preserve all files.")


@contextmanager
def transaction(state, record, current, incoming=None):
    """Restore completed moves if a later move fails. Never delete existing content."""
    moves = []
    journal = state.with_name("operation.json")
    lock = state.with_name("operation.lock")
    encoded = json.dumps(record).encode("ascii")
    if current:
        verify_move(state, state.name, record.get("prior", record["digest"]))
    verify_owner(lock, record["token"])
    with journal.open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())

    def verify_record():
        verify_owner(lock, record["token"])
        if doctor.safe(journal).is_file():
            with journal.open("rb") as stream:
                if stream.read(len(encoded) + 1) == encoded:
                    return
        raise ValueError("Operation record changed. Preserve all files and inspect recover --home.")

    verify_record()

    def move(src, dest, *, archive=False):
        name = dest.name if archive else src.name
        if name == state.name:
            expected = record.get("prior", record["digest"]) if archive else record["digest"]
        else:
            expected = (current if archive else incoming)["files"][name]
        doctor.safe(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        verify_move(src, name, expected)
        verify_record()
        if os.path.lexists(dest):
            raise FileExistsError(dest)
        src.rename(dest)
        moves.append((dest, src, name, expected))

    try:
        yield move
    except BaseException:
        try:
            for moved, original, name, expected in reversed(moves):
                verify_move(moved, name, expected)
                verify_record()
                doctor.safe(original)
                if os.path.lexists(original):
                    raise RuntimeError(f"Recovery conflict. Preserved files at {moved}")
                moved.rename(original)
        except (OSError, ValueError, RuntimeError):
            print("Reversal stopped. Preserve all files and preview with recover --home.", file=sys.stderr)
            raise
        verify_record()
        journal.unlink()
        raise
    verify_record()
    journal.unlink()


def materialize(stage, runtime, home, targets, layer, previous=None):
    for group, files in PAYLOAD.items():
        if group not in targets:
            continue
        for rel, src in files.items():
            dest = stage / group / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            if src.read_bytes() != dest.read_bytes():
                raise ValueError("Staged copy differs from source.")
    if runtime:
        sys.path.insert(0, str(ROOT / "scripts"))
        from build import build

        build(stage / "runtime", home=home)
    manifest = json.loads((ROOT / PLUGIN[0]).read_bytes())
    metadata = {
        "project": manifest["name"],
        "version": manifest["version"],
        "format": 1,
        "layer": layer or "bundle",
        "runtime": runtime,
        "files": {},
    }
    if previous:
        metadata["previous"] = previous
    for name in PATHS:
        if (stage / name).is_dir():
            metadata["files"][name] = inventory(stage / name, name == "runtime")
    (stage / "installed.json").write_text(json.dumps(metadata, indent=2), "utf8")
    return metadata


def verify_copy(folder, expected, mode="observe"):
    if doctor.manifest(doctor.safe(folder / "installed.json"), PAYLOAD) != expected:
        raise ValueError("Inventory verification failed.")
    for name, files in expected["files"].items():
        if doctor.differences(folder / name, files, name == "runtime"):
            raise ValueError("Payload verification failed.")
    if expected["runtime"] and doctor.metadata(doctor.safe(folder / "runtime/policy.json")) != {"mode": mode}:
        raise ValueError("Unexpected runtime mode.")


def plan(home, runtime, layer, mode="observe"):
    components = ["plugin", "skills"] if layer is None else [layer]
    if runtime:
        components.append("runtime")
    targets = {}
    if "plugin" in components:
        targets["plugin"] = PATHS["plugin"]
    if "skills" in components:
        if "plugin" not in components:
            targets["coordinator"] = COORDINATOR
        targets.update(worker=PATHS["worker"], review=PATHS["review"])
    if runtime:
        targets["runtime"] = PATHS["runtime"]
    print("Components:", ", ".join(targets))
    for path in targets.values():
        print("Install", home / path)
    print("Manifest:", home / STATE / "installed.json")
    print("Backup:", home / STATE / "backup", "| rollback archive:", home / STATE / "archive")
    print("Manual: verify skills in a new session.")
    if "plugin" in components:
        print("Manual: verify Antigravity plugin and Hook activation.")
    if runtime:
        print(f"Manual: preserve Orca command. Runtime starts in {mode}.")
    check_components(home, components)
    return targets, components


def check_components(home, components, stage=None):
    blocked = False
    for component in components:
        report = doctor.diagnose(home, component, PATHS, STATE, PAYLOAD, own_stage=stage)
        for item in report["checks"]:
            if stage is None or item["status"] == "BLOCKED":
                print(item["status"], item["id"], item["message"], item["advice"])
        blocked |= report["blocked"]
    if blocked:
        raise ValueError("Resolve doctor conflicts before installing.")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def upgrade_source(current):
    package = doctor.metadata(ROOT / PLUGIN[0])
    if not isinstance(package, dict) or package.get("name") != current["project"]:
        raise ValueError("Unexpected source package.")
    version = package.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", version):
        raise ValueError("Invalid source version.")
    if tuple(map(int, version.split("."))) < tuple(map(int, current["version"].split("."))):
        raise ValueError("Source is older. Use rollback to restore a previous installation.")
    print("Upgrade", current["version"], "->", version)
    files = {
        group: {name: digest(path) for name, path in PAYLOAD[group].items()}
        for group in current["files"]
        if group != "runtime"
    }
    # Runtime bindings and compiler output depend on the local host.
    if current["runtime"]:
        print("Rebuild the Windows runtime, including for same-version updates.")
    elif version == current["version"] and files == current["files"]:
        return None
    return version, files


def previous_release(home, current):
    link = current["previous"]
    folder = checked(home, STATE / "archive" / link["archive"])
    receipt = doctor.safe(folder / "installed.json")
    if not receipt.is_file() or digest(receipt) != link["digest"]:
        raise ValueError("Previous receipt missing or changed. Keep both installations.")
    previous = doctor.manifest(receipt, PAYLOAD)
    if previous["files"].keys() != current["files"].keys():
        raise ValueError("Previous installation has different components.")
    for name, files in previous["files"].items():
        if doctor.differences(folder / name, files, name == "runtime"):
            raise ValueError(f"Previous component changed: {name}")
    return folder, previous


def stage_previous(stage, folder, previous):
    # Restore static files only. The archive remains intact, including old logs and intents.
    for name, files in previous["files"].items():
        for relative in files:
            target = stage / name / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(doctor.safe(folder / name / relative), target)
    if previous["runtime"]:
        for name in ("runtime", "logs"):
            (stage / "runtime" / name).mkdir()
        (stage / "runtime/policy.json").write_text('{"mode":"observe"}\n', "ascii")
    shutil.copyfile(doctor.safe(folder / "installed.json"), stage / "installed.json")


def archive_installation(move, targets, state, archive):
    for name, dest in targets.items():
        move(dest, archive / name, archive=True)
    move(state, archive / state.name, archive=True)


@contextmanager
def staging(home, token):
    stage = checked(home, STATE / ("stage-" + token))
    stage.mkdir()
    try:
        yield stage
    except BaseException:
        if not (stage.parent / "operation.json").exists():
            failed = checked(home, STATE / "archive" / ("failed-" + token))
            failed.parent.mkdir(exist_ok=True)
            stage.rename(failed)
            print("Inspect failed installation:", failed, file=sys.stderr)
        raise
    stage.rmdir()


def replacement_mode(folders):
    modes = [doctor.policy(folder) for folder in folders]
    if any(mode not in ("off", "observe", "pilot", "enabled") for mode in modes):
        raise ValueError("Unknown runtime policy. Check policy.json before replacing files.")
    return "off" if "off" in modes else "observe"


def execute(home, action, runtime, apply, layer=None):
    home = doctor.safe(home.absolute())
    if not home.is_dir():
        raise ValueError("Select an existing user home or an empty test directory.")
    lock = check_pending(home)
    managed = action != "install"
    selected, components = ({}, []) if managed else plan(home, runtime, layer)
    archive_root = checked(home, STATE / "archive")
    if archive_root.exists() and not archive_root.is_dir():
        raise ValueError("Archive path is occupied.")
    state, targets, current = inspect(home, managed, selected)
    prior = digest(state) if managed else None
    if managed:
        print("Archive root", archive_root)
        for target in targets.values():
            print("Archive", target)
        print("Manual: stop active workers first. Keep the original Orca command and config.toml.")
    if action == "rollback" and "previous" in current:
        action = "restore"
        folder, previous_release_doc = previous_release(home, current)
        print("Restore", previous_release_doc["version"], "from", folder)
    policies = []
    mode = "observe"
    if action in ("upgrade", "restore"):
        runtime = current["runtime"]
        if runtime:
            policies.append(targets["runtime"])
            if action == "restore":
                policies.append(folder / "runtime")
            mode = replacement_mode(policies)
        layer = current.get("layer", "bundle")
        if layer == "bundle":
            layer = None
        selected, components = plan(home, runtime, layer, mode)
        if action == "upgrade":
            source = upgrade_source(current)
            if source is None:
                print("Already up to date. No changes.")
                return
    elif action == "rollback":
        print("No previous release. This will archive and remove the current installation.")
    if not apply:
        print("Preview only. Add --apply to perform these moves.")
        return

    def recheck(stage=None):
        check_pending(home, owner=token, stage=stage)
        if inspect(home, managed, selected) != (state, targets, current):
            raise ValueError("Installation changed during operation.")
        if replacement_mode(policies) != mode:
            raise ValueError("Runtime policy changed during operation.")

    state.parent.mkdir(exist_ok=True)
    token = uuid.uuid4().hex
    with operation_lock(lock, token):
        recheck()
        archive = checked(home, STATE / "archive" / token)
        if action in ("rollback", "uninstall"):
            archive.mkdir(parents=True)
            record = dict(action="rollback", token=token, digest=prior)
            with transaction(state, record, current) as move:
                archive_installation(move, targets, state, archive)
            print("Preserved in", archive)
            return
        with staging(home, token) as stage:
            previous = {"archive": token, "digest": prior} if managed else None
            if action == "restore":
                stage_previous(stage, folder, previous_release_doc)
                metadata = previous_release_doc
                if digest(stage / state.name) != current["previous"]["digest"]:
                    raise ValueError("Previous receipt changed.")
            else:
                metadata = materialize(stage, runtime, home, targets, layer, previous)
                if action == "upgrade":
                    version, files = source
                    if metadata["version"] != version or any(
                        metadata["files"].get(name) != expected for name, expected in files.items()
                    ):
                        raise ValueError("Source changed while preparing the upgrade.")
            if mode == "off":
                doctor.safe(stage / "runtime/policy.json").write_text('{"mode":"off"}\n', "ascii")
            verify_copy(stage, metadata, mode)
            record = dict(action=action, token=token, digest=digest(stage / state.name))
            backup = checked(home, STATE / "backup" / token)
            partial = checked(home, STATE / "archive" / ("partial-" + token))
            shutil.copytree(stage, partial, symlinks=True)
            verify_copy(partial, metadata, mode)
            verify_copy(stage, metadata, mode)
            if digest(partial / state.name) != record["digest"]:
                raise ValueError("Backup receipt changed.")
            doctor.safe(backup).parent.mkdir(exist_ok=True)
            if os.path.lexists(backup):
                raise FileExistsError(backup)
            partial.rename(backup)
            print("Verified backup", backup)
            check_components(home, components, stage)
            recheck(stage)
            if action == "restore":
                previous_release(home, current)
            if managed:
                record.update(prior=prior, mode=mode)
                archive.mkdir(parents=True)
            with transaction(state, record, current, metadata) as move:
                if managed:
                    archive_installation(move, targets, state, archive)
                for name, dest in targets.items():
                    move(stage / name, dest)
                move(stage / state.name, state)


class BridgeParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes rejected values, including pasted personal data.
        if "doctor" in sys.argv[1:]:
            message = "Invalid doctor arguments. Use doctor --help."
        super().error(message)


def main():
    parser = BridgeParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "action", choices=["install", "upgrade", "rollback", "uninstall", "doctor", "recover"]
    )
    parser.add_argument(
        "--home",
        type=Path,
        required=True,
        help="Existing profile directory. Use a disposable folder for tests.",
    )
    parser.add_argument("--with-runtime", action="store_true", help="Build the optional Windows launcher")
    layers = parser.add_mutually_exclusive_group()
    for layer in ("skills", "plugin"):
        layers.add_argument("--" + layer, action="store_const", dest="layer", const=layer)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true", help="Doctor only. Print a JSON report.")
    parser.add_argument("--component", choices=("skills", "plugin", "runtime"), help="Doctor only.")
    args = parser.parse_args()
    if args.layer and (args.action != "install" or args.with_runtime):
        parser.error("Choose --skills, --plugin or the complete --with-runtime installation.")
    if args.action == "doctor":
        if args.apply or args.with_runtime:
            parser.error("Doctor is read-only.")
        report = doctor.diagnose(args.home, args.component, PATHS, STATE, PAYLOAD)
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print("Orca Agent Bridge · 环境诊断")
            for item in report["checks"]:
                print(f"[{item['status']}] {item['message']}。{item['advice']}")
        return int(report["blocked"])
    if args.json or args.component:
        parser.error("--json and --component require doctor.")
    if args.action in ("upgrade", "rollback", "uninstall") and args.with_runtime:
        parser.error("This operation reads its component list from the installation record.")
    try:
        if args.action == "recover":
            if args.apply or args.with_runtime:
                parser.error("Recovery preview is read-only.")
            recovery_preview(args.home)
            return 0
        if args.action == "uninstall":
            print("Uninstall: archive managed files. Keep config.toml and other user files.")
            print("Manual: restore the original Orca command and disable the plugin before removal.")
        execute(args.home, args.action, args.with_runtime, args.apply, args.layer)
    except (OSError, RuntimeError, KeyError, ValueError) as exc:
        print("Stopped:", str(exc) or "Invalid metadata or path.", file=sys.stderr)
        if args.action == "recover":
            print(
                "Keep all files. Confirm no active process, back up all locations and compare "
                "operation.json, installed.json, backup and archive manually.",
                file=sys.stderr,
            )
        if getattr(exc, "winerror", None) in (32, 33):
            print("Close the file and check doctor --home before retrying.", file=sys.stderr)
        elif isinstance(exc, OSError):
            print("Check storage and permissions, then run doctor --home before retrying.", file=sys.stderr)
        if isinstance(exc, OSError) and args.action != "recover":
            print("If an operation is unfinished, preview with recover --home.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
