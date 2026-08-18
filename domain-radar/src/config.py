"""Runtime configuration, all overridable by environment variable."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("RADAR_DATA_DIR", ROOT / "data"))
LOG_DIR = Path(os.environ.get("RADAR_LOG_DIR", ROOT / "logs"))

DB_PATH = Path(os.environ.get("RADAR_DB", DATA_DIR / "radar.db"))
BOOTSTRAP_PATH = DATA_DIR / "rdap_bootstrap.json"
REPORT_PATH = DATA_DIR / "current_report.json"

# The handoff spec pins valuation to Claude Sonnet; override to trade cost for depth.
VALUATION_MODEL = os.environ.get("RADAR_VALUATION_MODEL", "claude-sonnet-5")
PRESCREEN_MODEL = os.environ.get("RADAR_PRESCREEN_MODEL", "claude-sonnet-5")

# Design principle 2: never spend speculatively. Enforced by counting valuation
# rows written today before each call, so a crash-loop cannot run up a bill.
DAILY_VALUATION_BUDGET = int(os.environ.get("RADAR_DAILY_VALUATION_BUDGET", "400"))

# Design principle 1: a check older than this is not a signal, it is history.
CHECK_FRESHNESS_HOURS = int(os.environ.get("RADAR_CHECK_FRESHNESS_HOURS", "24"))

# Politeness / rate-limit spacing between network lookups, in seconds.
LOOKUP_SPACING_SECONDS = float(os.environ.get("RADAR_LOOKUP_SPACING", "0.5"))

# Verisign's RDAP proxy 403s a request with no User-Agent.
USER_AGENT = os.environ.get(
    "RADAR_USER_AGENT",
    "domain-radar/0.1 (personal domain research; +https://github.com/sessionsolos)",
)

HTTP_TIMEOUT = float(os.environ.get("RADAR_HTTP_TIMEOUT", "15"))

# A domain within this many days of expiry is worth surfacing even while registered.
EXPIRING_SOON_DAYS = int(os.environ.get("RADAR_EXPIRING_SOON_DAYS", "90"))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
