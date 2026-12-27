"""Count native observation pairs offline. A Hook observation is never a bill."""

from preflight_ledger import LIMITS, TOKENS, number, valid_usage


def codex(event, issues):
    request = event["request_id"]
    attempt = event["attempt_number"]
    if not isinstance(request, str) or not request.strip() or not number(attempt) or not 1 <= attempt < 2**32:
        raise ValueError("Invalid native request key")
    if attempt != 1:
        issues.add("attempt")
    key = (request, attempt)
    name = event["hook_event_name"]
    if name == "PreModelRequest":
        return key, False, None
    if name != "PostModelRequest":
        raise ValueError("Unknown event")
    if event["status"] != "completed" or event.get("error") is not None:
        issues.add("settlement")
    usage = event.get("token_usage")
    if not isinstance(usage, dict) or not usage.keys() >= set(TOKENS) or not valid_usage(usage):
        issues.add("metering")
        usage = None
    return key, True, usage


PIN = {
    "codex": {"session_id", "thread_id", "turn_id", "model"},
    "antigravity": {"conversationId", "modelName"},
}


def antigravity(event, expected, issues):
    num, steps = event["invocationNum"], event["initialNumSteps"]
    name = event["hookEventName"]
    if not number(num) or not number(steps) or name not in ("PreInvocation", "PostInvocation"):
        raise ValueError("Invalid invocation")
    post = name == "PostInvocation"
    if not post and num != expected:
        issues.add("attempt")
    # PostInvocation has no per-request usage or provider settlement.
    issues.add("metering")
    return num, post, None


def observe(data):
    if not isinstance(data, dict) or data.keys() != {"side", "pin", "events"}:
        raise ValueError("Invalid hook trace")
    side, events = data["side"], data["events"]
    if side not in PIN or not isinstance(events, list) or not events:
        raise ValueError("Invalid native evidence")
    pin = data["pin"]
    if (
        not isinstance(pin, dict)
        or pin.keys() != PIN[side]
        or not all(isinstance(value, str) and value.strip() for value in pin.values())
    ):
        raise ValueError("Invalid pin")
    issues, seen, ended, responses = set(), set(), set(), set()
    active = {}
    totals = dict.fromkeys(TOKENS, 0)
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid hook")
        if side == "codex":
            key, post, usage = codex(event, issues)
            kind = event["kind"]
            if kind not in ("sampling", "background_compaction", "foreground_compaction"):
                raise ValueError("Unsupported sampling kind")
        else:
            key, post, usage = antigravity(event, len(seen), issues)
            kind = event["initialNumSteps"]
        seen.add(key)
        if (
            side == "codex"
            and (event.get("agent_type") is not None or event.get("agent_id") is not None)
            or any(event.get(k) != v for k, v in pin.items())
        ) or (
            side == "antigravity"
            and event.get("rootConversationId", pin["conversationId"]) != pin["conversationId"]
        ):
            issues.add("identity")
            continue
        if not post:
            if active or key in ended:
                issues.add("metering")
            active[key] = kind
            continue
        if key not in active:
            issues.add("metering")
            continue
        if kind != active[key]:
            issues.add("identity")
            continue
        if side == "codex" and event["status"] not in ("completed", "failed", "cancelled"):
            continue
        if side == "codex" and event["status"] == "completed":
            response = event.get("response_id")
            if not isinstance(response, str) or not response.strip() or response in responses:
                issues.add("metering")
            responses.add(response)
        del active[key]
        ended.add(key)
        if usage is not None:
            for field in TOKENS:
                totals[field] += usage[field]
    if len(seen) > LIMITS[side]:
        issues.add("limit")
    outstanding = (seen - ended) | active.keys()
    if outstanding:
        issues.add("settlement")
    return dict(
        observed=len(seen),
        in_flight=len(outstanding),
        usage=None if issues & {"metering", "identity"} or seen != ended else totals,
    ), issues
