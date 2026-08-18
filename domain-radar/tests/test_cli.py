"""End-to-end CLI wiring, with the network and the API stubbed out.

This is the test that would have caught the Perplexity-to-local breakage: it runs
add -> scan -> valuate -> digest -> report through the real argument parser and
the real database, replacing only the two things that leave the machine.
"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src import cli, config, db, rdap
from src.states import AVAILABLE, DYING, REGISTERED, UNKNOWN
from tests.test_valuate import PAYLOAD, StubClient

FAKE_REGISTRY = {
    "yieldbot.io": rdap.DomainFacts("yieldbot.io", AVAILABLE, "rdap"),
    "loft.app": rdap.DomainFacts(
        "loft.app", DYING, "rdap", registrar="Google LLC", epp_statuses=["pending delete"]
    ),
    "example.com": rdap.DomainFacts(
        "example.com", REGISTERED, "rdap", expiry_date="2031-08-13T04:00:00+00:00"
    ),
    "broken.io": rdap.DomainFacts("broken.io", UNKNOWN, "rdap+whois", error="HTTP 503"),
}


def fake_lookup(domain, session=None):
    return FAKE_REGISTRY[domain]


class TestCliEndToEnd(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self._patches = [
            mock.patch.object(config, "DB_PATH", tmp / "radar.db"),
            mock.patch.object(config, "DATA_DIR", tmp / "data"),
            mock.patch.object(config, "LOG_DIR", tmp / "logs"),
            mock.patch.object(config, "LOOKUP_SPACING_SECONDS", 0.0),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()
        self._tmp.cleanup()

    def run_cli(self, *argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(list(argv))
        return code, buffer.getvalue()

    def test_full_daily_cycle(self):
        code, out = self.run_cli("add", "yieldbot.io", "loft.app", "example.com", "broken.io",
                                "--tag", "brandable", "--max-bid", "500")
        self.assertEqual(code, 0)
        self.assertIn("4 added", out)

        with mock.patch.object(rdap, "lookup", fake_lookup):
            code, out = self.run_cli("scan")
        self.assertEqual(code, 0)
        self.assertIn("yieldbot.io: AVAILABLE", out)
        self.assertIn("loft.app: DYING", out)
        self.assertIn("WARNING: 1 lookup(s) failed", out)

        with mock.patch.object(cli.valuate, "_client", lambda: StubClient()):
            code, out = self.run_cli("valuate")
        self.assertEqual(code, 0)
        self.assertIn("4 valued, 0 failed", out)

        code, out = self.run_cli("digest")
        self.assertEqual(code, 0)
        self.assertIn("## Catchable now (2)", out)
        self.assertIn("## Lookup failures (1)", out)

        code, out = self.run_cli("digest", "--notify")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("2 catchable"))

        code, out = self.run_cli("report")
        self.assertEqual(code, 0)
        self.assertIn("yieldbot.io", out)

        code, out = self.run_cli("list", "--tags")
        self.assertEqual(code, 0)
        self.assertIn("brandable", out)

    def test_scan_skips_fresh_domains(self):
        self.run_cli("add", "yieldbot.io")
        with mock.patch.object(rdap, "lookup", fake_lookup):
            self.run_cli("scan")
            code, out = self.run_cli("scan")
        self.assertEqual(code, 0)
        self.assertIn("nothing to scan", out)

    def test_scan_all_forces_a_recheck(self):
        self.run_cli("add", "yieldbot.io")
        with mock.patch.object(rdap, "lookup", fake_lookup):
            self.run_cli("scan")
            code, out = self.run_cli("scan", "--all")
        self.assertIn("scanning 1 domains", out)

    def test_scan_records_a_transition(self):
        self.run_cli("add", "loft.app")
        registered = rdap.DomainFacts("loft.app", REGISTERED, "rdap")
        with mock.patch.object(rdap, "lookup", lambda d, session=None: registered):
            self.run_cli("scan")
        with mock.patch.object(rdap, "lookup", fake_lookup):
            code, out = self.run_cli("scan", "--all")
        self.assertIn("was REGISTERED", out)
        self.assertIn("1 state change(s) recorded", out)

    def test_valuate_reports_budget_exhaustion(self):
        self.run_cli("add", "yieldbot.io", "loft.app")
        with mock.patch.object(config, "DAILY_VALUATION_BUDGET", 1), \
             mock.patch.object(cli.valuate, "_client", lambda: StubClient()):
            self.run_cli("valuate", "yieldbot.io")
            code, _ = self.run_cli("valuate", "loft.app")
        self.assertEqual(code, 1)

    def test_all_runs_the_whole_pipeline(self):
        self.run_cli("add", "yieldbot.io", "loft.app")
        with mock.patch.object(rdap, "lookup", fake_lookup), \
             mock.patch.object(cli.valuate, "_client", lambda: StubClient()):
            code, out = self.run_cli("all")
        self.assertEqual(code, 0)
        self.assertIn("scanning 2 domains", out)
        self.assertIn("2 valued", out)
        self.assertIn("# Domain radar", out)

    def test_report_on_empty_watchlist(self):
        code, out = self.run_cli("report")
        self.assertEqual(code, 0)
        self.assertIn("watchlist is empty", out)

    def test_snapshot_export(self):
        import report_snapshot

        self.run_cli("add", "yieldbot.io", "--tag", "fintech")
        with mock.patch.object(rdap, "lookup", fake_lookup):
            self.run_cli("scan")
        with mock.patch.object(config, "REPORT_PATH", config.DATA_DIR / "current_report.json"):
            config.ensure_dirs()
            with redirect_stdout(io.StringIO()):
                report_snapshot.main()
            report = json.loads(config.REPORT_PATH.read_text())
        self.assertEqual(report["counts"]["available"], 1)
        self.assertEqual(report["tags"], {"fintech": 1})
        self.assertEqual(report["daily_valuation_budget"], config.DAILY_VALUATION_BUDGET)

    def test_seed_is_idempotent(self):
        import seed_watchlist

        with redirect_stdout(io.StringIO()):
            seed_watchlist.main()
        conn = db.connect()
        try:
            first = len(db.watchlist(conn))
        finally:
            conn.close()
        with redirect_stdout(io.StringIO()) as second_run:
            seed_watchlist.main()
        conn = db.connect()
        try:
            self.assertEqual(len(db.watchlist(conn)), first)
        finally:
            conn.close()
        self.assertIn(f"{first} already present", second_run.getvalue())


if __name__ == "__main__":
    unittest.main()
