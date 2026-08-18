"""Tests for the RDAP/WHOIS classifiers.

These run offline against recorded fixtures. The point is the guarantee in
design principle 3: a registered domain must never classify as AVAILABLE, and a
failed lookup must never classify as AVAILABLE either.
"""

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src import rdap
from src.states import AVAILABLE, DYING, EXPIRING_SOON, REGISTERED, UNKNOWN

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 8, 18, 12, 0, 0, tzinfo=timezone.utc)


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class TestClassifyRdap(unittest.TestCase):
    def test_404_means_available(self):
        facts = rdap.classify_rdap("nothinghere.io", 404, None, now=NOW)
        self.assertEqual(facts.state, AVAILABLE)
        self.assertEqual(facts.lookup_source, "rdap")
        self.assertIsNone(facts.error)

    def test_200_with_errorcode_404_means_available(self):
        facts = rdap.classify_rdap(
            "nothinghere.io", 200, fixture("rdap_notfound_body.json"), now=NOW
        )
        self.assertEqual(facts.state, AVAILABLE)

    def test_registered_domain_is_registered(self):
        facts = rdap.classify_rdap("example.com", 200, fixture("rdap_registered.json"), now=NOW)
        self.assertEqual(facts.state, REGISTERED)
        self.assertEqual(facts.registrar, "MarkMonitor Inc.")
        self.assertEqual(facts.created_date, "1995-08-14T04:00:00+00:00")
        self.assertEqual(facts.expiry_date, "2031-08-13T04:00:00+00:00")
        self.assertEqual(facts.nameservers, ["ns1.example.com", "ns2.example.com"])
        self.assertIn("client transfer prohibited", facts.epp_statuses)

    def test_pending_delete_is_dying(self):
        facts = rdap.classify_rdap("loft.app", 200, fixture("rdap_dying.json"), now=NOW)
        self.assertEqual(facts.state, DYING)
        self.assertEqual(facts.registrar, "Google LLC")

    def test_camelcase_redemption_period_is_dying(self):
        """Registries differ on spacing and case; both spellings must land on DYING."""
        facts = rdap.classify_rdap("rxbot.io", 200, fixture("rdap_redemption.json"), now=NOW)
        self.assertEqual(facts.state, DYING)

    def test_near_expiry_is_expiring_soon(self):
        facts = rdap.classify_rdap("orbit.co", 200, fixture("rdap_expiring_soon.json"), now=NOW)
        self.assertEqual(facts.state, EXPIRING_SOON)

    def test_registrar_falls_back_to_handle(self):
        facts = rdap.classify_rdap("orbit.co", 200, fixture("rdap_expiring_soon.json"), now=NOW)
        self.assertEqual(facts.registrar, "1068")

    def test_far_expiry_is_not_expiring_soon(self):
        payload = fixture("rdap_expiring_soon.json")
        payload["events"] = [{"eventAction": "expiration", "eventDate": "2030-01-01T00:00:00Z"}]
        facts = rdap.classify_rdap("orbit.co", 200, payload, now=NOW)
        self.assertEqual(facts.state, REGISTERED)

    def test_dying_beats_expiring_soon(self):
        """A name in pendingDelete is catchable, not merely 'expiring'."""
        payload = fixture("rdap_dying.json")
        payload["events"] = [{"eventAction": "expiration", "eventDate": "2026-08-20T00:00:00Z"}]
        facts = rdap.classify_rdap("loft.app", 200, payload, now=NOW)
        self.assertEqual(facts.state, DYING)

    def test_server_error_is_unknown_not_available(self):
        for status in (403, 429, 500, 503):
            with self.subTest(status=status):
                facts = rdap.classify_rdap("zap.io", status, None, now=NOW)
                self.assertEqual(facts.state, UNKNOWN)
                self.assertIsNotNone(facts.error)

    def test_200_with_non_404_errorcode_is_unknown(self):
        facts = rdap.classify_rdap("zap.io", 200, fixture("rdap_ratelimited_body.json"), now=NOW)
        self.assertEqual(facts.state, UNKNOWN)
        self.assertIn("429", facts.error)

    def test_garbage_payload_is_unknown(self):
        for payload in (None, [], "not json", 42):
            with self.subTest(payload=payload):
                facts = rdap.classify_rdap("zap.io", 200, payload, now=NOW)
                self.assertEqual(facts.state, UNKNOWN)

    def test_missing_events_still_classifies(self):
        facts = rdap.classify_rdap("bare.io", 200, {"objectClassName": "domain"}, now=NOW)
        self.assertEqual(facts.state, REGISTERED)
        self.assertIsNone(facts.expiry_date)


class TestClassifyWhois(unittest.TestCase):
    def test_empty_record_is_available(self):
        for record in (None, {}):
            with self.subTest(record=record):
                facts = rdap.classify_whois("nothinghere.co", record, now=NOW)
                self.assertEqual(facts.state, AVAILABLE)

    def test_record_with_no_identity_is_available(self):
        facts = rdap.classify_whois(
            "nothinghere.co", {"domain_name": None, "registrar": None}, now=NOW
        )
        self.assertEqual(facts.state, AVAILABLE)

    def test_registered_record(self):
        facts = rdap.classify_whois(
            "orbit.co",
            {
                "domain_name": "ORBIT.CO",
                "registrar": "GoDaddy.com, LLC",
                "creation_date": datetime(2014, 8, 30, tzinfo=timezone.utc),
                "expiration_date": datetime(2030, 8, 30, tzinfo=timezone.utc),
                "status": ["clientTransferProhibited https://icann.org/epp#clientTransferProhibited"],
                "name_servers": ["NS1.GODADDY.COM", "ns2.godaddy.com"],
            },
            now=NOW,
        )
        self.assertEqual(facts.state, REGISTERED)
        self.assertEqual(facts.registrar, "GoDaddy.com, LLC")
        self.assertEqual(facts.epp_statuses, ["clienttransferprohibited"])
        self.assertEqual(facts.nameservers, ["ns1.godaddy.com", "ns2.godaddy.com"])

    def test_whois_dying_status(self):
        facts = rdap.classify_whois(
            "dying.co",
            {"domain_name": "DYING.CO", "status": "redemptionPeriod"},
            now=NOW,
        )
        self.assertEqual(facts.state, DYING)

    def test_whois_list_of_dates_takes_first_parseable(self):
        facts = rdap.classify_whois(
            "orbit.co",
            {
                "domain_name": "ORBIT.CO",
                "expiration_date": [
                    datetime(2026, 9, 1, tzinfo=timezone.utc),
                    datetime(2026, 9, 2, tzinfo=timezone.utc),
                ],
            },
            now=NOW,
        )
        self.assertEqual(facts.state, EXPIRING_SOON)

    def test_registered_without_expiry_is_not_available(self):
        """Some ccTLD WHOIS omits expiry. That is not evidence of availability."""
        facts = rdap.classify_whois("held.nl", {"domain_name": "held.nl"}, now=NOW)
        self.assertEqual(facts.state, REGISTERED)


class TestDateParsing(unittest.TestCase):
    def test_formats(self):
        cases = {
            "2026-08-30T00:00:00Z": datetime(2026, 8, 30, tzinfo=timezone.utc),
            "2026-08-30 00:00:00": datetime(2026, 8, 30, tzinfo=timezone.utc),
            "2026-08-30": datetime(2026, 8, 30, tzinfo=timezone.utc),
            "30-Aug-2026": datetime(2026, 8, 30, tzinfo=timezone.utc),
            "2026.08.30": datetime(2026, 8, 30, tzinfo=timezone.utc),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(rdap._parse_date(text), expected)

    def test_naive_datetime_gets_utc(self):
        self.assertEqual(
            rdap._parse_date(datetime(2026, 8, 30)),
            datetime(2026, 8, 30, tzinfo=timezone.utc),
        )

    def test_unparseable_returns_none(self):
        for value in (None, "", "  ", "not a date", []):
            with self.subTest(value=value):
                self.assertIsNone(rdap._parse_date(value))


class TestBootstrap(unittest.TestCase):
    def test_build_tld_map(self):
        mapping = rdap.build_tld_map(fixture("iana_bootstrap.json"))
        self.assertEqual(mapping["com"], "https://rdap.verisign.com/com/v1/")
        self.assertEqual(mapping["net"], "https://rdap.verisign.com/com/v1/")
        self.assertEqual(mapping["io"], "https://rdap.nic.io/")
        self.assertEqual(mapping["app"], "https://www.registry.google/rdap/")

    def test_prefers_https_and_normalizes_trailing_slash(self):
        mapping = rdap.build_tld_map(
            {"services": [[["test"], ["http://plain.test/rdap", "https://secure.test/rdap"]]]}
        )
        self.assertEqual(mapping["test"], "https://secure.test/rdap/")

    def test_falls_back_to_non_https_when_that_is_all_there_is(self):
        mapping = rdap.build_tld_map(fixture("iana_bootstrap.json"))
        self.assertEqual(mapping["legacy"], "http://rdap.example-legacy.test/")

    def test_malformed_services_are_skipped(self):
        mapping = rdap.build_tld_map({"services": [[["a"]], [], [["b"], []]]})
        self.assertEqual(mapping, {})


class TestWhoisOnlyTlds(unittest.TestCase):
    def test_doc_specified_tlds_are_whois_only(self):
        for tld in ("co", "nl", "br"):
            self.assertIn(tld, rdap.WHOIS_ONLY_TLDS)

    def test_tld_of(self):
        self.assertEqual(rdap.tld_of("Sub.Example.CO"), "co")
        self.assertEqual(rdap.tld_of(" zap.io "), "io")


if __name__ == "__main__":
    unittest.main()
