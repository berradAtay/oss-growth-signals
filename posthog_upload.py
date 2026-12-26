"""Send the exported repo activity to PostHog as events, one "person" per repo.

Dates are moved forward by a whole number of weeks, because PostHog's free plan
only keeps 1 year of data. The real date is kept in the `original_date` property.

    python posthog_upload.py                         # dry run, sends nothing
    python posthog_upload.py --send --region eu      # needs POSTHOG_PROJECT_TOKEN

Run --send once. Event ids are stable within a week, but a later run shifts the
dates differently and would add a second copy.
"""
import argparse
import json
import os
import uuid
from pathlib import Path

import pandas as pd
import requests

from growth_signals import DATA, END

HOSTS = {"eu": "https://eu.i.posthog.com", "us": "https://us.i.posthog.com"}
BATCH = 2000


def event(name, repo, day, shift, props):
    when = (day + shift + pd.Timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "event": name,
        "distinct_id": repo,
        "timestamp": when,
        "uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{name}|{repo}|{when}")),
        "properties": {**props, "repo": repo, "original_date": str(day.date()),
                       "$geoip_disable": True, "$set": {"name": repo}},
    }


def build(shift):
    daily = pd.read_csv(DATA / "daily.csv", parse_dates=["day"], keep_default_na=False)
    scored = pd.read_csv(DATA / "scored.csv", parse_dates=["date"], keep_default_na=False)
    metrics = ["stars", "contributors", "issue_openers"]
    daily = daily[daily[metrics].sum(axis=1) > 0]
    events = [event("repo_activity", r.repo_name, r.day, shift, {m: int(getattr(r, m)) for m in metrics})
              for r in daily.itertuples()]
    scored = scored[scored.repo_name.isin(set(daily.repo_name))]
    events += [event("repo_scored", r.repo_name, r.date, shift,
                     {"score": round(float(r.score), 4), "score_decile": int(r.score_decile),
                      "grew_next_30_days": bool(r.grew)})
               for r in scored.itertuples()]
    return events


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--send", action="store_true", help="really send the events")
    ap.add_argument("--region", choices=HOSTS, default="eu", help="where your PostHog project lives")
    ap.add_argument("--host", help=argparse.SUPPRESS)  # used for local testing
    args = ap.parse_args()

    weeks = (pd.Timestamp.now().normalize() - pd.Timedelta(days=1) - END).days // 7
    shift = pd.Timedelta(weeks=weeks)
    events = build(shift)
    days = sorted(e["timestamp"][:10] for e in events)
    print(f"{len(events)} events, {len({e['distinct_id'] for e in events})} repos, "
          f"{days[0]} to {days[-1]} (real dates + {weeks} weeks)")
    if not args.send:
        print("Dry run. Example event:")
        print(json.dumps(events[0], indent=2))
        return

    token = os.environ.get("POSTHOG_PROJECT_TOKEN")
    if not token:
        raise SystemExit("Set POSTHOG_PROJECT_TOKEN first (PostHog > Settings > Project).")
    url = (args.host or HOSTS[args.region]) + "/batch/"
    for i in range(0, len(events), BATCH):
        r = requests.post(url, json={"api_key": token, "batch": events[i:i + BATCH]}, timeout=60)
        if not r.ok:
            raise SystemExit(f"Stopped after {i} events ({r.status_code}): {r.text[:300]}")
        print(f"sent {min(i + BATCH, len(events))}/{len(events)}")


if __name__ == "__main__":
    main()
