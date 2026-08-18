# Quickstart

## Install

```bash
cd domain-radar
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

WHOIS fallback shells out to a `whois` binary. macOS ships one. If `which whois`
comes back empty, `brew install whois`.

## Credentials

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

The code calls `anthropic.Anthropic()` with no arguments, so it also picks up
`ANTHROPIC_AUTH_TOKEN` or a profile from `ant auth login` if you'd rather not
keep a raw key in your shell profile. Nothing reads a hardcoded key, and the
valuation step fails with a readable message when no credential resolves.

## First run

```bash
python seed_watchlist.py        # 135 domains across 8 tags
python -m src.cli scan          # RDAP/WHOIS check, ~0.5s apart
python -m src.cli valuate       # Claude scores each one
python -m src.cli digest        # markdown report
python -m src.cli digest --notify   # the short notification body
```

Or `python -m src.cli all` to run scan, valuate, and digest in sequence.

The first `scan` of 135 domains takes about 90 seconds at the default 0.5s
spacing. A full `valuate` pass is 135 Claude calls.

## Commands

| Command | What it does |
|---|---|
| `add DOMAIN...` | Add domains. `--tag`, `--max-bid`, `--source`, `--notes`. |
| `scan` | Check domains whose last check is over 24h old. `--all` forces a full sweep, `--tag` narrows, `--limit` caps, or name domains directly. |
| `valuate` | Value domains with no valuation inside the window. Same flags, plus `--model`. |
| `digest` | Markdown report. `--notify` prints the short body instead. |
| `report` | One line per watched domain, sorted by score. |
| `list` | The watchlist. `--tags` shows bucket counts instead. |
| `all` | scan, then valuate, then digest. |

`python report_snapshot.py` writes `data/current_report.json` for anything that
wants to read the state without touching SQLite.

## Scheduling on macOS

`run_daily.sh` runs the whole pipeline, writes `logs/digest_YYYY-MM-DD.md`, and
fires a notification only when something is catchable. It prefers
`terminal-notifier` (`brew install terminal-notifier`) because that lets you
click through to the digest file, and falls back to `osascript`.

launchd is the better choice over cron here, because it handles a sleeping Mac
and gives you real logs. Write `~/Library/LaunchAgents/com.sessionsolos.domainradar.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.sessionsolos.domainradar</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>/Users/YOU/code/domain-radar/run_daily.sh</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ANTHROPIC_API_KEY</key><string>sk-ant-...</string>
  </dict>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>7</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/Users/YOU/code/domain-radar/logs/launchd.out</string>
  <key>StandardErrorPath</key><string>/Users/YOU/code/domain-radar/logs/launchd.err</string>
</dict>
</plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.sessionsolos.domainradar.plist
launchctl start com.sessionsolos.domainradar   # test it now
```

`StartCalendarInterval` uses local time, so 7am CT stays 7am CT across the DST
change. That's the main reason to prefer it over the cron line in the handoff
doc, which was pinned to 12:00 UTC and would drift to 6am in November.

If you'd rather use cron:

```
0 7 * * * /Users/YOU/code/domain-radar/run_daily.sh
```

Put `ANTHROPIC_API_KEY` in the crontab itself, since cron won't read your shell
profile.

## Configuration

Every setting is an environment variable with a working default.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Claude credential. |
| `RADAR_DB` | `data/radar.db` | SQLite path. |
| `RADAR_VALUATION_MODEL` | `claude-sonnet-5` | Model for valuations. |
| `RADAR_DAILY_VALUATION_BUDGET` | `400` | Hard cap on valuations per UTC day. |
| `RADAR_CHECK_FRESHNESS_HOURS` | `24` | How long a check or valuation counts as current. |
| `RADAR_EXPIRING_SOON_DAYS` | `90` | Window for the EXPIRING_SOON state. |
| `RADAR_LOOKUP_SPACING` | `0.5` | Seconds between registry lookups. |
| `RADAR_USER_AGENT` | see `config.py` | Verisign's RDAP proxy 403s a request with no User-Agent. |
| `RADAR_HTTP_TIMEOUT` | `15` | Per-request timeout in seconds. |

## Tests

```bash
python -m unittest discover -s tests -t .
```

102 tests, no network and no API key needed. The RDAP fixtures are recorded
registry responses in `tests/fixtures/`, and `tests/test_cli.py` runs the whole
add, scan, valuate, digest cycle with `rdap.lookup` and the Claude client stubbed.

## Rate limits

At 135 domains with 0.5s spacing, nothing complains. `_get_with_backoff` retries
429 and 5xx four times with doubling delays and honors `Retry-After`. Once the
firehose lands and volume goes to thousands per day, raise `RADAR_LOOKUP_SPACING`
and expect to add a WHOIS path for `.com` as well.
