"""Tests for digest rendering.

The notification body is the product surface, so its contract is pinned here:
it leads with the catchable count, names the best domain, and never stays silent
about failed lookups.
"""

import unittest
from datetime import datetime, timezone

from src import digest
from src.states import AVAILABLE, DYING, EXPIRING_SOON, REGISTERED, UNKNOWN

NOW = datetime(2026, 8, 18, 12, 0, tzinfo=timezone.utc)


def row(domain, state, score=None, low=None, high=None, tag="brandable", **extra):
    base = {
        "domain": domain, "state": state, "score": score, "low_usd": low, "high_usd": high,
        "tag": tag, "max_bid_usd": None, "expiry_date": None, "error": None,
        "registrar": None, "epp_statuses": None, "comps": None, "rationale": None,
        "checked_at": None, "valued_at": None, "source": "manual",
    }
    base.update(extra)
    return base


SNAPSHOT = [
    row("yieldbot.io", AVAILABLE, 78, 1200, 4000),
    row("sleepdata.io", AVAILABLE, 78, 900, 3000),
    row("loft.app", DYING, 78, 2000, 8000),
    row("orbit.co", EXPIRING_SOON, 82, 3000, 12000, expiry_date="2026-08-30T00:00:00+00:00"),
    row("example.com", REGISTERED, 40, 100, 400),
    row("broken.io", UNKNOWN, error="RDAP gave up after 4 attempts: HTTP 503"),
]


class TestMoney(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(digest.money(None), "?")
        self.assertEqual(digest.money(0), "$0")
        self.assertEqual(digest.money(950), "$950")
        self.assertEqual(digest.money(1000), "$1k")
        self.assertEqual(digest.money(4200), "$4.2k")
        self.assertEqual(digest.money(12000), "$12k")
        self.assertEqual(digest.money(2_500_000), "$2.5m")


class TestPartition(unittest.TestCase):
    def test_buckets(self):
        buckets = digest.partition(SNAPSHOT)
        self.assertEqual([r["domain"] for r in buckets["available"]],
                         ["sleepdata.io", "yieldbot.io"])
        self.assertEqual([r["domain"] for r in buckets["dying"]], ["loft.app"])
        self.assertEqual([r["domain"] for r in buckets["expiring"]], ["orbit.co"])
        self.assertEqual([r["domain"] for r in buckets["unknown"]], ["broken.io"])

    def test_catchable_is_available_plus_dying_only(self):
        names = {r["domain"] for r in digest.partition(SNAPSHOT)["catchable"]}
        self.assertEqual(names, {"yieldbot.io", "sleepdata.io", "loft.app"})

    def test_ties_break_alphabetically(self):
        buckets = digest.partition(SNAPSHOT)
        self.assertEqual(
            [r["domain"] for r in buckets["catchable"]],
            ["loft.app", "sleepdata.io", "yieldbot.io"],
        )

    def test_unscored_sorts_last(self):
        snapshot = [row("unscored.io", AVAILABLE), row("scored.io", AVAILABLE, 10, 1, 2)]
        buckets = digest.partition(snapshot)
        self.assertEqual([r["domain"] for r in buckets["available"]], ["scored.io", "unscored.io"])


class TestNotification(unittest.TestCase):
    def test_leads_with_count_and_best_name(self):
        body = digest.build_notification(SNAPSHOT)
        self.assertTrue(body.startswith("3 catchable - best: loft.app 78 ($2k-$8k)"))

    def test_lists_both_buckets(self):
        body = digest.build_notification(SNAPSHOT)
        self.assertIn("AVAIL sleepdata.io, yieldbot.io", body)
        self.assertIn("DYING loft.app", body)

    def test_flags_lookup_failures(self):
        self.assertIn("!! 1 lookups failed", digest.build_notification(SNAPSHOT))

    def test_quiet_day(self):
        body = digest.build_notification([row("example.com", REGISTERED, 40, 100, 400)])
        self.assertEqual(body, "Domain radar: nothing catchable today.")

    def test_quiet_day_still_reports_failures(self):
        body = digest.build_notification([row("broken.io", UNKNOWN, error="boom")])
        self.assertIn("nothing catchable", body)
        self.assertIn("1 lookups failed", body)

    def test_truncates_long_lists(self):
        snapshot = [row(f"name{i}.io", AVAILABLE, 50, 100, 200) for i in range(9)]
        body = digest.build_notification(snapshot, max_names=4)
        self.assertIn("+5", body)

    def test_stays_short_enough_for_a_lock_screen(self):
        body = digest.build_notification(SNAPSHOT)
        self.assertLessEqual(len(body.splitlines()), 4)

    def test_handles_empty_snapshot(self):
        self.assertIn("nothing catchable", digest.build_notification([]))


class TestMarkdown(unittest.TestCase):
    def test_header_and_counts(self):
        md = digest.build_markdown(SNAPSHOT, now=NOW)
        self.assertIn("# Domain radar - 2026-08-18", md)
        self.assertIn("6 watched - 2 available - 1 dying - 1 expiring soon", md)
        self.assertIn("**1 unknown**", md)

    def test_catchable_section_lists_names(self):
        md = digest.build_markdown(SNAPSHOT, now=NOW)
        self.assertIn("## Catchable now (3)", md)
        self.assertIn("`loft.app`", md)

    def test_failures_are_never_silent(self):
        md = digest.build_markdown(SNAPSHOT, now=NOW)
        self.assertIn("## Lookup failures (1)", md)
        self.assertIn("are *not* known-available", md)
        self.assertIn("HTTP 503", md)

    def test_transitions_section(self):
        transitions = [
            {"domain": "loft.app", "from_state": REGISTERED, "to_state": DYING,
             "detected_at": "2026-08-18T06:00:00+00:00"}
        ]
        md = digest.build_markdown(SNAPSHOT, transitions, now=NOW)
        self.assertIn("## State changes", md)
        self.assertIn("REGISTERED -> **DYING**", md)

    def test_expiring_section_shows_dates(self):
        md = digest.build_markdown(SNAPSHOT, now=NOW)
        self.assertIn("2026-08-30", md)

    def test_quiet_day_says_so(self):
        md = digest.build_markdown([row("example.com", REGISTERED, 40, 100, 400)], now=NOW)
        self.assertIn("Nothing available or dying today.", md)

    def test_unvalued_domain_renders(self):
        md = digest.build_markdown([row("new.io", AVAILABLE)], now=NOW)
        self.assertIn("unvalued", md)

    def test_empty_snapshot_does_not_crash(self):
        md = digest.build_markdown([], now=NOW)
        self.assertIn("0 watched", md)


if __name__ == "__main__":
    unittest.main()
