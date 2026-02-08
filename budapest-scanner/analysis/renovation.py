"""
Renovation cost and duration estimation.

Given a listing's current condition class, area, and a target finish level,
estimates the renovation budget (HUF) and duration (weeks).

The model uses per-sqm cost tables from config.py and applies adjustments
for property size (economies of scale for larger units, higher per-sqm
overhead for small units).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import config
from analysis.image_analyzer import (
    CONDITION_BASIC,
    CONDITION_HIGH,
    CONDITION_MID,
    CONDITION_POOR,
    CONDITION_UNKNOWN,
)

logger = logging.getLogger(__name__)

# Finish levels that we estimate for
FINISH_LEVELS = ["basic", "mid", "high"]

# Map condition class to the cost-table key prefix
_CONDITION_TO_KEY = {
    CONDITION_POOR: "from_poor",
    CONDITION_BASIC: "from_basic",
    CONDITION_MID: "from_mid",
    CONDITION_HIGH: "from_high",
    CONDITION_UNKNOWN: "from_basic",  # conservative default
}


@dataclass
class RenovationEstimate:
    """Cost and duration estimate for one finish level."""
    target_finish: str
    cost_huf: int
    duration_weeks: float
    cost_per_sqm: int


def estimate_renovation(
    area_sqm: float,
    current_condition: str,
    target_finish: str,
) -> RenovationEstimate:
    """
    Estimate renovation cost and duration for a single target finish level.
    """
    condition_key = _CONDITION_TO_KEY.get(current_condition, "from_basic")

    # Base cost per sqm
    cost_table = config.RENOVATION_COST_PER_SQM.get(target_finish, {})
    base_cost_per_sqm = cost_table.get(condition_key, 0)

    # Size adjustment: small apartments (<40 sqm) have higher per-sqm costs,
    # large apartments (>100 sqm) benefit from economies of scale
    size_factor = 1.0
    if area_sqm < 40:
        size_factor = 1.15  # 15% overhead for small units
    elif area_sqm > 100:
        size_factor = 0.90  # 10% discount for large units

    adjusted_cost_per_sqm = int(base_cost_per_sqm * size_factor)
    total_cost = int(adjusted_cost_per_sqm * area_sqm)

    # Duration
    weeks_table = config.RENOVATION_WEEKS_BASE.get(target_finish, {})
    base_weeks = weeks_table.get(condition_key, 0)

    # Extra weeks for larger properties
    extra_weeks = 0.0
    if area_sqm > 50:
        extra_10sqm = (area_sqm - 50) / 10.0
        extra_weeks = extra_10sqm * config.RENOVATION_WEEKS_PER_10SQM_EXTRA

    total_weeks = round(base_weeks + extra_weeks, 1)

    return RenovationEstimate(
        target_finish=target_finish,
        cost_huf=total_cost,
        duration_weeks=total_weeks,
        cost_per_sqm=adjusted_cost_per_sqm,
    )


def estimate_all_levels(
    area_sqm: Optional[float],
    current_condition: str,
) -> dict[str, RenovationEstimate]:
    """
    Compute renovation estimates for all three finish levels.

    Returns a dict keyed by finish level name.
    """
    if not area_sqm or area_sqm <= 0:
        return {}

    results = {}
    for level in FINISH_LEVELS:
        results[level] = estimate_renovation(area_sqm, current_condition, level)

    return results


def compute_uplift(
    purchase_price: int,
    area_sqm: float,
    district: int,
    reno_estimate: RenovationEstimate,
) -> int:
    """
    Estimate value uplift = (target market value after reno) - purchase price - reno cost.

    A positive number indicates expected profit.
    """
    target_prices = config.TARGET_PRICE_PER_SQM_AFTER_RENO.get(district, {})
    target_psqm = target_prices.get(reno_estimate.target_finish, 0)

    if not target_psqm:
        return 0

    target_value = int(target_psqm * area_sqm)
    uplift = target_value - purchase_price - reno_estimate.cost_huf
    return uplift
