"""Keeps the engine's machine alive and runs the collector once a day.

    python -m informant.scheduler

The run time is INFORMANT_COLLECT_UTC (default 22:30 UTC, after the US close).
On start-up it runs straight away if the last run is more than 20 hours old,
so a first deploy or a restart after an outage catches up without waiting.
"""

from __future__ import annotations

import os
import time
import traceback
from datetime import datetime, time as clock, timedelta, timezone

from . import collect
from .store import data_dir

DEFAULT_RUN_AT = "22:30"
STALE_AFTER = timedelta(hours=20)
HEARTBEAT = 3600  # seconds between "still alive" lines in the log


def parse_run_at(text: str) -> clock:
    hour, minute = text.strip().split(":")
    return clock(int(hour), int(minute), tzinfo=timezone.utc)


def next_run(now: datetime, run_at: clock) -> datetime:
    """The next moment the daily run is due, strictly after `now`."""
    today = datetime.combine(now.date(), run_at)
    return today if today > now else today + timedelta(days=1)


def last_started(root) -> datetime | None:
    runs = collect.recent_runs(root, count=1)
    return datetime.fromisoformat(runs[-1]["started"]) if runs else None


def is_due(last: datetime | None, now: datetime) -> bool:
    return last is None or now - last > STALE_AFTER


def run_once() -> None:
    try:
        collect.main([])
    except Exception:  # the scheduler must outlive a bad run
        traceback.print_exc()


def main() -> None:
    run_at = parse_run_at(os.environ.get("INFORMANT_COLLECT_UTC", DEFAULT_RUN_AT))
    root = data_dir()
    print(f"scheduler: started, daily run at {run_at.strftime('%H:%M')} UTC, data in {root}", flush=True)
    if is_due(last_started(root), datetime.now(timezone.utc)):
        print("scheduler: last run is missing or stale, running now", flush=True)
        run_once()
    while True:
        now = datetime.now(timezone.utc)
        due = next_run(now, run_at)
        wait = (due - now).total_seconds()
        if wait > HEARTBEAT:
            print(f"scheduler: alive, next run {due.isoformat(timespec='minutes')}", flush=True)
            time.sleep(HEARTBEAT)
            continue
        time.sleep(max(wait, 0))
        run_once()
        time.sleep(61)  # step past the run minute so it cannot fire twice


if __name__ == "__main__":
    main()
