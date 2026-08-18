# domain-radar

A personal domain-flipping alpha tool. It watches a list of domains, checks each
one daily for state transitions (registered, dying, available), scores and prices
them with Claude, and sends a digest when something is worth acting on.

Version 0.1. The daily loop works end to end from the command line.

## How it works

`scan` checks every watched domain whose last check is older than 24 hours. It
asks RDAP first, using IANA's bootstrap file to find the right registry endpoint,
and falls back to WHOIS when RDAP fails or when the TLD is on the WHOIS-only
list. Each check lands in the `checks` table, and a state change from one check
to the next writes a row to `transitions`.

`valuate` sends each domain to Claude with whatever the registry said about it,
and stores a 0-100 score plus a low and high USD estimate. Structured outputs
enforce the response shape, so there's no JSON-scraping from prose.

`digest` renders two things from the same snapshot: a markdown report and a short
notification body. The notification is the part that has to work. It leads with
the catchable count and the best name so you can read it on a lock screen in
about ten seconds.

## Layout

```
domain-radar/
├── src/
│   ├── config.py      env-overridable settings and paths
│   ├── states.py      the five domain states and the EPP statuses that imply them
│   ├── rdap.py        RDAP client, IANA bootstrap, WHOIS fallback, pure classifiers
│   ├── db.py          SQLite schema, versioned migrations, queries
│   ├── valuate.py     Claude valuation with a daily spend cap
│   ├── digest.py      markdown report and notification body
│   └── cli.py         add | scan | valuate | digest | report | list | all
├── tests/             102 tests, all offline
├── seed_watchlist.py  eight hunt buckets, 135 domains
├── report_snapshot.py dashboard-ready JSON at data/current_report.json
└── run_daily.sh       cron/launchd entry point
```

## Design rules the code actually enforces

**A failed lookup is UNKNOWN, never AVAILABLE.** This is the one bug that costs
real money, so it's pinned by tests. A 403, a 429 after four backoffs, a garbage
payload, an RDAP 200 carrying `errorCode`: all of them classify as UNKNOWN, and
the digest prints them under "Lookup failures" with the wording "these are *not*
known-available". A TLD whose RDAP lies about unregistered names goes in
`WHOIS_ONLY_TLDS` in `src/rdap.py`. Right now that's `.co`, `.nl`, and `.br`.

**Nothing is cached past 24 hours.** `scan` and `valuate` both work off a
freshness window (`RADAR_CHECK_FRESHNESS_HOURS`), so a domain with a check from
this morning is skipped and one from two days ago is rechecked. `--all` overrides
it when you want a forced sweep.

**Spend is capped by counting rows, not by trusting the loop.** Before any
valuation runs, `valuate_batch` counts today's rows in `valuations` and truncates
the request list to what the cap allows. A crash-loop can't run up a bill,
because the evidence of past spending is in the database rather than in memory.
Default cap is 400 valuations/day; set `RADAR_DAILY_VALUATION_BUDGET` to change
it.

**A blip is not a transition.** Moving into or out of UNKNOWN writes no
transition row. Without that rule, every registry hiccup would fire a
REGISTERED to UNKNOWN to REGISTERED pair of false alarms overnight.

## Setup

See QUICKSTART.md. Short version: create a venv, `pip install -r
requirements.txt`, export `ANTHROPIC_API_KEY`, run `python seed_watchlist.py`,
then `python -m src.cli all`.

## Provenance of the watchlist

The 139-domain list from the original Perplexity session was never committed, so
it isn't recoverable. `seed_watchlist.py` rebuilds the documented structure
instead: 50 brandable, 25 short_premium, and six verticals at 10 each, for 135
domains. Every domain named in the handoff document is in there, so the reports
in that document still line up. Treat the rest as a starting point and prune it.

## Not built yet

Items 2 through 6 of the work order are untouched: the expired-domain firehose,
USPTO trademark screening, NameBio comps, auction integration, and backorder
execution. The `tm_risk` column doesn't exist yet, which means the digest will
happily recommend a name with a live trademark. `refundly.app` is in the seed
list and is exactly that case.
