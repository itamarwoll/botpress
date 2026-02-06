"""
Report generation for the Budapest Property Scanner.

Produces:
  - Console (terminal) reports with colour formatting
  - CSV files for spreadsheet import
  - JSON files for programmatic consumption
"""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import config
from analysis.market_baseline import DistrictBaseline
from analysis.scoring import ScoredListing

logger = logging.getLogger(__name__)


def _fmt_huf(value: Optional[int]) -> str:
    """Format HUF amount with thousands separators."""
    if value is None:
        return "N/A"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:,.1f}M Ft"
    return f"{value:,} Ft"


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    return f"{value:+.1f}%"


def _flags(listing: ScoredListing) -> str:
    parts = []
    if listing.is_new:
        parts.append("NEW")
    if listing.has_price_drop:
        parts.append("PRICE DROP")
    return " | ".join(parts)


# ---------------------------------------------------------------------------
# Console report
# ---------------------------------------------------------------------------

def print_console_report(
    scored: list[ScoredListing],
    baselines: dict[int, DistrictBaseline],
    top_n: int = 30,
) -> None:
    """Print a formatted report to stdout."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print()
    print("=" * 100)
    print(f"  BUDAPEST PROPERTY SCANNER — Deal Report  ({now})")
    print("=" * 100)

    # Market overview
    print()
    print("  MARKET BASELINES (median HUF/m²)")
    print("  " + "-" * 60)
    for d in sorted(baselines.keys()):
        bl = baselines[d]
        src_info = ", ".join(f"{s}: {v:,.0f}" for s, v in bl.source_medians.items())
        print(
            f"  District {d:>2}: {bl.median_price_per_sqm:>12,.0f}  "
            f"(P25={bl.p25_price_per_sqm:,.0f}  P75={bl.p75_price_per_sqm:,.0f})  "
            f"[{bl.count} listings]"
        )
        if src_info:
            print(f"              Per source: {src_info}")
    print()

    # Top deals
    print(f"  TOP {min(top_n, len(scored))} DEALS (sorted by deal score)")
    print("  " + "-" * 96)
    print(
        f"  {'#':>3}  {'Score':>5}  {'Dist':>4}  {'Area':>5}  "
        f"{'Rooms':>5}  {'Price':>12}  {'HUF/m²':>10}  "
        f"{'Disc%':>6}  {'Condition':>10}  {'Best Uplift':>14}  Flags"
    )
    print("  " + "-" * 96)

    for i, s in enumerate(scored[:top_n], 1):
        flags = _flags(s)
        print(
            f"  {i:>3}  {s.deal_score:>5.1f}  "
            f"{'D' + str(s.district) if s.district else '?':>4}  "
            f"{s.area_sqm or 0:>5.0f}  "
            f"{s.rooms or 0:>5.1f}  "
            f"{_fmt_huf(s.price_huf):>12}  "
            f"{s.price_per_sqm or 0:>10,.0f}  "
            f"{_fmt_pct(s.discount_pct):>6}  "
            f"{s.condition_class:>10}  "
            f"{_fmt_huf(s.best_uplift):>14}  "
            f"{flags}"
        )

    # Detailed cards for top 10
    print()
    print("=" * 100)
    print("  DETAILED CARDS — Top 10")
    print("=" * 100)

    for i, s in enumerate(scored[:10], 1):
        print()
        print(f"  --- #{i} — Score {s.deal_score:.1f} {'  '.join(filter(None, [_flags(s)]))} ---")
        print(f"  Source:     {s.source} / {s.native_id}")
        print(f"  URL:        {s.url}")
        print(f"  Title:      {s.title}")
        print(f"  District:   {s.district}    Address: {s.address}")
        print(f"  Area:       {s.area_sqm:.0f} m²   Rooms: {s.rooms or 'N/A'}")
        print(f"  Price:      {_fmt_huf(s.price_huf)}  ({s.price_per_sqm:,.0f} HUF/m²)")
        print(f"  Baseline:   {s.baseline_price_per_sqm:,.0f} HUF/m²  →  Discount: {_fmt_pct(s.discount_pct)}")
        print(f"  Condition:  {s.condition_class} (confidence {s.condition_confidence:.0%})")
        print(f"  Renovation estimates:")
        print(f"    Basic:  {_fmt_huf(s.reno_basic_cost):>14}  |  {s.reno_basic_weeks:.0f} weeks  |  Uplift: {_fmt_huf(s.uplift_basic)}")
        print(f"    Mid:    {_fmt_huf(s.reno_mid_cost):>14}  |  {s.reno_mid_weeks:.0f} weeks  |  Uplift: {_fmt_huf(s.uplift_mid)}")
        print(f"    High:   {_fmt_huf(s.reno_high_cost):>14}  |  {s.reno_high_weeks:.0f} weeks  |  Uplift: {_fmt_huf(s.uplift_high)}")
        print(f"  Best strategy: {s.best_uplift_level} finish → {_fmt_huf(s.best_uplift)} uplift")

    print()
    print("=" * 100)
    print(f"  Total scored listings: {len(scored)}")
    print("=" * 100)
    print()


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------

def export_csv(
    scored: list[ScoredListing],
    output_path: Optional[Path] = None,
) -> Path:
    """Export scored listings to CSV."""
    if output_path is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
        output_path = config.REPORT_DIR / f"deals_{ts}.csv"

    fieldnames = [
        "rank", "deal_score", "source", "native_id", "url", "title",
        "district", "address", "area_sqm", "rooms",
        "price_huf", "price_per_sqm", "baseline_per_sqm", "discount_pct",
        "condition_class", "condition_confidence",
        "reno_basic_cost", "reno_basic_weeks",
        "reno_mid_cost", "reno_mid_weeks",
        "reno_high_cost", "reno_high_weeks",
        "uplift_basic", "uplift_mid", "uplift_high",
        "best_uplift", "best_uplift_level",
        "is_new", "has_price_drop",
    ]

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for i, s in enumerate(scored, 1):
            writer.writerow({
                "rank": i,
                "deal_score": s.deal_score,
                "source": s.source,
                "native_id": s.native_id,
                "url": s.url,
                "title": s.title,
                "district": s.district,
                "address": s.address,
                "area_sqm": s.area_sqm,
                "rooms": s.rooms,
                "price_huf": s.price_huf,
                "price_per_sqm": s.price_per_sqm,
                "baseline_per_sqm": s.baseline_price_per_sqm,
                "discount_pct": s.discount_pct,
                "condition_class": s.condition_class,
                "condition_confidence": round(s.condition_confidence, 2),
                "reno_basic_cost": s.reno_basic_cost,
                "reno_basic_weeks": s.reno_basic_weeks,
                "reno_mid_cost": s.reno_mid_cost,
                "reno_mid_weeks": s.reno_mid_weeks,
                "reno_high_cost": s.reno_high_cost,
                "reno_high_weeks": s.reno_high_weeks,
                "uplift_basic": s.uplift_basic,
                "uplift_mid": s.uplift_mid,
                "uplift_high": s.uplift_high,
                "best_uplift": s.best_uplift,
                "best_uplift_level": s.best_uplift_level,
                "is_new": s.is_new,
                "has_price_drop": s.has_price_drop,
            })

    logger.info("CSV report written to %s", output_path)
    return output_path


# ---------------------------------------------------------------------------
# JSON export
# ---------------------------------------------------------------------------

def export_json(
    scored: list[ScoredListing],
    baselines: dict[int, DistrictBaseline],
    output_path: Optional[Path] = None,
) -> Path:
    """Export scored listings and baselines to JSON."""
    if output_path is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
        output_path = config.REPORT_DIR / f"deals_{ts}.json"

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baselines": {
            str(d): {
                "count": bl.count,
                "median_per_sqm": bl.median_price_per_sqm,
                "p25_per_sqm": bl.p25_price_per_sqm,
                "p75_per_sqm": bl.p75_price_per_sqm,
                "source_medians": bl.source_medians,
            }
            for d, bl in baselines.items()
        },
        "listings": [
            {
                "rank": i,
                "deal_score": s.deal_score,
                "source": s.source,
                "native_id": s.native_id,
                "url": s.url,
                "title": s.title,
                "district": s.district,
                "address": s.address,
                "area_sqm": s.area_sqm,
                "rooms": s.rooms,
                "price_huf": s.price_huf,
                "price_per_sqm": s.price_per_sqm,
                "baseline_per_sqm": s.baseline_price_per_sqm,
                "discount_pct": s.discount_pct,
                "condition_class": s.condition_class,
                "renovation": {
                    "basic": {"cost": s.reno_basic_cost, "weeks": s.reno_basic_weeks, "uplift": s.uplift_basic},
                    "mid": {"cost": s.reno_mid_cost, "weeks": s.reno_mid_weeks, "uplift": s.uplift_mid},
                    "high": {"cost": s.reno_high_cost, "weeks": s.reno_high_weeks, "uplift": s.uplift_high},
                },
                "best_uplift": s.best_uplift,
                "best_uplift_level": s.best_uplift_level,
                "flags": {
                    "is_new": s.is_new,
                    "has_price_drop": s.has_price_drop,
                },
            }
            for i, s in enumerate(scored, 1)
        ],
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    logger.info("JSON report written to %s", output_path)
    return output_path
