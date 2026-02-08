"""
Market baseline estimation.

Computes typical price-per-sqm for each district (and optionally finer
groupings) from the current listing data, then scores each listing's
discount relative to its local baseline.
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from typing import Optional

import config
from storage.database import Database

logger = logging.getLogger(__name__)


@dataclass
class DistrictBaseline:
    """Computed market stats for a single district."""
    district: int
    count: int = 0
    mean_price_per_sqm: float = 0.0
    median_price_per_sqm: float = 0.0
    p25_price_per_sqm: float = 0.0
    p75_price_per_sqm: float = 0.0
    min_price_per_sqm: float = 0.0
    max_price_per_sqm: float = 0.0

    # Breakdown by size band
    small_median: float = 0.0   # < 50 sqm
    medium_median: float = 0.0  # 50-80 sqm
    large_median: float = 0.0   # > 80 sqm

    # Per-source medians
    source_medians: dict[str, float] = field(default_factory=dict)


def _percentile(data: list[float], pct: float) -> float:
    """Compute percentile from sorted data (linear interpolation)."""
    if not data:
        return 0.0
    data = sorted(data)
    k = (len(data) - 1) * pct / 100.0
    f = int(k)
    c = f + 1
    if c >= len(data):
        return data[-1]
    return data[f] + (k - f) * (data[c] - data[f])


def compute_baselines(db: Database) -> dict[int, DistrictBaseline]:
    """
    Compute market baselines for each target district from all stored
    listings that have valid price and area data.

    Returns a dict mapping district number to DistrictBaseline.
    """
    baselines: dict[int, DistrictBaseline] = {}

    for district in config.TARGET_DISTRICTS:
        rows = db.get_listings_for_district(district)
        prices_per_sqm = [
            r["price_per_sqm"]
            for r in rows
            if r["price_per_sqm"] and r["price_per_sqm"] > 0
        ]

        bl = DistrictBaseline(district=district, count=len(prices_per_sqm))

        if len(prices_per_sqm) < config.BASELINE_MIN_LISTINGS:
            logger.warning(
                "District %d: only %d valid listings (need %d for baseline)",
                district, len(prices_per_sqm), config.BASELINE_MIN_LISTINGS,
            )
            baselines[district] = bl
            continue

        bl.mean_price_per_sqm = statistics.mean(prices_per_sqm)
        bl.median_price_per_sqm = statistics.median(prices_per_sqm)
        bl.p25_price_per_sqm = _percentile(prices_per_sqm, 25)
        bl.p75_price_per_sqm = _percentile(prices_per_sqm, 75)
        bl.min_price_per_sqm = min(prices_per_sqm)
        bl.max_price_per_sqm = max(prices_per_sqm)

        # Size-band breakdown
        small = [r["price_per_sqm"] for r in rows
                 if r["price_per_sqm"] and r["area_sqm"] and r["area_sqm"] < 50]
        medium = [r["price_per_sqm"] for r in rows
                  if r["price_per_sqm"] and r["area_sqm"] and 50 <= r["area_sqm"] <= 80]
        large = [r["price_per_sqm"] for r in rows
                 if r["price_per_sqm"] and r["area_sqm"] and r["area_sqm"] > 80]

        if small:
            bl.small_median = statistics.median(small)
        if medium:
            bl.medium_median = statistics.median(medium)
        if large:
            bl.large_median = statistics.median(large)

        # Per-source breakdown
        source_groups: dict[str, list[float]] = {}
        for r in rows:
            if r["price_per_sqm"] and r["price_per_sqm"] > 0:
                src = r["source"]
                source_groups.setdefault(src, []).append(r["price_per_sqm"])
        for src, vals in source_groups.items():
            bl.source_medians[src] = statistics.median(vals)

        logger.info(
            "District %d baseline: median=%.0f HUF/m2 (%d listings)",
            district, bl.median_price_per_sqm, bl.count,
        )
        baselines[district] = bl

    return baselines


def get_baseline_for_listing(
    baselines: dict[int, DistrictBaseline],
    district: Optional[int],
    area_sqm: Optional[float],
) -> float:
    """
    Return the most appropriate baseline price/sqm for a listing, choosing
    the size-band median if available, otherwise the district median.
    """
    if district is None or district not in baselines:
        # Fallback to average across all districts
        vals = [b.median_price_per_sqm for b in baselines.values() if b.median_price_per_sqm > 0]
        return statistics.mean(vals) if vals else 0.0

    bl = baselines[district]
    if area_sqm and bl.small_median and area_sqm < 50:
        return bl.small_median
    if area_sqm and bl.large_median and area_sqm > 80:
        return bl.large_median
    if bl.medium_median:
        return bl.medium_median
    return bl.median_price_per_sqm


def compute_discount(price_per_sqm: float, baseline: float) -> float:
    """
    Compute discount percentage.  Positive means the listing is below baseline.
    e.g. 20.0 means 20% cheaper than baseline.
    """
    if baseline <= 0 or price_per_sqm <= 0:
        return 0.0
    return round((1 - price_per_sqm / baseline) * 100, 1)
