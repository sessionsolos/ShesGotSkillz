"""SQLite persistence for domain-radar.

Schema changes go in MIGRATIONS as a new (version, sql) pair. Never edit an entry
that has already shipped. `connect()` applies whatever is missing, so a fresh database
and an upgraded one converge on the same shape.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import config
from .states import UNKNOWN

# (version, statements). Applied in ascending order inside one transaction each.
MIGRATIONS: Sequence[tuple[int, tuple[str, ...]]] = (
    (
        1,
        (
            """
            CREATE TABLE IF NOT EXISTS watchlist (
                domain        TEXT PRIMARY KEY,
                tag           TEXT NOT NULL DEFAULT 'untagged',
                source        TEXT NOT NULL DEFAULT 'manual',
                max_bid_usd   INTEGER,
                notes         TEXT,
                active        INTEGER NOT NULL DEFAULT 1,
                added_at      TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS checks (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                domain        TEXT NOT NULL,
                checked_at    TEXT NOT NULL,
                state         TEXT NOT NULL,
                lookup_source TEXT NOT NULL,
                registrar     TEXT,
                created_date  TEXT,
                expiry_date   TEXT,
                epp_statuses  TEXT,
                nameservers   TEXT,
                error         TEXT,
                FOREIGN KEY (domain) REFERENCES watchlist(domain)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_checks_domain_time ON checks(domain, checked_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS valuations (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                domain        TEXT NOT NULL,
                valued_at     TEXT NOT NULL,
                score         INTEGER NOT NULL,
                low_usd       INTEGER NOT NULL,
                high_usd      INTEGER NOT NULL,
                rationale     TEXT,
                comps         TEXT,
                model         TEXT NOT NULL,
                FOREIGN KEY (domain) REFERENCES watchlist(domain)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_valuations_domain_time ON valuations(domain, valued_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_valuations_time ON valuations(valued_at)",
            """
            CREATE TABLE IF NOT EXISTS transitions (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                domain        TEXT NOT NULL,
                from_state    TEXT NOT NULL,
                to_state      TEXT NOT NULL,
                detected_at   TEXT NOT NULL,
                FOREIGN KEY (domain) REFERENCES watchlist(domain)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_transitions_time ON transitions(detected_at DESC)",
        ),
    ),
)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _schema_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return row[0] or 0


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations. Returns the resulting schema version."""
    current = _schema_version(conn)
    for version, statements in MIGRATIONS:
        if version <= current:
            continue
        with conn:
            for statement in statements:
                conn.execute(statement)
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
        current = version
    return current


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database, creating and migrating it if needed."""
    target = Path(path) if path is not None else config.DB_PATH
    if target.parent and str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


# --- watchlist ---------------------------------------------------------------


def add_domain(
    conn: sqlite3.Connection,
    domain: str,
    tag: str = "untagged",
    source: str = "manual",
    max_bid_usd: int | None = None,
    notes: str | None = None,
) -> bool:
    """Add a domain. Returns True if inserted, False if already present."""
    domain = domain.strip().lower()
    if not domain:
        raise ValueError("domain must be non-empty")
    cur = conn.execute(
        """
        INSERT INTO watchlist (domain, tag, source, max_bid_usd, notes, added_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(domain) DO NOTHING
        """,
        (domain, tag, source, max_bid_usd, notes, utcnow()),
    )
    conn.commit()
    return cur.rowcount > 0


def watchlist(conn: sqlite3.Connection, tag: str | None = None, active_only: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM watchlist WHERE 1=1"
    params: list[Any] = []
    if active_only:
        sql += " AND active = 1"
    if tag:
        sql += " AND tag = ?"
        params.append(tag)
    sql += " ORDER BY domain"
    return conn.execute(sql, params).fetchall()


def tag_counts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT tag, COUNT(*) AS n FROM watchlist WHERE active = 1 GROUP BY tag ORDER BY n DESC"
    ).fetchall()


# --- checks ------------------------------------------------------------------


def latest_check(conn: sqlite3.Connection, domain: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM checks WHERE domain = ? ORDER BY checked_at DESC, id DESC LIMIT 1",
        (domain,),
    ).fetchone()


def record_check(
    conn: sqlite3.Connection,
    domain: str,
    state: str,
    lookup_source: str,
    registrar: str | None = None,
    created_date: str | None = None,
    expiry_date: str | None = None,
    epp_statuses: Iterable[str] | None = None,
    nameservers: Iterable[str] | None = None,
    error: str | None = None,
) -> str | None:
    """Insert a check and log a transition if the state moved.

    Returns the previous state when a transition was recorded, else None.
    A move into or out of UNKNOWN records nothing. It means the lookup failed, and
    treating it as a real move would fire a false alarm every time a registry blips.
    """
    previous = latest_check(conn, domain)
    prior_state = previous["state"] if previous else None
    now = utcnow()
    with conn:
        conn.execute(
            """
            INSERT INTO checks (domain, checked_at, state, lookup_source, registrar,
                                created_date, expiry_date, epp_statuses, nameservers, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                domain,
                now,
                state,
                lookup_source,
                registrar,
                created_date,
                expiry_date,
                ",".join(sorted(epp_statuses)) if epp_statuses else None,
                ",".join(sorted(nameservers)) if nameservers else None,
                error,
            ),
        )
        real_move = (
            prior_state is not None
            and prior_state != state
            and UNKNOWN not in (prior_state, state)
        )
        if real_move:
            conn.execute(
                "INSERT INTO transitions (domain, from_state, to_state, detected_at) VALUES (?, ?, ?, ?)",
                (domain, prior_state, state, now),
            )
    return prior_state if real_move else None


def stale_domains(conn: sqlite3.Connection, hours: int | None = None) -> list[str]:
    """Active domains whose newest check is older than the freshness window."""
    window = config.CHECK_FRESHNESS_HOURS if hours is None else hours
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window)).isoformat(timespec="seconds")
    rows = conn.execute(
        """
        SELECT w.domain
        FROM watchlist w
        LEFT JOIN (
            SELECT domain, MAX(checked_at) AS last_checked FROM checks GROUP BY domain
        ) c ON c.domain = w.domain
        WHERE w.active = 1 AND (c.last_checked IS NULL OR c.last_checked < ?)
        ORDER BY w.domain
        """,
        (cutoff,),
    ).fetchall()
    return [r["domain"] for r in rows]


# --- valuations --------------------------------------------------------------


def record_valuation(
    conn: sqlite3.Connection,
    domain: str,
    score: int,
    low_usd: int,
    high_usd: int,
    model: str,
    rationale: str | None = None,
    comps: str | None = None,
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO valuations (domain, valued_at, score, low_usd, high_usd,
                                    rationale, comps, model)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (domain, utcnow(), score, low_usd, high_usd, rationale, comps, model),
        )


def latest_valuation(conn: sqlite3.Connection, domain: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM valuations WHERE domain = ? ORDER BY valued_at DESC, id DESC LIMIT 1",
        (domain,),
    ).fetchone()


def valuations_today(conn: sqlite3.Connection) -> int:
    """Count of valuations written today (UTC). Backs the daily spend cap."""
    today = datetime.now(timezone.utc).date().isoformat()
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM valuations WHERE substr(valued_at, 1, 10) = ?", (today,)
    ).fetchone()
    return row["n"]


def domains_needing_valuation(conn: sqlite3.Connection, hours: int | None = None) -> list[str]:
    """Active domains with a fresh check but no valuation inside the same window."""
    window = config.CHECK_FRESHNESS_HOURS if hours is None else hours
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window)).isoformat(timespec="seconds")
    rows = conn.execute(
        """
        SELECT w.domain
        FROM watchlist w
        LEFT JOIN (
            SELECT domain, MAX(valued_at) AS last_valued FROM valuations GROUP BY domain
        ) v ON v.domain = w.domain
        WHERE w.active = 1 AND (v.last_valued IS NULL OR v.last_valued < ?)
        ORDER BY w.domain
        """,
        (cutoff,),
    ).fetchall()
    return [r["domain"] for r in rows]


# --- reporting ---------------------------------------------------------------


def current_snapshot(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """One row per active domain: newest check joined to newest valuation."""
    rows = conn.execute(
        """
        SELECT
            w.domain, w.tag, w.source, w.max_bid_usd,
            c.state, c.checked_at, c.registrar, c.expiry_date, c.epp_statuses, c.error,
            v.score, v.low_usd, v.high_usd, v.rationale, v.comps, v.valued_at
        FROM watchlist w
        LEFT JOIN checks c
            ON c.id = (SELECT id FROM checks WHERE domain = w.domain
                       ORDER BY checked_at DESC, id DESC LIMIT 1)
        LEFT JOIN valuations v
            ON v.id = (SELECT id FROM valuations WHERE domain = w.domain
                       ORDER BY valued_at DESC, id DESC LIMIT 1)
        WHERE w.active = 1
        ORDER BY COALESCE(v.score, -1) DESC, w.domain
        """
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["state"] = d["state"] or UNKNOWN
        out.append(d)
    return out


def recent_transitions(conn: sqlite3.Connection, days: int = 7) -> list[sqlite3.Row]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    return conn.execute(
        "SELECT * FROM transitions WHERE detected_at >= ? ORDER BY detected_at DESC", (cutoff,)
    ).fetchall()
