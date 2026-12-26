# Which open-source projects are about to grow?

I treated 2,000 public GitHub projects as customer accounts and asked a sales-analytics question: can you tell which ones will grow in the next 30 days, before it shows?

## What I found

"Grew" means a project's share of all GitHub stars rose 1.5x or more in the next 30 days. 8.1% of projects did that in a normal month of the test period.

| How I picked the top 10% | Share that really grew | 95% range |
|---|---|---|
| Random | 8.1% | |
| Biggest recent jump in stars | 3.4% | 1.7 to 4.9% |
| Model on 2 months of star history | 18.5% | 15.2 to 21.6% |
| Same model + contributors and issues | 19.3% | 15.6 to 22.3% |

1. **Chasing spikes doesn't work.** Projects that just jumped mostly fell back.
2. **A simple history model is about 2.3x better than random.**
3. **Contributor and issue activity added nothing I'd act on.** The gain was 0.8 points, with a range from -1.9 to +2.9. I expected it to help. I'd drop those signals.

I also tried minimums of 20, 50 and 100 stars, and growth cut-offs of 1.5x and 2x. Activity never gave a clear, consistent gain.

## Where the history can't be trusted

The public dataset gets thinner over time. Recorded stars fall from about 1.8M in April 2026 to 80k in July 2026, which is missing data, not a real drop. So I used 31 Aug 2024 to 28 May 2025. The script checks every day of the period and stops if it finds too many gaps.

## How it's kept honest

- **No hindsight:** projects are chosen using only data from before the first snapshot.
- **Tested on later data:** the model learns from snapshots 1 to 4 and is tested on 5 to 7. Their outcome periods don't overlap.
- **Platform swings cancel out:** growth is measured as a share of all stars.
- **Ranges resample whole projects,** since each one appears in several snapshots.

## Limits

- Projects that were renamed look like they died.
- Some stars are bought. I didn't filter those out.
- Small projects are noisy: 20 stars one month and 30 the next counts as growth.
- "Grew" compares against the latest month, so part of the spike result is ordinary falling back to average.
- Stars aren't revenue. This tests the method, not PostHog's accounts.

## Run it

```
pip install pandas numpy requests
python growth_signals.py
python posthog_upload.py
```

The first command pulls the data and runs the test (about 10 seconds, no account needed). The second is a dry run. To really send the events, set `POSTHOG_PROJECT_TOKEN` and add `--send --region eu` (or `us`).

It sends 200 projects, about 39,500 events. Dates are moved forward by whole weeks because PostHog's free plan keeps 1 year of data. The real date is in `original_date`.

Data: the public `github_events` table on the ClickHouse playground. The playground opens as an empty SQL box, so [start from this query](https://play.clickhouse.com/play?user=play#U0VMRUNUIHRvU3RhcnRPZk1vbnRoKGNyZWF0ZWRfYXQpIEFTIG1vbnRoLCBjb3VudElmKGV2ZW50X3R5cGUgPSAnV2F0Y2hFdmVudCcpIEFTIHN0YXJzCkZST00gZ2l0aHViX2V2ZW50cwpXSEVSRSBjcmVhdGVkX2F0ID49ICcyMDI0LTA4LTMxJyBBTkQgY3JlYXRlZF9hdCA8ICcyMDI1LTA1LTI4JwpHUk9VUCBCWSBtb250aApPUkRFUiBCWSBtb250aA==) (stars per month) and press Run.

By [Youssef Bichri](https://github.com/berradAtay). Built with Claude Code.
