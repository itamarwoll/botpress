"""
Data models used throughout the scanner.

Plain dataclasses – no ORM dependency.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class RawListing:
    """A single listing as extracted by a source scraper, before DB storage."""

    source: str                          # e.g. "ingatlan", "realestate_hungary"
    native_id: str                       # portal-specific listing id
    url: str
    title: str = ""
    description: str = ""

    # Location
    district: Optional[int] = None       # 5, 6 or 7
    address: str = ""
    sub_area: str = ""                   # neighbourhood / street hint

    # Numerics
    price_huf: Optional[int] = None
    area_sqm: Optional[float] = None
    rooms: Optional[float] = None
    price_per_sqm: Optional[float] = None

    # Building info
    building_type: str = ""              # panel, brick, etc.
    floor: Optional[int] = None
    year_built: Optional[int] = None
    condition_text: str = ""             # condition as described on the portal
    heating: str = ""
    balcony: bool = False
    elevator: bool = False

    # Media
    image_urls: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    # Timestamps (set by scraper)
    scraped_at: Optional[datetime] = None

    def compute_price_per_sqm(self) -> None:
        if self.price_huf and self.area_sqm and self.area_sqm > 0:
            self.price_per_sqm = round(self.price_huf / self.area_sqm)

    def fingerprint(self) -> str:
        """Rough fingerprint for cross-source dedup (address + area + rooms)."""
        raw = f"{self.district}|{self.address.lower().strip()}|{self.area_sqm}|{self.rooms}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class StoredListing:
    """A listing as stored in the database, with analysis fields."""

    id: int
    source: str
    native_id: str
    url: str
    title: str
    description: str

    district: Optional[int]
    address: str
    sub_area: str

    price_huf: Optional[int]
    area_sqm: Optional[float]
    rooms: Optional[float]
    price_per_sqm: Optional[float]

    building_type: str
    floor: Optional[int]
    year_built: Optional[int]
    condition_text: str
    heating: str
    balcony: bool
    elevator: bool

    image_urls_json: str
    tags_json: str

    first_seen: str
    last_seen: str
    last_price: Optional[int]
    fingerprint: str

    # Analysis fields (populated after scoring)
    condition_class: Optional[str] = None
    condition_confidence: Optional[float] = None
    baseline_price_per_sqm: Optional[float] = None
    discount_pct: Optional[float] = None
    deal_score: Optional[float] = None
    is_new: bool = False
    has_price_drop: bool = False

    # Renovation estimates (populated after analysis)
    reno_basic_cost: Optional[int] = None
    reno_basic_weeks: Optional[float] = None
    reno_mid_cost: Optional[int] = None
    reno_mid_weeks: Optional[float] = None
    reno_high_cost: Optional[int] = None
    reno_high_weeks: Optional[float] = None

    uplift_basic: Optional[int] = None
    uplift_mid: Optional[int] = None
    uplift_high: Optional[int] = None
