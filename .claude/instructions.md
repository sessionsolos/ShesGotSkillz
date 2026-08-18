# domain-radar

A personal domain-flipping alpha tool. Lives in `domain-radar/`.

Version 0.1 works: it watches a seeded list, checks each domain daily via
RDAP+WHOIS, values them with Claude, and renders a digest. Code is in
`domain-radar/src/`, SQLite at `domain-radar/data/radar.db`.

## Read first

- `domain-radar/README.md` for what exists and why
- `domain-radar/QUICKSTART.md` for the commands
- `domain-radar/src/rdap.py`, `src/db.py`, `src/valuate.py` for the data model

## Design principles

1. Every domain candidate needs a fresh RDAP/WHOIS check and a Claude valuation
   before it counts as a real signal. Don't cache lookups longer than 24h.
2. Never spend on API calls speculatively. The cap is enforced by counting rows
   in `valuations` for the current UTC day, so keep it that way: don't move the
   accounting into memory.
3. Fail loud. A TLD whose RDAP returns false negatives goes on `WHOIS_ONLY_TLDS`
   in `rdap.py`. A lookup that fails classifies as UNKNOWN and the digest says
   so. Never ship a path where a registered domain silently reads as available.
4. The digest is the product. Everything else is plumbing. Optimize the
   notification body to be scannable in ten seconds on a phone.

## Work order

Ship each one before starting the next.

1. Done. Local runtime on a plain `ANTHROPIC_API_KEY`, scan/valuate/digest
   working from the command line.
2. Firehose discovery. WhoisFreaks daily dropped list. Parse, filter (length
   under 13, TLD in com/io/ai/co/app/dev, no digits, no hyphens), Claude
   prescreen for brandability in batches of 50, auto-add survivors with
   `source=firehose`. Cap at 200 adds/day.
3. USPTO trademark check. Bulk data dump matcher, `tm_risk` column, and the
   digest must refuse to recommend anything with `tm_risk=high`. `refundly.app`
   is the test case: the mark "Refundly" is live in fintech services.
4. NameBio comps. Scrape recent-sales pages, cache locally, feed matching comps
   into the valuation prompt. Right now Claude recalls comps from memory, which
   makes it a well-informed guesser.
5. Auction integration. GoDaddy Auctions API for domains already watched.
   Surface current bid and time left in the digest, and flag any name where the
   current bid is under the recommended max.
6. Backorder execution. Manual approval first: the digest shows what it would
   place and what it costs. Automated bidding only after 30 days of valuations
   that turned out accurate.

## Always

- Tests for the RDAP parser and DB migrations, at minimum. They run offline.
- Small commits, one feature each.
- Update QUICKSTART.md when a CLI command changes.
- Follow `writing-standards.md` at the repo root for all prose and comments.
- Ask before writing 500 lines against an unclear spec.
