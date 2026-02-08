#!/usr/bin/env python3
"""
Budapest Property Scanner — Main entry point.

Runs a full pipeline:
  1. Crawl all enabled real estate portals
  2. Store / update listings in the local database
  3. Compute market baselines
  4. Classify condition via text and images
  5. Estimate renovation costs and durations
  6. Score and rank all listings
  7. Output reports (console + CSV + JSON)

Usage:
  python main.py                        # full run, all sources
  python main.py --sources ingatlan     # single source
  python main.py --no-images            # skip image download/analysis
  python main.py --report-only          # skip crawl, re-score existing data
  python main.py --top 50               # show top 50 in console report
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

# Ensure the project root is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
from analysis.market_baseline import compute_baselines
from analysis.scoring import score_listings
from reporting.reporter import export_csv, export_json, print_console_report
from sources.registry import get_enabled_sources, list_source_names
from storage.database import Database

logger = logging.getLogger("scanner")


def setup_logging() -> None:
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format=config.LOG_FORMAT,
    )
    # Quieten noisy libraries
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)


def run_crawl(db: Database, source_names: list[str] | None = None) -> dict[str, int]:
    """Crawl all enabled sources and store results.  Returns per-source counts."""
    counts: dict[str, int] = {}

    for source in get_enabled_sources(source_names):
        name = source.SOURCE_NAME
        logger.info("=" * 60)
        logger.info("Starting crawl: %s", name)
        logger.info("=" * 60)
        new_count = 0
        update_count = 0
        price_change_count = 0
        error_count = 0

        try:
            for listing in source.fetch_listings():
                try:
                    lid, is_new, has_price_change = db.upsert_listing(listing)
                    if is_new:
                        new_count += 1
                    else:
                        update_count += 1
                    if has_price_change:
                        price_change_count += 1
                except Exception:
                    error_count += 1
                    logger.debug("Failed to store listing", exc_info=True)
        except Exception:
            logger.exception("Source %s failed during crawl", name)

        total = new_count + update_count
        counts[name] = total
        logger.info(
            "[%s] Done: %d new, %d updated, %d price changes, %d errors",
            name, new_count, update_count, price_change_count, error_count,
        )

    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Budapest Property Scanner — find undervalued apartments in districts V, VI, VII"
    )
    parser.add_argument(
        "--sources",
        nargs="*",
        default=None,
        help=f"Source names to crawl (default: all). Available: {', '.join(list_source_names())}",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Skip crawling, just re-score and report existing data",
    )
    parser.add_argument(
        "--no-images",
        action="store_true",
        help="Skip image download and analysis (faster, text-only condition estimation)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=30,
        help="Number of top deals to show in console report (default: 30)",
    )
    parser.add_argument(
        "--csv",
        action="store_true",
        default=True,
        help="Export CSV report (default: yes)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=True,
        help="Export JSON report (default: yes)",
    )
    args = parser.parse_args()

    setup_logging()
    logger.info("Budapest Property Scanner starting")
    logger.info("Target districts: %s", config.TARGET_DISTRICTS)
    logger.info("Price range: %s – %s HUF", f"{config.MIN_PRICE_HUF:,}", f"{config.MAX_PRICE_HUF:,}")
    logger.info("Area range: %d – %d m²", config.MIN_AREA_SQM, config.MAX_AREA_SQM)

    start = time.time()

    with Database() as db:
        # --- Step 1: Crawl ---
        if not args.report_only:
            logger.info("-" * 60)
            logger.info("PHASE 1: Crawling real estate portals")
            logger.info("-" * 60)
            counts = run_crawl(db, args.sources)
            for name, cnt in counts.items():
                logger.info("  %s: %d listings", name, cnt)
        else:
            logger.info("Skipping crawl (--report-only mode)")

        total_listings = db.get_listing_count()
        logger.info("Total listings in database: %d", total_listings)

        if total_listings == 0:
            logger.warning("No listings in database. Nothing to analyse.")
            print("\nNo listings found. Check the log for scraping errors.\n")
            return

        # --- Step 2: Market baselines ---
        logger.info("-" * 60)
        logger.info("PHASE 2: Computing market baselines")
        logger.info("-" * 60)
        baselines = compute_baselines(db)

        # --- Step 3: Score all listings ---
        logger.info("-" * 60)
        logger.info("PHASE 3: Scoring listings (images=%s)", not args.no_images)
        logger.info("-" * 60)
        scored = score_listings(db, baselines, analyze_images=not args.no_images)

        if not scored:
            logger.warning("No listings could be scored (missing price/area data?)")
            print("\nNo scoreable listings. Check data quality.\n")
            return

        # --- Step 4: Reports ---
        logger.info("-" * 60)
        logger.info("PHASE 4: Generating reports")
        logger.info("-" * 60)
        print_console_report(scored, baselines, top_n=args.top)

        if args.csv:
            csv_path = export_csv(scored)
            print(f"  CSV report: {csv_path}")

        if args.json:
            json_path = export_json(scored, baselines)
            print(f"  JSON report: {json_path}")

        # Cross-source duplicates
        dupes = db.find_cross_source_duplicates()
        if dupes:
            logger.info("Found %d potential cross-source duplicate groups", len(dupes))

        by_source = db.get_listing_count_by_source()
        logger.info("Listings by source: %s", by_source)

    elapsed = time.time() - start
    logger.info("Scanner complete in %.1f seconds", elapsed)


if __name__ == "__main__":
    main()
