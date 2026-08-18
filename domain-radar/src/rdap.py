"""RDAP lookups with a WHOIS fallback.

The network layer is deliberately thin. All state classification lives in the
pure functions `classify_rdap` and `classify_whois`, which take already-fetched
data plus an explicit `now`. That is the whole testable surface, and it is what
`tests/test_rdap.py` exercises against recorded fixtures.

Design principle 3, restated in code: an unreachable registry yields UNKNOWN,
never AVAILABLE. A false AVAILABLE is the one bug that costs real money.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

import requests

from . import config
from .states import AVAILABLE, DYING, DYING_STATUSES, EXPIRING_SOON, REGISTERED, UNKNOWN

log = logging.getLogger(__name__)

IANA_BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
BOOTSTRAP_TTL = timedelta(days=7)

# TLDs whose RDAP is absent or unreliable enough that we do not trust it.
# Anything added here is checked by WHOIS only. Do not remove an entry without
# confirming the registry returns a correct 404 for an unregistered name.
WHOIS_ONLY_TLDS = frozenset({"co", "nl", "br"})


class LookupError_(Exception):
    """A lookup that could not be completed. Never means 'available'."""


@dataclass
class DomainFacts:
    domain: str
    state: str
    lookup_source: str
    registrar: str | None = None
    created_date: str | None = None
    expiry_date: str | None = None
    epp_statuses: list[str] = field(default_factory=list)
    nameservers: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def days_to_expiry(self) -> int | None:
        parsed = _parse_date(self.expiry_date)
        if parsed is None:
            return None
        return (parsed - datetime.now(timezone.utc)).days


# --- date and status helpers -------------------------------------------------


def _parse_date(value: Any) -> datetime | None:
    """Best-effort parse of the date shapes RDAP and WHOIS actually emit."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (list, tuple)):
        for item in value:
            parsed = _parse_date(item)
            if parsed is not None:
                return parsed
        return None
    text = str(value).strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%b-%Y", "%Y.%m.%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    log.debug("unparseable date %r", value)
    return None


def _iso(value: Any) -> str | None:
    parsed = _parse_date(value)
    return parsed.isoformat(timespec="seconds") if parsed else None


def _normalize_statuses(statuses: Any) -> list[str]:
    if statuses is None:
        return []
    if isinstance(statuses, str):
        statuses = [statuses]
    out = []
    for status in statuses:
        if not status:
            continue
        # WHOIS often appends an ICANN URL: "clientTransferProhibited https://icann.org/epp#..."
        text = str(status).split(" http")[0].strip().lower()
        if text:
            out.append(text)
    return out


def _is_dying(statuses: Iterable[str]) -> bool:
    return any(s.replace("_", " ").replace("-", " ") in DYING_STATUSES or s in DYING_STATUSES
               for s in statuses)


def _state_from_registration(
    statuses: Iterable[str], expiry: datetime | None, now: datetime
) -> str:
    if _is_dying(statuses):
        return DYING
    if expiry is not None and expiry - now <= timedelta(days=config.EXPIRING_SOON_DAYS):
        return EXPIRING_SOON
    return REGISTERED


# --- pure classifiers --------------------------------------------------------


def classify_rdap(
    domain: str, status_code: int, payload: dict[str, Any] | None, now: datetime | None = None
) -> DomainFacts:
    """Turn an RDAP HTTP response into DomainFacts. No network access."""
    now = now or datetime.now(timezone.utc)

    if status_code == 404:
        return DomainFacts(domain=domain, state=AVAILABLE, lookup_source="rdap")

    if status_code != 200 or not isinstance(payload, dict):
        return DomainFacts(
            domain=domain,
            state=UNKNOWN,
            lookup_source="rdap",
            error=f"unexpected RDAP response: HTTP {status_code}",
        )

    # A 200 with an errorCode body is how some registries signal 'not found'.
    if "errorCode" in payload and payload.get("objectClassName") != "domain":
        code = payload.get("errorCode")
        if code == 404:
            return DomainFacts(domain=domain, state=AVAILABLE, lookup_source="rdap")
        return DomainFacts(
            domain=domain,
            state=UNKNOWN,
            lookup_source="rdap",
            error=f"RDAP errorCode {code}: {payload.get('title')}",
        )

    statuses = _normalize_statuses(payload.get("status"))
    events = {
        str(e.get("eventAction", "")).lower(): e.get("eventDate")
        for e in payload.get("events") or []
        if isinstance(e, dict)
    }
    created = events.get("registration")
    expiry = events.get("expiration")

    return DomainFacts(
        domain=domain,
        state=_state_from_registration(statuses, _parse_date(expiry), now),
        lookup_source="rdap",
        registrar=_registrar_from_entities(payload.get("entities")),
        created_date=_iso(created),
        expiry_date=_iso(expiry),
        epp_statuses=statuses,
        nameservers=sorted(
            str(ns.get("ldhName", "")).lower()
            for ns in payload.get("nameservers") or []
            if isinstance(ns, dict) and ns.get("ldhName")
        ),
    )


def _registrar_from_entities(entities: Any) -> str | None:
    for entity in entities or []:
        if not isinstance(entity, dict):
            continue
        roles = [str(r).lower() for r in entity.get("roles") or []]
        if "registrar" not in roles:
            continue
        vcard = entity.get("vcardArray")
        if isinstance(vcard, list) and len(vcard) > 1 and isinstance(vcard[1], list):
            for prop in vcard[1]:
                if isinstance(prop, list) and len(prop) >= 4 and prop[0] == "fn":
                    return str(prop[3])
        if entity.get("handle"):
            return str(entity["handle"])
    return None


def classify_whois(
    domain: str, record: dict[str, Any] | None, now: datetime | None = None
) -> DomainFacts:
    """Turn a python-whois record into DomainFacts. No network access.

    An empty record, or one with no domain name and no expiry, means the
    registry has nothing on file, which is genuinely available.
    """
    now = now or datetime.now(timezone.utc)

    if not record:
        return DomainFacts(domain=domain, state=AVAILABLE, lookup_source="whois")

    has_identity = bool(record.get("domain_name"))
    expiry = _parse_date(record.get("expiration_date"))
    if not has_identity and expiry is None and not record.get("registrar"):
        return DomainFacts(domain=domain, state=AVAILABLE, lookup_source="whois")

    statuses = _normalize_statuses(record.get("status"))
    nameservers = record.get("name_servers") or []
    if isinstance(nameservers, str):
        nameservers = [nameservers]

    return DomainFacts(
        domain=domain,
        state=_state_from_registration(statuses, expiry, now),
        lookup_source="whois",
        registrar=(str(record["registrar"]) if record.get("registrar") else None),
        created_date=_iso(record.get("creation_date")),
        expiry_date=_iso(record.get("expiration_date")),
        epp_statuses=statuses,
        nameservers=sorted({str(ns).lower() for ns in nameservers if ns}),
    )


# --- bootstrap ---------------------------------------------------------------


def _load_cached_bootstrap() -> dict[str, Any] | None:
    path = config.BOOTSTRAP_PATH
    if not path.exists():
        return None
    age = datetime.now(timezone.utc) - datetime.fromtimestamp(
        path.stat().st_mtime, tz=timezone.utc
    )
    if age > BOOTSTRAP_TTL:
        log.info("RDAP bootstrap cache is %s old, refreshing", age)
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("unreadable bootstrap cache (%s), refetching", exc)
        return None


def build_tld_map(bootstrap: dict[str, Any]) -> dict[str, str]:
    """Flatten IANA's services array into {tld: rdap_base_url}."""
    mapping: dict[str, str] = {}
    for service in bootstrap.get("services") or []:
        if len(service) < 2:
            continue
        tlds, urls = service[0], service[1]
        base = next((u for u in urls if str(u).startswith("https://")), None) or (
            urls[0] if urls else None
        )
        if not base:
            continue
        for tld in tlds:
            mapping[str(tld).lower()] = str(base).rstrip("/") + "/"
    return mapping


def load_tld_map(session: requests.Session | None = None) -> dict[str, str]:
    """Return {tld: rdap_base_url}, using the on-disk cache when it is fresh."""
    bootstrap = _load_cached_bootstrap()
    if bootstrap is None:
        sess = session or _session()
        response = sess.get(IANA_BOOTSTRAP_URL, timeout=config.HTTP_TIMEOUT)
        response.raise_for_status()
        bootstrap = response.json()
        config.BOOTSTRAP_PATH.parent.mkdir(parents=True, exist_ok=True)
        config.BOOTSTRAP_PATH.write_text(json.dumps(bootstrap))
        log.info("refreshed RDAP bootstrap from IANA")
    return build_tld_map(bootstrap)


# --- network -----------------------------------------------------------------


def _session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/rdap+json"})
    return session


def tld_of(domain: str) -> str:
    return domain.strip().lower().rsplit(".", 1)[-1]


def _get_with_backoff(
    session: requests.Session, url: str, attempts: int = 4
) -> requests.Response:
    """GET with exponential backoff on 429/5xx. Raises on exhaustion."""
    delay = 1.0
    last: requests.Response | None = None
    for attempt in range(attempts):
        response = session.get(url, timeout=config.HTTP_TIMEOUT, allow_redirects=True)
        if response.status_code not in (429, 500, 502, 503, 504):
            return response
        last = response
        if attempt < attempts - 1:
            retry_after = response.headers.get("Retry-After")
            wait = float(retry_after) if retry_after and retry_after.isdigit() else delay
            log.warning("HTTP %s from %s, retrying in %.1fs", response.status_code, url, wait)
            time.sleep(wait)
            delay *= 2
    raise LookupError_(
        f"RDAP gave up after {attempts} attempts: HTTP {last.status_code if last else '?'}"
    )


def lookup_rdap(domain: str, session: requests.Session | None = None) -> DomainFacts:
    sess = session or _session()
    tld = tld_of(domain)
    tld_map = load_tld_map(sess)
    base = tld_map.get(tld)
    if not base:
        raise LookupError_(f"no RDAP service published for .{tld}")
    response = _get_with_backoff(sess, f"{base}domain/{domain}")
    payload: dict[str, Any] | None = None
    if response.status_code == 200 or response.content:
        try:
            payload = response.json()
        except ValueError:
            payload = None
    return classify_rdap(domain, response.status_code, payload)


def lookup_whois(domain: str) -> DomainFacts:
    try:
        import whois  # imported lazily so RDAP-only runs need no WHOIS dependency
    except ImportError as exc:  # pragma: no cover - environment problem, not logic
        raise LookupError_(f"python-whois not installed: {exc}") from exc

    try:
        record = whois.whois(domain)
    except Exception as exc:
        # python-whois raises PywhoisError for "no match", but also for timeouts
        # and parse failures. Only a clear no-match may be read as available.
        message = str(exc).lower()
        if "no match" in message or "not found" in message or "no data found" in message:
            return DomainFacts(domain=domain, state=AVAILABLE, lookup_source="whois")
        raise LookupError_(f"WHOIS failed: {exc}") from exc

    return classify_whois(domain, dict(record) if record else None)


def lookup(domain: str, session: requests.Session | None = None) -> DomainFacts:
    """Check one domain. Returns UNKNOWN with an error rather than raising."""
    domain = domain.strip().lower()
    tld = tld_of(domain)

    if tld in WHOIS_ONLY_TLDS:
        try:
            return lookup_whois(domain)
        except LookupError_ as exc:
            return DomainFacts(domain=domain, state=UNKNOWN, lookup_source="whois", error=str(exc))

    try:
        facts = lookup_rdap(domain, session=session)
    except (LookupError_, requests.RequestException) as exc:
        log.warning("RDAP failed for %s (%s), falling back to WHOIS", domain, exc)
        try:
            return lookup_whois(domain)
        except LookupError_ as whois_exc:
            return DomainFacts(
                domain=domain,
                state=UNKNOWN,
                lookup_source="rdap+whois",
                error=f"RDAP: {exc} | WHOIS: {whois_exc}",
            )

    # A registry that answers but tells us nothing is not evidence of anything.
    if facts.state == UNKNOWN:
        log.warning("RDAP inconclusive for %s (%s), trying WHOIS", domain, facts.error)
        try:
            fallback = lookup_whois(domain)
            fallback.lookup_source = "rdap->whois"
            return fallback
        except LookupError_ as whois_exc:
            facts.error = f"{facts.error} | WHOIS: {whois_exc}"
    return facts
