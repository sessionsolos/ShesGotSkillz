"""Digest rendering.

The digest is the product; the rest is plumbing. Two outputs, different jobs:

- `build_notification` is a phone-lock-screen body. It must answer "is there
  anything to do right now" in about ten seconds, so it leads with the count and
  the single best name and stays under a few short lines.
- `build_markdown` is the full record, read once the notification earns attention.

Both are pure functions over a snapshot so they can be tested without a network
or an API key.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from . import config, db
from .states import AVAILABLE, DYING, EXPIRING_SOON, UNKNOWN


def money(amount: Any) -> str:
    """Compact USD for a small screen: 950 -> $950, 4200 -> $4.2k."""
    if amount is None:
        return "?"
    value = int(amount)
    if value >= 1_000_000:
        return f"${value / 1_000_000:.1f}m".replace(".0m", "m")
    if value >= 1_000:
        return f"${value / 1_000:.1f}k".replace(".0k", "k")
    return f"${value}"


def _score(row: dict[str, Any]) -> int:
    return row["score"] if row.get("score") is not None else -1


def _by_score(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (-_score(r), r["domain"]))


def partition(snapshot: Sequence[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Split a snapshot into the buckets the digest reports on."""
    available = _by_score(r for r in snapshot if r.get("state") == AVAILABLE)
    dying = _by_score(r for r in snapshot if r.get("state") == DYING)
    expiring = _by_score(r for r in snapshot if r.get("state") == EXPIRING_SOON)
    unknown = sorted(
        (r for r in snapshot if r.get("state") == UNKNOWN), key=lambda r: r["domain"]
    )
    return {
        "available": available,
        "dying": dying,
        "expiring": expiring,
        "unknown": unknown,
        "catchable": _by_score(available + dying),
    }


def _label(row: dict[str, Any]) -> str:
    score = _score(row)
    scored = f"{score}" if score >= 0 else "unscored"
    if row.get("low_usd") is not None:
        return f"{row['domain']} {scored} ({money(row['low_usd'])}-{money(row['high_usd'])})"
    return f"{row['domain']} {scored}"


def build_notification(snapshot: Sequence[dict[str, Any]], max_names: int = 4) -> str:
    """Short body for a push or macOS notification."""
    buckets = partition(snapshot)
    catchable = buckets["catchable"]
    failures = len(buckets["unknown"])

    if not catchable:
        base = "Domain radar: nothing catchable today."
        return f"{base} {failures} lookups failed." if failures else base

    head = catchable[0]
    lines = [f"{len(catchable)} catchable - best: {_label(head)}"]

    if buckets["available"]:
        names = ", ".join(r["domain"] for r in buckets["available"][:max_names])
        more = len(buckets["available"]) - max_names
        lines.append(f"AVAIL {names}" + (f" +{more}" if more > 0 else ""))
    if buckets["dying"]:
        names = ", ".join(r["domain"] for r in buckets["dying"][:max_names])
        more = len(buckets["dying"]) - max_names
        lines.append(f"DYING {names}" + (f" +{more}" if more > 0 else ""))
    if failures:
        lines.append(f"!! {failures} lookups failed - state unknown")
    return "\n".join(lines)


def _table(rows: Sequence[dict[str, Any]], show_expiry: bool = False) -> list[str]:
    header = ["| Domain | Score | Est. value | Max bid | Tag |"]
    divider = ["|---|---:|---|---:|---|"]
    if show_expiry:
        header = ["| Domain | Score | Est. value | Expires | Tag |"]
        divider = ["|---|---:|---|---|---|"]
    body = []
    for row in rows:
        score = _score(row)
        value = (
            f"{money(row['low_usd'])} - {money(row['high_usd'])}"
            if row.get("low_usd") is not None
            else "unvalued"
        )
        fourth = (
            (row.get("expiry_date") or "?")[:10]
            if show_expiry
            else (money(row["max_bid_usd"]) if row.get("max_bid_usd") is not None else "-")
        )
        body.append(
            f"| `{row['domain']}` | {score if score >= 0 else '-'} | {value} "
            f"| {fourth} | {row.get('tag') or '-'} |"
        )
    return header + divider + body


def build_markdown(
    snapshot: Sequence[dict[str, Any]],
    transitions: Sequence[Any] = (),
    now: datetime | None = None,
) -> str:
    """Full digest as markdown."""
    now = now or datetime.now(timezone.utc)
    buckets = partition(snapshot)
    out: list[str] = [
        f"# Domain radar - {now.date().isoformat()}",
        "",
        f"{len(snapshot)} watched - {len(buckets['available'])} available - "
        f"{len(buckets['dying'])} dying - {len(buckets['expiring'])} expiring soon"
        + (f" - **{len(buckets['unknown'])} unknown**" if buckets["unknown"] else ""),
        "",
    ]

    if buckets["catchable"]:
        out += [f"## Catchable now ({len(buckets['catchable'])})", ""]
        out += _table(buckets["catchable"])
        out.append("")
    else:
        out += ["## Catchable now", "", "Nothing available or dying today.", ""]

    if transitions:
        out += ["## State changes", ""]
        for t in transitions:
            row = dict(t)
            out.append(
                f"- `{row['domain']}`: {row['from_state']} -> **{row['to_state']}** "
                f"({row['detected_at'][:16]})"
            )
        out.append("")

    if buckets["expiring"]:
        out += [
            f"## Expiring within {config.EXPIRING_SOON_DAYS} days ({len(buckets['expiring'])})",
            "",
        ]
        out += _table(buckets["expiring"], show_expiry=True)
        out.append("")

    if buckets["unknown"]:
        out += [
            f"## Lookup failures ({len(buckets['unknown'])})",
            "",
            "State could not be established. These are *not* known-available.",
            "",
        ]
        for row in buckets["unknown"]:
            out.append(f"- `{row['domain']}`: {row.get('error') or 'no check recorded yet'}")
        out.append("")

    return "\n".join(out)


def render(conn, now: datetime | None = None) -> tuple[str, str]:
    """Return (markdown, notification) for the current database state."""
    snapshot = db.current_snapshot(conn)
    transitions = db.recent_transitions(conn, days=1)
    return (
        build_markdown(snapshot, transitions, now=now),
        build_notification(snapshot),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m src.digest` prints markdown; `--notify` prints the short body."""
    argv = list(argv if argv is not None else sys.argv[1:])
    conn = db.connect()
    try:
        markdown, notification = render(conn)
    finally:
        conn.close()
    if "--notify" in argv:
        print(notification)
    elif "--json" in argv:
        print(json.dumps({"markdown": markdown, "notification": notification}, indent=2))
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
