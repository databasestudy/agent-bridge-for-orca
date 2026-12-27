"""Read-only waiting. Only positive evidence of occupancy may be retried."""

import time

import occupancy

POLL_SECONDS = 1
QUIET_SECONDS = 5
MIN_SAMPLES = 3


def wait_until_idle(check, probe, notify, *, on_busy=None):
    """The caller owns cancellation, authorization, deadline and the single subsequent install."""
    start = None
    samples = 0
    last = None
    previous_detail = None
    while True:
        check()
        detail = None
        try:
            probe()
        except occupancy.Busy as exc:
            start = None
            samples = 0
            event = "busy"
            detail = str(exc)
        else:
            now = time.monotonic()
            if start is None:
                start = now
            samples += 1
            event = "ready" if samples >= MIN_SAMPLES and now - start >= QUIET_SECONDS else "quiet"
        check()
        if event != last:
            notify(event)
            last = event
        if detail is not None and detail != previous_detail and on_busy is not None:
            on_busy(detail)
        previous_detail = detail
        if event == "ready":
            check()
            return
        time.sleep(POLL_SECONDS)
