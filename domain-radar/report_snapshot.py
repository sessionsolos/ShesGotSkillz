#!/usr/bin/env python3
"""Write a dashboard-ready JSON snapshot to data/current_report.json.

Structure is flat and stable on purpose: anything reading this file should not
have to know about SQLite or the digest's rendering choices.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from src import config, db, digest


def build_report(conn) -> dict:
    snapshot = db.current_snapshot(conn)
    buckets = digest.partition(snapshot)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {
            "watched": len(snapshot),
            "available": len(buckets["available"]),
            "dying": len(buckets["dying"]),
            "expiring_soon": len(buckets["expiring"]),
            "unknown": len(buckets["unknown"]),
            "catchable": len(buckets["catchable"]),
        },
        "tags": {row["tag"]: row["n"] for row in db.tag_counts(conn)},
        "valuations_today": db.valuations_today(conn),
        "daily_valuation_budget": config.DAILY_VALUATION_BUDGET,
        "catchable": [
            {
                "domain": r["domain"],
                "state": r["state"],
                "score": r["score"],
                "low_usd": r["low_usd"],
                "high_usd": r["high_usd"],
                "max_bid_usd": r["max_bid_usd"],
                "tag": r["tag"],
                "rationale": r["rationale"],
                "comps": json.loads(r["comps"]) if r["comps"] else [],
            }
            for r in buckets["catchable"]
        ],
        "transitions_7d": [
            {
                "domain": t["domain"],
                "from": t["from_state"],
                "to": t["to_state"],
                "detected_at": t["detected_at"],
            }
            for t in db.recent_transitions(conn, days=7)
        ],
        "domains": snapshot,
    }


def main() -> int:
    config.ensure_dirs()
    conn = db.connect()
    try:
        report = build_report(conn)
    finally:
        conn.close()
    config.REPORT_PATH.write_text(json.dumps(report, indent=2, default=str))
    counts = report["counts"]
    print(f"wrote {config.REPORT_PATH}")
    print(
        f"{counts['watched']} watched, {counts['catchable']} catchable, "
        f"{counts['unknown']} unknown"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
