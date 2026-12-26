"""Which open-source projects are about to grow?

Treats each public GitHub repo as an "account", builds point-in-time snapshots
every 30 days, and tests whether activity signals (contributors, issues) add
anything to plain star momentum when predicting the next 30 days of stars.

Data: public github_events table on the ClickHouse playground (no account).

    python growth_signals.py            # pull, backtest, write data/
    python growth_signals.py --cached   # reuse data/ instead of querying again
"""
import argparse
import io
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import requests

URL = "https://play.clickhouse.com/?user=play"
DATA = Path(__file__).parent / "data"
START = pd.Timestamp("2024-08-31")
STEP = 30          # days per window
WINDOWS = 9        # windows 0..8, ends 2025-05-28
PANEL = 2000       # repos in the backtest
UPLOAD = 200       # repos exported for PostHog
MIN_STARS = 20     # stars in the last window needed to score a repo
GROWTH = 1.5       # "grew" = 1.5x its share of all GitHub stars
TRAIN_LAST = 4     # snapshots 1-4 train, 5-7 test: outcomes never overlap
END = START + pd.Timedelta(days=STEP * WINDOWS)
SPAN = f"created_at >= '{START.date()}' AND created_at < '{END.date()}'"
WIN = f"intDiv(dateDiff('day', toDate('{START.date()}'), toDate(created_at)), {STEP})"
HUMAN = "NOT (endsWith(lower(actor_login), '[bot]') OR endsWith(lower(actor_login), '-bot'))"
REPO_OK = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

SIGNALS = ["contributors", "contributor_growth", "issue_growth"]
BASELINE = ["stars", "stars_prev"]


def query(sql):
    r = requests.post(URL, data=(sql + " FORMAT CSVWithNames").encode(), timeout=60)
    if not r.ok:
        raise SystemExit(f"Query failed ({r.status_code}): {r.text[:400]}")
    return pd.read_csv(io.StringIO(r.text), keep_default_na=False)


def check_coverage():
    """Refuse to analyse a period where the source itself lost data."""
    d = query(f"""SELECT toDate(created_at) AS day, count() AS events,
        countIf(event_type = 'WatchEvent') AS stars, uniqExact(toHour(created_at)) AS hours
        FROM github_events WHERE {SPAN} GROUP BY day ORDER BY day""")
    short = d[d.hours < 24]
    med = d.stars.rolling(29, center=True, min_periods=15).median()
    dips = d[d.stars < 0.5 * med]
    print(f"Coverage: {len(d)}/{STEP * WINDOWS} days, {len(short)} with missing hours, "
          f"{len(dips)} with stars under half the local median")
    if len(d) < STEP * WINDOWS or len(short) > 3 or len(dips) > 3:
        raise SystemExit("Too many gaps in this period. Pick another START.")
    return d


def pull():
    coverage = check_coverage()
    split = (START + pd.Timedelta(days=STEP)).date()
    first = (START + pd.Timedelta(days=2 * STEP)).date()
    # The panel uses only data from before the first snapshot: no hindsight.
    panel = query(f"""SELECT repo_name FROM github_events
        WHERE event_type = 'WatchEvent' AND created_at >= '{START.date()}' AND created_at < '{first}'
        GROUP BY repo_name
        HAVING uniqExactIf(actor_login, created_at < '{split}') >= {MIN_STARS}
           AND uniqExactIf(actor_login, created_at >= '{split}') >= {MIN_STARS}
        ORDER BY cityHash64(repo_name) LIMIT {PANEL}""").repo_name.tolist()
    panel = [r for r in panel if REPO_OK.match(r)]
    repos = ",".join(f"'{r}'" for r in panel)
    windows = query(f"""SELECT repo_name, {WIN} AS w,
        uniqExactIf(actor_login, event_type = 'WatchEvent') AS stars,
        uniqExactIf(actor_login, {HUMAN} AND (event_type = 'PushEvent'
            OR (event_type = 'PullRequestEvent' AND action = 'opened'))) AS contributors,
        uniqExactIf(actor_login, {HUMAN} AND event_type = 'IssuesEvent' AND action = 'opened') AS issue_openers
        FROM github_events WHERE {SPAN} AND repo_name IN ({repos}) GROUP BY repo_name, w""")
    sample = ",".join(f"'{r}'" for r in panel[:UPLOAD])
    daily = query(f"""SELECT repo_name, toDate(created_at) AS day,
        uniqExactIf(actor_login, event_type = 'WatchEvent') AS stars,
        uniqExactIf(actor_login, {HUMAN} AND (event_type = 'PushEvent'
            OR (event_type = 'PullRequestEvent' AND action = 'opened'))) AS contributors,
        uniqExactIf(actor_login, {HUMAN} AND event_type = 'IssuesEvent' AND action = 'opened') AS issue_openers
        FROM github_events WHERE {SPAN} AND repo_name IN ({sample}) GROUP BY repo_name, day""")
    DATA.mkdir(exist_ok=True)
    pd.Series(panel, name="repo_name").to_csv(DATA / "panel.csv", index=False)
    for name, df in [("coverage", coverage), ("windows", windows), ("daily", daily)]:
        df.to_csv(DATA / f"{name}.csv", index=False)


def build_snapshots():
    panel = pd.read_csv(DATA / "panel.csv", keep_default_na=False).repo_name
    windows = pd.read_csv(DATA / "windows.csv", keep_default_na=False)
    cov = pd.read_csv(DATA / "coverage.csv", parse_dates=["day"])
    total = cov.groupby((cov.day - START).dt.days // STEP).stars.sum()
    full = pd.MultiIndex.from_product([panel, range(WINDOWS)], names=["repo_name", "w"])
    x = windows.set_index(["repo_name", "w"]).reindex(full, fill_value=0).unstack("w")
    rows = []
    for w in range(1, WINDOWS - 1):  # snapshot taken at the end of window w
        now, prev = (lambda c: x[c][w]), (lambda c: x[c][w - 1])
        s = pd.DataFrame({
            "snapshot": w,
            "date": (START + pd.Timedelta(days=STEP * (w + 1))).date(),
            "stars_now": now("stars"),
            "stars_next": x["stars"][w + 1],
            "stars": np.log1p(now("stars")),
            "stars_prev": np.log1p(prev("stars")),
            "contributors": np.log1p(now("contributors")),
            "contributor_growth": np.log1p(now("contributors")) - np.log1p(prev("contributors")),
            "issue_growth": np.log1p(now("issue_openers")) - np.log1p(prev("issue_openers")),
        })
        s["momentum"] = s.stars - s.stars_prev
        # Growth is measured as share of all stars, so platform-wide swings cancel out.
        ratio = (s.stars_next / total[w + 1]) / (s.stars_now / total[w])
        s["grew"] = ratio >= GROWTH
        rows.append(s[s.stars_now >= MIN_STARS])
    snap = pd.concat(rows).reset_index()
    snap["target"] = np.log1p(snap.stars_next)
    return snap


def fit_score(train, test, cols):
    """OLS on within-snapshot differences. Score = expected growth vs. today."""
    def center(d, c):
        return d[c] - d.groupby(d.snapshot)[c].transform("mean")
    X = np.column_stack([center(train, c) for c in cols])
    beta, *_ = np.linalg.lstsq(X, center(train, "target"), rcond=None)
    pred = np.column_stack([center(test, c) for c in cols]) @ beta
    err = np.abs(center(test, "target") - pred)
    return pred - center(test, "stars"), err, dict(zip(cols, beta.round(3)))


def top_precision(test, score, share=0.1):
    """Of the 10% highest-scored repos in each snapshot, how many really grew?"""
    rank = score.groupby(test.snapshot).rank(ascending=False, method="first")
    size = test.groupby("snapshot").repo_name.transform("size")
    return test.grew[rank <= np.ceil(size * share)].mean()


def backtest(snap, draws=500):
    train = snap[snap.snapshot <= TRAIN_LAST]
    test = snap[snap.snapshot > TRAIN_LAST].reset_index(drop=True)
    base, base_err, _ = fit_score(train, test, BASELINE)
    full, full_err, beta = fit_score(train, test, BASELINE + SIGNALS)
    scores = {"star momentum only": test.momentum, "star history model": base,
              "star history + activity": full}
    point = {k: top_precision(test, v) for k, v in scores.items()}

    # Resample whole repos: the same repo appears in several snapshots.
    rng = np.random.default_rng(7)
    groups = list(test.groupby("repo_name").indices.values())
    boot = {k: [] for k in scores}
    lift, err_gain = [], []
    for _ in range(draws):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        t = test.iloc[idx].reset_index(drop=True)
        p = {k: top_precision(t, v.iloc[idx].reset_index(drop=True)) for k, v in scores.items()}
        for k in p:
            boot[k].append(p[k])
        lift.append(p["star history + activity"] - p["star history model"])
        err_gain.append(1 - full_err.iloc[idx].mean() / base_err.iloc[idx].mean())

    def ci(v):
        return [round(float(q), 4) for q in np.percentile(v, [2.5, 97.5])]
    result = {
        "period": f"{START.date()} to {END.date()}",
        "repos_in_test": int(test.repo_name.nunique()),
        "train_rows": len(train), "test_rows": len(test),
        "base_rate": round(float(test.grew.mean()), 4),
        "precision_top_10pct": {k: {"value": round(float(point[k]), 4), "ci95": ci(boot[k])} for k in scores},
        "activity_lift": {"value": round(float(point["star history + activity"] - point["star history model"]), 4),
                          "ci95": ci(lift)},
        "error_reduction": {"value": round(float(1 - full_err.mean() / base_err.mean()), 4), "ci95": ci(err_gain)},
        "coefficients": {k: float(v) for k, v in beta.items()},
    }
    test["score"] = full
    test["score_decile"] = 11 - np.ceil(test.groupby("snapshot").score.rank(pct=True) * 10).astype(int)
    return result, test


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cached", action="store_true", help="reuse data/ instead of querying")
    if not ap.parse_args().cached:
        pull()
    snap = build_snapshots()
    result, scored = backtest(snap)
    scored[["repo_name", "snapshot", "date", "stars_now", "stars_next", "grew", "score", "score_decile"]].to_csv(
        DATA / "scored.csv", index=False)
    (DATA / "result.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
