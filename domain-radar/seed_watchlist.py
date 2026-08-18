#!/usr/bin/env python3
"""Seed the watchlist with the eight hunt buckets.

Idempotent: re-running adds only what is missing, so it is safe to run against a
populated database.

Provenance note. The original seed from the Perplexity session was never
committed, so the exact 139 names are not recoverable. This list reproduces the
documented bucket structure and sizes (brandable 50, short_premium 25, six
verticals at 10 each = 135) and includes every domain the handoff names by hand,
so the reports in that document remain reproducible. Treat it as a starting
watchlist, not a restoration.
"""

from __future__ import annotations

import sys

from src import config, db

# tag -> (default max bid in USD, domains)
BUCKETS: dict[str, tuple[int, list[str]]] = {
    "brandable": (
        250,
        [
            "loft.app", "postly.app", "novabox.io", "quiltly.co", "brightkit.io",
            "cobaltly.app", "driftwave.io", "embercast.io", "fernbox.co", "glimmerly.io",
            "harborly.app", "ironvale.io", "junipr.io", "kindlewave.co", "lumenkit.app",
            "marblehq.io", "nimbusly.co", "opalcast.io", "plumebox.app", "quarrio.io",
            "riverkit.co", "solstic.app", "tamarly.io", "umbercast.io", "verdantkit.io",
            "wisplane.co", "xantho.app", "yarrowbox.io", "zenithkit.co", "brackenly.io",
            "cindersky.app", "dovetailhq.io", "elmwoodly.co", "flintbox.io", "gravelly.app",
            "hollowkit.io", "indigobox.co", "jettyhq.io", "kelpwave.app", "lanternly.io",
            "mistralbox.co", "northlyhq.io", "onyxkit.app", "pebblewave.io", "quillbox.co",
            "rooklane.io", "sablekit.app", "thistlebox.io", "ultravale.co", "vellumhq.io",
        ],
    ),
    "short_premium": (
        5000,
        [
            "zap.io", "vox.io", "kit.io", "hex.io", "jot.io", "arc.io", "orb.co",
            "lume.io", "apex.co", "nova.io", "flux.io", "echo.io", "onyx.io", "sage.co",
            "vert.io", "quay.io", "helm.io", "dune.io", "mesa.co", "keel.io", "tide.io",
            "loom.io", "rive.io", "cusp.io", "orbit.co",
        ],
    ),
    "fintech": (
        600,
        [
            "yieldbot.io", "refundly.app", "ledgerly.io", "payglide.co", "vaultkit.io",
            "remitbox.io", "creditly.app", "escrowly.io", "tallyhq.io", "fundwave.co",
        ],
    ),
    "ai": (
        600,
        [
            "promptbox.io", "tensorly.ai", "agentkit.dev", "inferbox.io", "neuralane.ai",
            "vectorly.io", "tokenly.app", "embedbox.co", "cogniva.ai", "modelkit.dev",
        ],
    ),
    "health": (
        400,
        [
            "sleepdata.io", "rxbot.io", "vitalkit.io", "clinicly.app", "therapa.co",
            "medlane.io", "pulsebox.io", "wellkit.app", "dosely.io", "carelane.co",
        ],
    ),
    "realestate": (
        400,
        [
            "deedly.io", "escrowlane.co", "plotkit.io", "leaseably.app", "tenantly.io",
            "appraisly.co", "listingkit.io", "acrebox.io", "mortgagely.app", "closingkit.io",
        ],
    ),
    "trades": (
        300,
        [
            "hvacly.io", "plumbly.co", "sparkytools.io", "roofkit.app", "contractorkit.io",
            "jobsitely.co", "permitly.app", "toolboxhq.io", "crewkit.io", "invoicely.co",
        ],
    ),
    "creator_music": (
        300,
        [
            "riffhub.io", "gigbox.app", "amptool.co", "toneline.io", "stagekit.io",
            "bandroll.co", "mixloft.app", "fretbox.io", "tourly.io", "setlistkit.io",
        ],
    ),
}


def main() -> int:
    config.ensure_dirs()
    conn = db.connect()
    try:
        added = skipped = 0
        for tag, (max_bid, domains) in BUCKETS.items():
            bucket_added = 0
            for domain in domains:
                if db.add_domain(
                    conn, domain, tag=tag, source="seed", max_bid_usd=max_bid
                ):
                    bucket_added += 1
                else:
                    skipped += 1
            added += bucket_added
            print(f"{tag:<16} {len(domains):>3} domains, {bucket_added:>3} new "
                  f"(max_bid ${max_bid})")

        total = sum(len(d) for _, d in BUCKETS.values())
        print(f"\n{total} in seed: {added} added, {skipped} already present")
        print(f"database: {config.DB_PATH}")
        print("\nnext: python -m src.cli scan")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
