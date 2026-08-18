"""Tests for valuation plumbing, using a stub client.

No network, no API key, no spend. What matters here is that the daily budget
guard actually stops the loop, that a malformed or refused response fails the
one domain rather than the whole run, and that the request carries the model and
schema we think it does.
"""

import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

import anthropic

from src import config, db, valuate

PAYLOAD = {
    "score": 78,
    "low_usd": 1200,
    "high_usd": 4000,
    "rationale": "Clean two-syllable fintech compound in a strong TLD.",
    "comps": ["yield.com $85k 2022"],
}


class StubClient:
    """Stands in for anthropic.Anthropic, recording the calls it receives."""

    def __init__(self, payloads=None, error=None, stop_reason="end_turn"):
        self.calls = []
        self._payloads = list(payloads) if payloads is not None else None
        self._error = error
        self._stop_reason = stop_reason
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        if self._payloads is not None:
            body = self._payloads.pop(0)
        else:
            body = json.dumps(PAYLOAD)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=body)],
            stop_reason=self._stop_reason,
            stop_details=None,
        )


class TestPrompt(unittest.TestCase):
    def test_bare_prompt(self):
        self.assertEqual(valuate.build_prompt("zap.io"), "Value this domain: zap.io")

    def test_facts_are_folded_in(self):
        prompt = valuate.build_prompt(
            "loft.app",
            {"state": "DYING", "expiry_date": "2026-05-02", "registrar": "Google LLC",
             "epp_statuses": "pending delete", "tag": "brandable"},
        )
        for expected in ("DYING", "2026-05-02", "Google LLC", "pending delete", "brandable"):
            self.assertIn(expected, prompt)

    def test_missing_facts_are_skipped(self):
        prompt = valuate.build_prompt("zap.io", {"state": "AVAILABLE"})
        self.assertIn("AVAILABLE", prompt)
        self.assertNotIn("Registrar", prompt)


class TestValuateDomain(unittest.TestCase):
    def test_parses_a_valuation(self):
        client = StubClient()
        result = valuate.valuate_domain("yieldbot.io", client=client)
        self.assertEqual(result.score, 78)
        self.assertEqual(result.low_usd, 1200)
        self.assertEqual(result.high_usd, 4000)
        self.assertEqual(result.comps, ["yield.com $85k 2022"])
        self.assertEqual(result.model, config.VALUATION_MODEL)

    def test_request_shape(self):
        client = StubClient()
        valuate.valuate_domain("yieldbot.io", client=client)
        call = client.calls[0]
        self.assertEqual(call["model"], config.VALUATION_MODEL)
        self.assertEqual(call["thinking"], {"type": "adaptive"})
        self.assertEqual(
            call["output_config"]["format"]["schema"]["required"],
            ["score", "low_usd", "high_usd", "rationale", "comps"],
        )
        self.assertFalse(call["output_config"]["format"]["schema"]["additionalProperties"])

    def test_model_override(self):
        client = StubClient()
        valuate.valuate_domain("yieldbot.io", client=client, model="claude-opus-5")
        self.assertEqual(client.calls[0]["model"], "claude-opus-5")

    def test_swapped_bounds_are_corrected(self):
        client = StubClient(payloads=[json.dumps({**PAYLOAD, "low_usd": 4000, "high_usd": 1200})])
        result = valuate.valuate_domain("yieldbot.io", client=client)
        self.assertEqual((result.low_usd, result.high_usd), (1200, 4000))

    def test_refusal_raises(self):
        client = StubClient(stop_reason="refusal")
        with self.assertRaises(RuntimeError):
            valuate.valuate_domain("yieldbot.io", client=client)

    def test_malformed_json_raises(self):
        client = StubClient(payloads=["not json at all"])
        with self.assertRaises(json.JSONDecodeError):
            valuate.valuate_domain("yieldbot.io", client=client)


class TestCredentialGuard(unittest.TestCase):
    """The SDK constructs fine without a key and raises TypeError on first use.

    That failure mode is the whole point of the local-runtime work, so the guard
    that turns it into a readable error before any work starts is pinned here.
    """

    def test_missing_credential_raises_readable_error(self):
        stub = SimpleNamespace(api_key=None, auth_token=None, credentials=None)
        with unittest.mock.patch.object(anthropic, "Anthropic", lambda: stub):
            with self.assertRaises(RuntimeError) as ctx:
                valuate._client()
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))

    def test_api_key_is_accepted(self):
        stub = SimpleNamespace(api_key="sk-ant-test", auth_token=None, credentials=None)
        with unittest.mock.patch.object(anthropic, "Anthropic", lambda: stub):
            self.assertIs(valuate._client(), stub)

    def test_auth_token_is_accepted(self):
        stub = SimpleNamespace(api_key=None, auth_token="tok", credentials=None)
        with unittest.mock.patch.object(anthropic, "Anthropic", lambda: stub):
            self.assertIs(valuate._client(), stub)

    def test_stray_typeerror_fails_one_domain_not_the_run(self):
        client = StubClient(error=TypeError("Could not resolve authentication method"))
        with tempfile.TemporaryDirectory() as tmp:
            conn = db.connect(Path(tmp) / "t.db")
            try:
                db.add_domain(conn, "a.io")
                self.assertEqual(valuate.valuate_batch(conn, ["a.io"], client=client), (0, 1))
            finally:
                conn.close()


class TestBatchAndBudget(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self._tmp.name) / "t.db")
        for name in ("a.io", "b.io", "c.io"):
            db.add_domain(self.conn, name, tag="ai")
        self._budget = config.DAILY_VALUATION_BUDGET

    def tearDown(self):
        config.DAILY_VALUATION_BUDGET = self._budget
        self.conn.close()
        self._tmp.cleanup()

    def test_persists_each_valuation(self):
        client = StubClient()
        valued, failed = valuate.valuate_batch(self.conn, ["a.io", "b.io"], client=client)
        self.assertEqual((valued, failed), (2, 0))
        self.assertEqual(db.valuations_today(self.conn), 2)
        self.assertEqual(db.latest_valuation(self.conn, "a.io")["score"], 78)

    def test_comps_round_trip_as_json(self):
        valuate.valuate_batch(self.conn, ["a.io"], client=StubClient())
        stored = db.latest_valuation(self.conn, "a.io")["comps"]
        self.assertEqual(json.loads(stored), ["yield.com $85k 2022"])

    def test_empty_input_is_a_no_op(self):
        self.assertEqual(valuate.valuate_batch(self.conn, [], client=StubClient()), (0, 0))

    def test_budget_truncates_the_run(self):
        config.DAILY_VALUATION_BUDGET = 2
        client = StubClient()
        valued, failed = valuate.valuate_batch(
            self.conn, ["a.io", "b.io", "c.io"], client=client
        )
        self.assertEqual(valued, 2)
        self.assertEqual(len(client.calls), 2)

    def test_exhausted_budget_raises_before_spending(self):
        config.DAILY_VALUATION_BUDGET = 1
        client = StubClient()
        valuate.valuate_batch(self.conn, ["a.io"], client=client)
        with self.assertRaises(valuate.BudgetExhausted):
            valuate.valuate_batch(self.conn, ["b.io"], client=client)
        self.assertEqual(len(client.calls), 1)

    def test_one_bad_domain_does_not_sink_the_run(self):
        client = StubClient(payloads=["garbage", json.dumps(PAYLOAD)])
        valued, failed = valuate.valuate_batch(self.conn, ["a.io", "b.io"], client=client)
        self.assertEqual((valued, failed), (1, 1))
        self.assertIsNone(db.latest_valuation(self.conn, "a.io"))
        self.assertIsNotNone(db.latest_valuation(self.conn, "b.io"))

    def test_api_error_is_caught_per_domain(self):
        client = StubClient(
            error=anthropic.APIConnectionError(request=SimpleNamespace(url="x"))
        )
        valued, failed = valuate.valuate_batch(self.conn, ["a.io"], client=client)
        self.assertEqual((valued, failed), (0, 1))


if __name__ == "__main__":
    unittest.main()
