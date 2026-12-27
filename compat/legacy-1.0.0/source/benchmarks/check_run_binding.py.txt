"""Check local Orca coordinator and Run evidence from stdin without starting any agent."""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from report import unique_keys  # noqa: E402

RUN_VIEWS = ("created", "current", "show")
VIEWS = ("status", "worktree", "agent", *RUN_VIEWS)
IDENTIFIERS = ("runtimeId", "worktreeId", "runId", "orcaSessionId")


def reject_constant(value):
    raise ValueError("Invalid JSON number")


def identifier(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def check_host(evidence, pin):
    status = evidence["status"]["result"]
    runtime = status["runtime"]
    if (
        runtime["runtimeId"] != pin["runtimeId"]
        or status["target"]["kind"] != "local"
        or status["app"]["running"] is not True
        or runtime["state"] != "ready"
        or runtime["reachable"] is not True
        or status["graph"]["state"] != "ready"
    ):
        return "runtime"

    # status uses the address form, agent show returns the bare session ID.
    caller = status["caller"]
    session = pin["orcaSessionId"].removeprefix("orca_session_id:")
    agent = evidence["agent"]["result"]
    places = agent["places"]
    if (
        caller["live"] is not True
        or caller["orcaSessionId"] != pin["orcaSessionId"]
        or agent["orcaSessionId"] != session
        or agent["kind"] != "chat"
        or not isinstance(places, list)
        or len(places) != 1
        or places[0]["orcaSessionId"] != session
        or places[0]["kind"] != "chat"
        or places[0]["agent"] != "antigravity"
    ):
        return "coordinator"
    tree = evidence["worktree"]["result"]["worktree"]
    if (
        tree["hostId"] != "local"
        or tree["environment"]["id"] != "local"
        or tree["isArchived"] is not False
        or places[0]["hostId"] != "local"
        or tree["id"] != pin["worktreeId"]
        or places[0]["worktreeId"] != pin["worktreeId"]
    ):
        return "workspace"

    return None


def verify(evidence):
    current = evidence["current"]
    if current["ok"] is True and current["result"]["run"] is None:
        return "unbound"
    if set(evidence) != {"expected", *VIEWS}:
        return "evidence"
    pin = evidence["expected"]
    if set(pin) != set(IDENTIFIERS) or not all(identifier(pin[key]) for key in IDENTIFIERS):
        return "evidence"
    if not re.fullmatch(r"orca_session_id:[^:\s]+", pin["orcaSessionId"]):
        return "evidence"
    seen = set()
    for name in VIEWS:
        reply = evidence[name]
        if not identifier(reply["id"]) or reply["id"] in seen:
            return "evidence"
        seen.add(reply["id"])
        if (
            reply["ok"] is not True
            or reply.get("error") is not None
            or reply["_meta"]["runtimeId"] != pin["runtimeId"]
        ):
            return "runtime"
    reason = check_host(evidence, pin)
    if reason:
        return reason

    # A new native chat has no terminal handle. Public Run rows omit the session ID.
    for name in RUN_VIEWS:
        run = evidence[name]["result"]["run"]
        if (
            run["id"] == "run_legacy_local"
            or run["id"] != pin["runId"]
            or run["coordinator_handle"] is not None
            or type(run["consumer_generation"]) is not int
            or run["consumer_generation"] != 1
            or type(run["legacy"]) is not int
            or run["legacy"] != 0
        ):
            return "run"
    return None


def main():
    try:
        if len(sys.argv) != 1:
            raise ValueError("Unexpected arguments")
        reason = verify(
            json.load(sys.stdin.buffer, object_pairs_hook=unique_keys, parse_constant=reject_constant)
        )
    except (KeyError, TypeError, ValueError, RecursionError, OSError):
        reason = "evidence"
    report = dict(
        schema=1,
        binding="blocked" if reason else "consistent",
        activation="unverified",
        dispatch_allowed=False,
        model_requests_allowed=0,
    )
    if reason:
        report["reason"] = reason
    print(json.dumps(report))
    return int(bool(reason))


if __name__ == "__main__":
    raise SystemExit(main())
