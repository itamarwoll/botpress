"""
Deal scoring engine.

Combines all available signals into a single numeric deal score (0-100)
that allows sorting listings from most to least interesting.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Optional

import config
from analysis.image_analyzer import (
    CONDITION_POOR,
    CONDITION_BASIC,
    CONDITION_MID,
    CONDITION_HIGH,
    CONDITION_UNKNOWN,
    classify_condition,
)
from analysis.market_baseline import (
    DistrictBaseline,
    compute_discount,
    get_baseline_for_listing,
)
from analysis.renovation import (
    FINISH_LEVELS,
    compute_uplift,
    estimate_all_levels,
)
from storage.database import Database

logger = logging.getLogger(__name__)


@dataclass
class ScoredListing:
    """A listing with all analysis fields populated."""
    id: int
    source: str
    native_id: str
    url: str
    title: str
    district: Optional[int]
    address: str
    area_sqm: Optional[float]
    rooms: Optional[float]
    price_huf: Optional[int]
    price_per_sqm: Optional[float]
    building_type: str
    condition_text: str

    # Analysis
    condition_class: str
    condition_confidence: float
    baseline_price_per_sqm: float
    discount_pct: float

    # Renovation estimates (per finish level)
    reno_basic_cost: int
    reno_basic_weeks: float
    reno_mid_cost: int
    reno_mid_weeks: float
    reno_high_cost: int
    reno_high_weeks: float

    # Uplift estimates
    uplift_basic: int
    uplift_mid: int
    uplift_high: int
    best_uplift: int
    best_uplift_level: str

    # Flags
    is_new: bool
    has_price_drop: bool

    # Final score
    deal_score: float


def _condition_score(condition_class: str, discount_pct: float) -> float:
    """
    Score based on condition + discount combination.

    Heavy discount + poor condition is actually attractive (gut reno play).
    Moderate discount + good condition is also attractive (light touch).
    """
    base = {
        CONDITION_POOR: 30.0,     # Only appealing if big discount
        CONDITION_BASIC: 50.0,
        CONDITION_MID: 65.0,
        CONDITION_HIGH: 80.0,
        CONDITION_UNKNOWN: 45.0,
    }.get(condition_class, 45.0)

    # Boost poor condition if discount is large
    if condition_class == CONDITION_POOR and discount_pct > 25:
        base += 20.0
    elif condition_class == CONDITION_POOR and discount_pct > 15:
        base += 10.0

    return min(100.0, base)


def score_listings(
    db: Database,
    baselines: dict[int, DistrictBaseline],
    analyze_images: bool = True,
) -> list[ScoredListing]:
    """
    Score every listing in the database and return them sorted by deal_score
    descending.
    """
    rows = db.get_all_listings()
    scored: list[ScoredListing] = []

    for row in rows:
        listing_id = row["id"]
        district = row["district"]
        area_sqm = row["area_sqm"]
        price_huf = row["price_huf"]
        price_per_sqm = row["price_per_sqm"]

        if not price_huf or not area_sqm or not price_per_sqm:
            continue

        # --- Condition classification ---
        image_urls = json.loads(row["image_urls"]) if row["image_urls"] else []
        if analyze_images:
            cond_cls, cond_conf = classify_condition(
                image_urls,
                condition_text=row["condition_text"] or "",
                description=row["description"] or "",
            )
        else:
            cond_cls, cond_conf = classify_condition(
                [],  # skip image download
                condition_text=row["condition_text"] or "",
                description=row["description"] or "",
            )

        # Save condition to DB
        db.update_condition(listing_id, cond_cls, cond_conf)

        # --- Market baseline ---
        baseline = get_baseline_for_listing(baselines, district, area_sqm)
        discount = compute_discount(price_per_sqm, baseline)

        # --- Renovation estimates ---
        reno = estimate_all_levels(area_sqm, cond_cls)

        reno_basic = reno.get("basic")
        reno_mid = reno.get("mid")
        reno_high = reno.get("high")

        reno_basic_cost = reno_basic.cost_huf if reno_basic else 0
        reno_basic_weeks = reno_basic.duration_weeks if reno_basic else 0
        reno_mid_cost = reno_mid.cost_huf if reno_mid else 0
        reno_mid_weeks = reno_mid.duration_weeks if reno_mid else 0
        reno_high_cost = reno_high.cost_huf if reno_high else 0
        reno_high_weeks = reno_high.duration_weeks if reno_high else 0

        # --- Uplift ---
        uplift_basic = 0
        uplift_mid = 0
        uplift_high = 0
        if district and reno_basic:
            uplift_basic = compute_uplift(price_huf, area_sqm, district, reno_basic)
        if district and reno_mid:
            uplift_mid = compute_uplift(price_huf, area_sqm, district, reno_mid)
        if district and reno_high:
            uplift_high = compute_uplift(price_huf, area_sqm, district, reno_high)

        best_uplift = max(uplift_basic, uplift_mid, uplift_high)
        if best_uplift == uplift_high:
            best_uplift_level = "high"
        elif best_uplift == uplift_mid:
            best_uplift_level = "mid"
        else:
            best_uplift_level = "basic"

        # --- Flags ---
        is_new = db.is_new_listing(listing_id, hours=config.NEW_LISTING_HOURS)
        has_price_drop = db.has_price_drop(listing_id)

        # --- Composite score ---
        # Discount component (0-100 scale, where 30%+ discount -> 100)
        discount_score = min(100.0, max(0.0, discount * 100.0 / 30.0))

        # Uplift component (0-100 scale, normalised by purchase price)
        uplift_pct = best_uplift / price_huf * 100.0 if price_huf else 0
        uplift_score = min(100.0, max(0.0, uplift_pct * 2))  # 50% uplift -> 100

        # Condition component
        cond_score = _condition_score(cond_cls, discount)

        # Freshness component
        freshness_score = config.NEW_LISTING_BONUS * 10.0 if is_new else 0.0

        # Price drop component
        pricedrop_score = config.PRICE_DROP_BONUS * 6.67 if has_price_drop else 0.0

        deal_score = (
            config.SCORE_WEIGHT_DISCOUNT * discount_score
            + config.SCORE_WEIGHT_UPLIFT * uplift_score
            + config.SCORE_WEIGHT_CONDITION * cond_score
            + config.SCORE_WEIGHT_FRESHNESS * freshness_score
            + config.SCORE_WEIGHT_PRICE_DROP * pricedrop_score
        )
        deal_score = round(min(100.0, max(0.0, deal_score)), 1)

        scored.append(ScoredListing(
            id=listing_id,
            source=row["source"],
            native_id=row["native_id"],
            url=row["url"],
            title=row["title"] or "",
            district=district,
            address=row["address"] or "",
            area_sqm=area_sqm,
            rooms=row["rooms"],
            price_huf=price_huf,
            price_per_sqm=price_per_sqm,
            building_type=row["building_type"] or "",
            condition_text=row["condition_text"] or "",
            condition_class=cond_cls,
            condition_confidence=cond_conf,
            baseline_price_per_sqm=baseline,
            discount_pct=discount,
            reno_basic_cost=reno_basic_cost,
            reno_basic_weeks=reno_basic_weeks,
            reno_mid_cost=reno_mid_cost,
            reno_mid_weeks=reno_mid_weeks,
            reno_high_cost=reno_high_cost,
            reno_high_weeks=reno_high_weeks,
            uplift_basic=uplift_basic,
            uplift_mid=uplift_mid,
            uplift_high=uplift_high,
            best_uplift=best_uplift,
            best_uplift_level=best_uplift_level,
            is_new=is_new,
            has_price_drop=has_price_drop,
            deal_score=deal_score,
        ))

    scored.sort(key=lambda s: s.deal_score, reverse=True)
    logger.info("Scored %d listings, top score=%.1f", len(scored),
                scored[0].deal_score if scored else 0)
    return scored
