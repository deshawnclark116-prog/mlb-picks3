"""Schedule NBA lineup checks from the slate itself: 28 minutes before each tip.

NBA publishes the confirmed starting five about 30 minutes before tip. This watcher reads the
tip times from the latest board, waits until tip-28 minutes (plus late-post retries at tip-18 and
tip-8), and at each time dispatches the existing daily-lineups poll, which fetches the feed,
detects a new confirmed five and triggers the V5 refresh. No fixed clock, no hand-set times.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import time

LEADS_MINUTES = (28, 18, 8)
MERGE_SECONDS = 60          # games that tip together share one check


def utc(text):
    value = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


def check_times(games, now, leads=LEADS_MINUTES):
    """Sorted future check times (merged when within a minute of each other); never after tip."""
    times = []
    for game in games:
        tip = utc(game["tipoff_utc"])
        for lead in leads:
            at = tip - dt.timedelta(minutes=lead)
            if at > now and at < tip:
                times.append(at)
    times.sort()
    merged = []
    for at in times:
        if not merged or (at - merged[-1]).total_seconds() > MERGE_SECONDS:
            merged.append(at)
    return merged


def dispatch(workflow):
    subprocess.run(["gh", "workflow", "run", workflow, "--ref", "main"], check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--v3", default="docs/nba_v3_latest/latest.json")
    ap.add_argument("--workflow", default="nba_v5_daily_lineups_poll.yml")
    ap.add_argument("--max-seconds", type=float, default=5.5 * 3600)
    a = ap.parse_args()
    started = time.time()
    with open(a.v3) as f:
        games = json.load(f).get("games", [])
    now = dt.datetime.now(dt.timezone.utc)
    plan = check_times(games, now)
    print("NBA_V5_LINEUP_WATCH_PLAN", [t.isoformat() for t in plan], flush=True)
    for at in plan:
        wait = (at - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if wait > 0:
            if time.time() - started + wait > a.max_seconds:
                print("NBA_V5_LINEUP_WATCH_STOP_BEFORE_RUNTIME_LIMIT; next watcher resumes", flush=True)
                return 0
            time.sleep(wait)
        print("NBA_V5_LINEUP_WATCH_CHECK", dt.datetime.now(dt.timezone.utc).isoformat(), flush=True)
        dispatch(a.workflow)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
