"""Tests for the schema, migrations, and the queries the digest depends on."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src import db
from src.states import AVAILABLE, DYING, REGISTERED, UNKNOWN


def iso(dt):
    return dt.isoformat(timespec="seconds")


def ago(**kwargs):
    return iso(datetime.now(timezone.utc) - timedelta(**kwargs))


class TempDbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "test.db"
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self._tmp.cleanup()


class TestMigrations(TempDbCase):
    def test_fresh_database_is_at_latest_version(self):
        latest = max(v for v, _ in db.MIGRATIONS)
        self.assertEqual(db._schema_version(self.conn), latest)

    def test_expected_tables_exist(self):
        rows = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {r["name"] for r in rows}
        for table in ("watchlist", "checks", "valuations", "transitions", "schema_version"):
            self.assertIn(table, names)

    def test_migrate_is_idempotent(self):
        before = db._schema_version(self.conn)
        self.assertEqual(db.migrate(self.conn), before)
        self.assertEqual(db.migrate(self.conn), before)
        rows = self.conn.execute("SELECT COUNT(*) AS n FROM schema_version").fetchone()
        self.assertEqual(rows["n"], len(db.MIGRATIONS))

    def test_reconnecting_does_not_reapply(self):
        self.conn.close()
        conn = db.connect(self.path)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) AS n FROM schema_version").fetchone()["n"],
                len(db.MIGRATIONS),
            )
        finally:
            conn.close()

    def test_migration_versions_are_unique_and_ascending(self):
        versions = [v for v, _ in db.MIGRATIONS]
        self.assertEqual(versions, sorted(set(versions)))

    def test_upgrade_from_empty_file_matches_fresh_create(self):
        """A database created by an older build converges on the same schema."""
        other = self.path.parent / "legacy.db"
        raw = sqlite3.connect(other)
        raw.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        raw.commit()
        raw.close()
        conn = db.connect(other)
        try:
            def shape(c):
                return sorted(
                    (r["name"], r["sql"])
                    for r in c.execute(
                        "SELECT name, sql FROM sqlite_master WHERE type IN ('table','index') "
                        "AND sql IS NOT NULL"
                    ).fetchall()
                )
            self.assertEqual(shape(conn), shape(self.conn))
        finally:
            conn.close()

    def test_foreign_keys_are_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.conn:
                self.conn.execute(
                    "INSERT INTO checks (domain, checked_at, state, lookup_source) "
                    "VALUES ('never-added.io', ?, ?, 'rdap')",
                    (db.utcnow(), AVAILABLE),
                )


class TestWatchlist(TempDbCase):
    def test_add_and_dedupe(self):
        self.assertTrue(db.add_domain(self.conn, "zap.io", tag="short_premium", max_bid_usd=5000))
        self.assertFalse(db.add_domain(self.conn, "zap.io", tag="brandable"))
        rows = db.watchlist(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tag"], "short_premium")

    def test_domain_is_normalized(self):
        db.add_domain(self.conn, "  ZAP.IO  ")
        self.assertEqual(db.watchlist(self.conn)[0]["domain"], "zap.io")

    def test_empty_domain_rejected(self):
        with self.assertRaises(ValueError):
            db.add_domain(self.conn, "   ")

    def test_filter_by_tag_and_count(self):
        db.add_domain(self.conn, "a.io", tag="ai")
        db.add_domain(self.conn, "b.io", tag="ai")
        db.add_domain(self.conn, "c.app", tag="health")
        self.assertEqual(len(db.watchlist(self.conn, tag="ai")), 2)
        counts = {r["tag"]: r["n"] for r in db.tag_counts(self.conn)}
        self.assertEqual(counts, {"ai": 2, "health": 1})

    def test_inactive_domains_are_hidden(self):
        db.add_domain(self.conn, "gone.io")
        self.conn.execute("UPDATE watchlist SET active = 0 WHERE domain = 'gone.io'")
        self.conn.commit()
        self.assertEqual(db.watchlist(self.conn), [])
        self.assertEqual(len(db.watchlist(self.conn, active_only=False)), 1)


class TestChecksAndTransitions(TempDbCase):
    def setUp(self):
        super().setUp()
        db.add_domain(self.conn, "loft.app", tag="brandable")

    def test_first_check_is_not_a_transition(self):
        self.assertIsNone(db.record_check(self.conn, "loft.app", REGISTERED, "rdap"))
        self.assertEqual(db.recent_transitions(self.conn), [])

    def test_state_change_records_a_transition(self):
        db.record_check(self.conn, "loft.app", REGISTERED, "rdap")
        prior = db.record_check(self.conn, "loft.app", DYING, "rdap")
        self.assertEqual(prior, REGISTERED)
        transitions = db.recent_transitions(self.conn)
        self.assertEqual(len(transitions), 1)
        self.assertEqual(transitions[0]["from_state"], REGISTERED)
        self.assertEqual(transitions[0]["to_state"], DYING)

    def test_same_state_is_not_a_transition(self):
        db.record_check(self.conn, "loft.app", REGISTERED, "rdap")
        self.assertIsNone(db.record_check(self.conn, "loft.app", REGISTERED, "rdap"))
        self.assertEqual(db.recent_transitions(self.conn), [])

    def test_unknown_does_not_manufacture_transitions(self):
        """A registry blip must not fire a REGISTERED -> UNKNOWN -> REGISTERED alarm."""
        db.record_check(self.conn, "loft.app", REGISTERED, "rdap")
        self.assertIsNone(db.record_check(self.conn, "loft.app", UNKNOWN, "rdap", error="HTTP 503"))
        self.assertIsNone(db.record_check(self.conn, "loft.app", REGISTERED, "rdap"))
        self.assertEqual(db.recent_transitions(self.conn), [])

    def test_lists_are_stored_sorted_and_joined(self):
        db.record_check(
            self.conn, "loft.app", REGISTERED, "rdap",
            epp_statuses=["server hold", "pending delete"],
            nameservers=["ns2.x.com", "ns1.x.com"],
        )
        row = db.latest_check(self.conn, "loft.app")
        self.assertEqual(row["epp_statuses"], "pending delete,server hold")
        self.assertEqual(row["nameservers"], "ns1.x.com,ns2.x.com")

    def test_latest_check_wins_on_same_timestamp(self):
        db.record_check(self.conn, "loft.app", REGISTERED, "rdap")
        db.record_check(self.conn, "loft.app", DYING, "rdap")
        self.assertEqual(db.latest_check(self.conn, "loft.app")["state"], DYING)


class TestStaleness(TempDbCase):
    def test_never_checked_is_stale(self):
        db.add_domain(self.conn, "new.io")
        self.assertEqual(db.stale_domains(self.conn), ["new.io"])

    def test_fresh_check_is_not_stale(self):
        db.add_domain(self.conn, "fresh.io")
        db.record_check(self.conn, "fresh.io", REGISTERED, "rdap")
        self.assertEqual(db.stale_domains(self.conn), [])

    def test_old_check_is_stale_again(self):
        db.add_domain(self.conn, "old.io")
        with self.conn:
            self.conn.execute(
                "INSERT INTO checks (domain, checked_at, state, lookup_source) VALUES (?,?,?,?)",
                ("old.io", ago(hours=30), REGISTERED, "rdap"),
            )
        self.assertEqual(db.stale_domains(self.conn), ["old.io"])

    def test_freshness_window_is_configurable(self):
        db.add_domain(self.conn, "mid.io")
        with self.conn:
            self.conn.execute(
                "INSERT INTO checks (domain, checked_at, state, lookup_source) VALUES (?,?,?,?)",
                ("mid.io", ago(hours=6), REGISTERED, "rdap"),
            )
        self.assertEqual(db.stale_domains(self.conn, hours=24), [])
        self.assertEqual(db.stale_domains(self.conn, hours=1), ["mid.io"])


class TestValuations(TempDbCase):
    def setUp(self):
        super().setUp()
        db.add_domain(self.conn, "yieldbot.io", tag="fintech", max_bid_usd=800)

    def test_record_and_read_back(self):
        db.record_valuation(
            self.conn, "yieldbot.io", score=78, low_usd=1200, high_usd=4000,
            model="claude-sonnet-5", rationale="clean fintech compound",
        )
        row = db.latest_valuation(self.conn, "yieldbot.io")
        self.assertEqual(row["score"], 78)
        self.assertEqual(row["model"], "claude-sonnet-5")

    def test_latest_valuation_is_the_newest(self):
        db.record_valuation(self.conn, "yieldbot.io", 50, 100, 200, "m")
        db.record_valuation(self.conn, "yieldbot.io", 78, 1200, 4000, "m")
        self.assertEqual(db.latest_valuation(self.conn, "yieldbot.io")["score"], 78)

    def test_valuations_today_counts_only_today(self):
        db.record_valuation(self.conn, "yieldbot.io", 78, 1200, 4000, "m")
        with self.conn:
            self.conn.execute(
                "INSERT INTO valuations (domain, valued_at, score, low_usd, high_usd, model) "
                "VALUES (?,?,?,?,?,?)",
                ("yieldbot.io", ago(days=2), 60, 100, 500, "m"),
            )
        self.assertEqual(db.valuations_today(self.conn), 1)

    def test_domains_needing_valuation(self):
        db.add_domain(self.conn, "unvalued.io")
        self.assertIn("unvalued.io", db.domains_needing_valuation(self.conn))
        db.record_valuation(self.conn, "unvalued.io", 40, 50, 100, "m")
        self.assertNotIn("unvalued.io", db.domains_needing_valuation(self.conn))


class TestSnapshot(TempDbCase):
    def test_joins_latest_check_and_valuation_sorted_by_score(self):
        db.add_domain(self.conn, "low.io", tag="ai")
        db.add_domain(self.conn, "high.io", tag="ai")
        db.record_check(self.conn, "low.io", REGISTERED, "rdap")
        db.record_check(self.conn, "high.io", AVAILABLE, "rdap")
        db.record_valuation(self.conn, "low.io", 30, 50, 100, "m")
        db.record_valuation(self.conn, "high.io", 90, 5000, 20000, "m")

        snapshot = db.current_snapshot(self.conn)
        self.assertEqual([r["domain"] for r in snapshot], ["high.io", "low.io"])
        self.assertEqual(snapshot[0]["state"], AVAILABLE)
        self.assertEqual(snapshot[0]["high_usd"], 20000)

    def test_unchecked_domain_reports_unknown_not_available(self):
        db.add_domain(self.conn, "never.io")
        snapshot = db.current_snapshot(self.conn)
        self.assertEqual(snapshot[0]["state"], UNKNOWN)
        self.assertIsNone(snapshot[0]["score"])


if __name__ == "__main__":
    unittest.main()
