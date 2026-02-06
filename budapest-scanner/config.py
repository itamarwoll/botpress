"""
Central configuration for Budapest Property Scanner.

All tuneable parameters are defined here. Override via environment variables
where noted, or edit the defaults directly for permanent changes.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "listings.db"
REPORT_DIR = DATA_DIR / "reports"
IMAGE_CACHE_DIR = DATA_DIR / "images"

# ---------------------------------------------------------------------------
# Target location filters
# ---------------------------------------------------------------------------
TARGET_DISTRICTS = [5, 6, 7]  # Budapest districts of interest

# ---------------------------------------------------------------------------
# Listing filters
# ---------------------------------------------------------------------------
MIN_AREA_SQM = int(os.environ.get("BP_MIN_AREA", "20"))
MAX_AREA_SQM = int(os.environ.get("BP_MAX_AREA", "300"))
MIN_PRICE_HUF = int(os.environ.get("BP_MIN_PRICE", "10000000"))       # 10M HUF
MAX_PRICE_HUF = int(os.environ.get("BP_MAX_PRICE", "250000000"))      # 250M HUF
MIN_ROOMS = float(os.environ.get("BP_MIN_ROOMS", "1"))
MAX_ROOMS = float(os.environ.get("BP_MAX_ROOMS", "10"))

# ---------------------------------------------------------------------------
# Scraping behaviour
# ---------------------------------------------------------------------------
REQUEST_TIMEOUT_SECONDS = int(os.environ.get("BP_TIMEOUT", "30"))
REQUEST_DELAY_SECONDS = float(os.environ.get("BP_DELAY", "2.0"))  # politeness delay
MAX_PAGES_PER_SOURCE = int(os.environ.get("BP_MAX_PAGES", "50"))
MAX_RETRIES = int(os.environ.get("BP_MAX_RETRIES", "3"))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
MAX_IMAGES_PER_LISTING = int(os.environ.get("BP_MAX_IMAGES", "5"))

# ---------------------------------------------------------------------------
# Market baseline parameters
# ---------------------------------------------------------------------------
# Minimum number of listings needed to compute a reliable baseline
BASELINE_MIN_LISTINGS = int(os.environ.get("BP_BASELINE_MIN", "3"))
# Percentile used as the "typical" market price/sqm (50 = median)
BASELINE_PERCENTILE = int(os.environ.get("BP_BASELINE_PCTILE", "50"))
# A listing is flagged as "below market" when its price/sqm is this many
# percent below the baseline for its district
DISCOUNT_THRESHOLD_PCT = float(os.environ.get("BP_DISCOUNT_THRESH", "15.0"))

# ---------------------------------------------------------------------------
# Renovation cost model (HUF per square metre)
# ---------------------------------------------------------------------------
# These are approximate 2024-2025 Budapest rates
RENOVATION_COST_PER_SQM = {
    "basic": {
        "from_poor":    180_000,
        "from_basic":    60_000,
        "from_mid":      20_000,
        "from_high":          0,
    },
    "mid": {
        "from_poor":    280_000,
        "from_basic":   160_000,
        "from_mid":      80_000,
        "from_high":     20_000,
    },
    "high": {
        "from_poor":    450_000,
        "from_basic":   320_000,
        "from_mid":     200_000,
        "from_high":     80_000,
    },
}

# Duration in weeks per sqm (approximate, scales with area)
RENOVATION_WEEKS_BASE = {
    "basic": {
        "from_poor":    8,
        "from_basic":   4,
        "from_mid":     2,
        "from_high":    0,
    },
    "mid": {
        "from_poor":   12,
        "from_basic":   8,
        "from_mid":     5,
        "from_high":    2,
    },
    "high": {
        "from_poor":   18,
        "from_basic":  14,
        "from_mid":    10,
        "from_high":    5,
    },
}

# Additional weeks per 10 sqm above 50 sqm
RENOVATION_WEEKS_PER_10SQM_EXTRA = 0.5

# ---------------------------------------------------------------------------
# Target market price/sqm after renovation (HUF), by district and finish
# These represent the price/sqm you can expect to sell or rent at after
# achieving each finish level.  Based on 2024-2025 Budapest market data.
# ---------------------------------------------------------------------------
TARGET_PRICE_PER_SQM_AFTER_RENO = {
    5: {"basic": 1_400_000, "mid": 1_800_000, "high": 2_400_000},
    6: {"basic": 1_100_000, "mid": 1_400_000, "high": 1_900_000},
    7: {"basic": 1_000_000, "mid": 1_300_000, "high": 1_750_000},
}

# ---------------------------------------------------------------------------
# Scoring weights
# ---------------------------------------------------------------------------
SCORE_WEIGHT_DISCOUNT = float(os.environ.get("BP_W_DISCOUNT", "0.30"))
SCORE_WEIGHT_UPLIFT = float(os.environ.get("BP_W_UPLIFT", "0.35"))
SCORE_WEIGHT_CONDITION = float(os.environ.get("BP_W_CONDITION", "0.15"))
SCORE_WEIGHT_FRESHNESS = float(os.environ.get("BP_W_FRESHNESS", "0.10"))
SCORE_WEIGHT_PRICE_DROP = float(os.environ.get("BP_W_PRICEDROP", "0.10"))

# Points awarded for a recent price drop
PRICE_DROP_BONUS = 15.0
# Points awarded for a listing first seen within the last N hours
NEW_LISTING_HOURS = 48
NEW_LISTING_BONUS = 10.0

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG_LEVEL = os.environ.get("BP_LOG_LEVEL", "INFO")
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

# ---------------------------------------------------------------------------
# Ensure data directories exist
# ---------------------------------------------------------------------------
for _d in (DATA_DIR, REPORT_DIR, IMAGE_CACHE_DIR):
    _d.mkdir(parents=True, exist_ok=True)
