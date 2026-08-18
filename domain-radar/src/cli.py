"""Command line entry point: add | scan | valuate | digest | report | list | all."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from typing import Sequence

from . import config, db, digest, rdap, valuate
from .states import UNKNOWN


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stderr,
    )


# --- commands ----------------------------------------------------------------


def cmd_add(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        added = skipped = 0
        for domain in args.domains:
            if db.add_domain(
                conn,
                domain,
                tag=args.tag,
                source=args.source,
                max_bid_usd=args.max_bid,
                notes=args.notes,
            ):
                added += 1
                print(f"added {domain.lower()} [{args.tag}]")
            else:
                skipped += 1
                print(f"already watched: {domain.lower()}")
        print(f"\n{added} added, {skipped} already present")
    finally:
        conn.close()
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    """Check registry state. Skips domains checked inside the freshness window."""
    conn = db.connect()
    try:
        if args.domains:
            targets = [d.strip().lower() for d in args.domains]
        elif args.all:
            targets = [r["domain"] for r in db.watchlist(conn, tag=args.tag)]
        else:
            targets = db.stale_domains(conn)
            if args.tag:
                tagged = {r["domain"] for r in db.watchlist(conn, tag=args.tag)}
                targets = [d for d in targets if d in tagged]
        if args.limit:
            targets = targets[: args.limit]

        if not targets:
            print("nothing to scan: every watched domain has a check inside the "
                  f"{config.CHECK_FRESHNESS_HOURS}h window (use --all to force)")
            return 0

        session = rdap._session()
        counts: dict[str, int] = {}
        moves = 0
        print(f"scanning {len(targets)} domains...")
        for index, domain in enumerate(targets, 1):
            facts = rdap.lookup(domain, session=session)
            prior = db.record_check(
                conn,
                domain=facts.domain,
                state=facts.state,
                lookup_source=facts.lookup_source,
                registrar=facts.registrar,
                created_date=facts.created_date,
                expiry_date=facts.expiry_date,
                epp_statuses=facts.epp_statuses,
                nameservers=facts.nameservers,
                error=facts.error,
            )
            counts[facts.state] = counts.get(facts.state, 0) + 1
            marker = ""
            if prior:
                moves += 1
                marker = f"  <-- was {prior}"
            suffix = f" ({facts.error})" if facts.error else ""
            print(f"  [{index}/{len(targets)}] {domain}: {facts.state}{suffix}{marker}")
            if index < len(targets):
                time.sleep(config.LOOKUP_SPACING_SECONDS)

        print("\n" + " ".join(f"{state}={n}" for state, n in sorted(counts.items())))
        if moves:
            print(f"{moves} state change(s) recorded")
        if counts.get(UNKNOWN):
            print(f"WARNING: {counts[UNKNOWN]} lookup(s) failed - state unknown, not available")
    finally:
        conn.close()
    return 0


def cmd_valuate(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        if args.domains:
            targets = [d.strip().lower() for d in args.domains]
        elif args.all:
            targets = [r["domain"] for r in db.watchlist(conn)]
        else:
            targets = db.domains_needing_valuation(conn)
        if args.limit:
            targets = targets[: args.limit]

        if not targets:
            print("nothing to value: every watched domain has a valuation inside the "
                  f"{config.CHECK_FRESHNESS_HOURS}h window (use --all to force)")
            return 0

        spent = db.valuations_today(conn)
        print(
            f"valuing {len(targets)} domains with {config.VALUATION_MODEL} "
            f"({spent}/{config.DAILY_VALUATION_BUDGET} of today's budget already spent)"
        )
        try:
            valued, failed = valuate.valuate_batch(conn, targets, model=args.model)
        except valuate.BudgetExhausted as exc:
            print(f"budget guard: {exc}", file=sys.stderr)
            return 1
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"\n{valued} valued, {failed} failed")
        return 1 if failed and not valued else 0
    finally:
        conn.close()


def cmd_digest(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        markdown, notification = digest.render(conn)
    finally:
        conn.close()
    print(notification if args.notify else markdown)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        rows = db.current_snapshot(conn)
        if args.tag:
            rows = [r for r in rows if r["tag"] == args.tag]
        if not rows:
            print("watchlist is empty - run `seed_watchlist.py` or `cli add`")
            return 0
        print(f"{'domain':<26} {'state':<14} {'score':>5} {'value':>16}  tag")
        print("-" * 78)
        for row in rows[: args.limit] if args.limit else rows:
            score = row["score"] if row["score"] is not None else "-"
            value = (
                f"{digest.money(row['low_usd'])}-{digest.money(row['high_usd'])}"
                if row["low_usd"] is not None
                else "-"
            )
            print(
                f"{row['domain']:<26} {row['state']:<14} {str(score):>5} {value:>16}  "
                f"{row['tag'] or '-'}"
            )
    finally:
        conn.close()
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        if args.tags:
            for row in db.tag_counts(conn):
                print(f"{row['tag']:<18} {row['n']}")
            return 0
        rows = db.watchlist(conn, tag=args.tag)
        for row in rows:
            bid = f" max_bid={row['max_bid_usd']}" if row["max_bid_usd"] is not None else ""
            print(f"{row['domain']:<26} {row['tag']:<16} {row['source']}{bid}")
        print(f"\n{len(rows)} domains")
    finally:
        conn.close()
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    """The daily run: scan, then value, then print the digest."""
    rc = cmd_scan(args)
    if rc:
        return rc
    print()
    rc = cmd_valuate(args)
    if rc:
        print("valuation step failed; showing digest from existing data", file=sys.stderr)
    print()
    return cmd_digest(args)


# --- parser ------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="domain-radar", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="add domains to the watchlist")
    p_add.add_argument("domains", nargs="+")
    p_add.add_argument("--tag", default="untagged")
    p_add.add_argument("--source", default="manual")
    p_add.add_argument("--max-bid", type=int, default=None, dest="max_bid")
    p_add.add_argument("--notes", default=None)
    p_add.set_defaults(func=cmd_add)

    p_scan = sub.add_parser("scan", help="check registry state via RDAP/WHOIS")
    p_scan.add_argument("domains", nargs="*", help="specific domains (default: stale ones)")
    p_scan.add_argument("--all", action="store_true", help="rescan even fresh domains")
    p_scan.add_argument("--tag", default=None)
    p_scan.add_argument("--limit", type=int, default=None)
    p_scan.set_defaults(func=cmd_scan)

    p_val = sub.add_parser("valuate", help="score and price domains with Claude")
    p_val.add_argument("domains", nargs="*")
    p_val.add_argument("--all", action="store_true", help="revalue even fresh domains")
    p_val.add_argument("--limit", type=int, default=None)
    p_val.add_argument("--model", default=None, help=f"default {config.VALUATION_MODEL}")
    p_val.set_defaults(func=cmd_valuate)

    p_dig = sub.add_parser("digest", help="render the digest")
    p_dig.add_argument("--notify", action="store_true", help="short notification body")
    p_dig.set_defaults(func=cmd_digest)

    p_rep = sub.add_parser("report", help="table of every watched domain")
    p_rep.add_argument("--tag", default=None)
    p_rep.add_argument("--limit", type=int, default=None)
    p_rep.set_defaults(func=cmd_report)

    p_list = sub.add_parser("list", help="list the watchlist")
    p_list.add_argument("--tag", default=None)
    p_list.add_argument("--tags", action="store_true", help="show tag counts instead")
    p_list.set_defaults(func=cmd_list)

    p_all = sub.add_parser("all", help="scan, valuate, then digest (the daily run)")
    p_all.add_argument("--all", action="store_true")
    p_all.add_argument("--tag", default=None)
    p_all.add_argument("--limit", type=int, default=None)
    p_all.add_argument("--model", default=None)
    p_all.add_argument("--notify", action="store_true")
    p_all.set_defaults(func=cmd_all, domains=[])

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    config.ensure_dirs()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
