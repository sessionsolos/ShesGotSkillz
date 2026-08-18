"""Domain valuation via the Claude API.

Replaces the Perplexity-era `curl` subprocess, which relied on a proxy injecting
credentials. Auth now resolves the normal way: `anthropic.Anthropic()` picks up
ANTHROPIC_API_KEY (or ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile) with
no key ever written into the source.

Structured outputs do the schema enforcement, so there is no JSON-from-prose
parsing to go wrong.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

import anthropic

from . import config, db
from .states import UNKNOWN

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a domain investment analyst valuing single domain names \
for resale on the aftermarket.

Score 0-100 on resale potential to an end user (a company that would build on the \
name), not to another domainer. Anchor the scale:
- 90+: one-word dictionary .com, or a 3-letter .com
- 70-89: strong brandable in a hot TLD, or a short real word in .io/.ai
- 50-69: plausible product name, some awkwardness in spelling or length
- 30-49: invented and forgettable, or a good word in a weak TLD
- 0-29: hyphens, digits, trademark collisions, unpronounceable

low_usd and high_usd bound what the name would realistically fetch in a 12-month \
private sale or auction. Be honest about the floor: most brandables are worth \
under $500, and saying so is more useful than flattering the name.

Weigh: length, pronounceability, TLD strength for the implied vertical, whether \
the second-level string reads as one word, obvious trademark risk, and the \
plausible buyer pool. Name real comparable sales only when you actually recall \
them; an invented comp is worse than none."""

VALUATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "low_usd": {"type": "integer", "minimum": 0},
        "high_usd": {"type": "integer", "minimum": 0},
        "rationale": {
            "type": "string",
            "description": "Two sentences at most. What drives the score.",
        },
        "comps": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Recalled comparable sales, e.g. 'riff.com $42k 2021'. Empty if none.",
        },
    },
    "required": ["score", "low_usd", "high_usd", "rationale", "comps"],
    "additionalProperties": False,
}


class BudgetExhausted(Exception):
    """The daily valuation cap is spent. The guardrail is doing its job."""


@dataclass
class Valuation:
    domain: str
    score: int
    low_usd: int
    high_usd: int
    rationale: str
    comps: list[str]
    model: str


def build_prompt(domain: str, facts: dict[str, Any] | None = None) -> str:
    """Assemble the user turn. Registry facts sharpen the estimate when present."""
    lines = [f"Value this domain: {domain}"]
    if facts:
        state = facts.get("state") or UNKNOWN
        lines.append(f"Current registry state: {state}")
        if facts.get("expiry_date"):
            lines.append(f"Registration expires: {facts['expiry_date']}")
        if facts.get("registrar"):
            lines.append(f"Registrar: {facts['registrar']}")
        if facts.get("epp_statuses"):
            lines.append(f"EPP statuses: {facts['epp_statuses']}")
        if facts.get("tag"):
            lines.append(f"Hunt bucket it was filed under: {facts['tag']}")
    return "\n".join(lines)


NO_CREDENTIAL_MESSAGE = (
    "No Anthropic credential found. Export ANTHROPIC_API_KEY, or set "
    "ANTHROPIC_AUTH_TOKEN, or run `ant auth login`."
)


def _client() -> anthropic.Anthropic:
    """Build a client, failing fast when no credential resolves.

    The SDK constructor succeeds without a credential and raises a bare
    TypeError on the first request instead, which would surface halfway through
    a scan as an unhandled crash. Check up front so the message is readable and
    lands before any work is done.
    """
    client = anthropic.Anthropic()
    if not (client.api_key or client.auth_token or getattr(client, "credentials", None)):
        raise RuntimeError(NO_CREDENTIAL_MESSAGE)
    return client


def valuate_domain(
    domain: str,
    facts: dict[str, Any] | None = None,
    client: anthropic.Anthropic | None = None,
    model: str | None = None,
) -> Valuation:
    """One valuation call. Raises on API failure so the caller can decide whether to skip."""
    api = client or _client()
    model_id = model or config.VALUATION_MODEL

    try:
        response = api.messages.create(
            model=model_id,
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            thinking={"type": "adaptive"},
            output_config={
                "effort": "medium",
                "format": {"type": "json_schema", "schema": VALUATION_SCHEMA},
            },
            messages=[{"role": "user", "content": build_prompt(domain, facts)}],
        )
    except anthropic.NotFoundError as exc:
        raise RuntimeError(f"model {model_id!r} not available to this key: {exc}") from exc
    except anthropic.AuthenticationError as exc:
        raise RuntimeError(f"Anthropic auth rejected: {exc}") from exc

    if getattr(response, "stop_reason", None) == "refusal":
        detail = getattr(response, "stop_details", None)
        raise RuntimeError(f"valuation refused for {domain}: {detail}")

    text = next((b.text for b in response.content if b.type == "text"), None)
    if not text:
        raise RuntimeError(f"no text block in response for {domain}")

    data = json.loads(text)
    low, high = int(data["low_usd"]), int(data["high_usd"])
    if low > high:  # cheap sanity check; the schema cannot express cross-field rules
        low, high = high, low

    return Valuation(
        domain=domain,
        score=int(data["score"]),
        low_usd=low,
        high_usd=high,
        rationale=str(data["rationale"]).strip(),
        comps=[str(c) for c in data["comps"]],
        model=model_id,
    )


def valuate_batch(
    conn: sqlite3.Connection,
    domains: list[str],
    client: anthropic.Anthropic | None = None,
    model: str | None = None,
) -> tuple[int, int]:
    """Value each domain and persist the result.

    Stops cleanly once the daily cap is reached rather than partially spending
    past it. Returns (valued, failed).
    """
    if not domains:
        return (0, 0)

    spent = db.valuations_today(conn)
    remaining = config.DAILY_VALUATION_BUDGET - spent
    if remaining <= 0:
        raise BudgetExhausted(
            f"daily cap of {config.DAILY_VALUATION_BUDGET} valuations already spent today"
        )
    if len(domains) > remaining:
        log.warning(
            "budget allows %d more valuations today; %d domains requested, "
            "skipping the last %d until tomorrow",
            remaining,
            len(domains),
            len(domains) - remaining,
        )
        domains = domains[:remaining]

    api = client or _client()
    snapshot = {row["domain"]: row for row in db.current_snapshot(conn)}
    valued = failed = 0

    for domain in domains:
        try:
            result = valuate_domain(domain, facts=snapshot.get(domain), client=api, model=model)
        except (anthropic.APIError, RuntimeError, TypeError, ValueError, KeyError) as exc:
            log.error("valuation failed for %s: %s", domain, exc)
            failed += 1
            continue
        db.record_valuation(
            conn,
            domain=result.domain,
            score=result.score,
            low_usd=result.low_usd,
            high_usd=result.high_usd,
            model=result.model,
            rationale=result.rationale,
            comps=json.dumps(result.comps),
        )
        valued += 1
        log.info("%s scored %d ($%d-$%d)", domain, result.score, result.low_usd, result.high_usd)

    return (valued, failed)
