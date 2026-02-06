"""
SQLite-backed persistent storage for listings and price history.

Handles upsert logic, price-change tracking and cross-source dedup hints.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from storage.models import RawListing, StoredListing
import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
_SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT NOT NULL,
    native_id       TEXT NOT NULL,
    url             TEXT NOT NULL,
    title           TEXT DEFAULT '',
    description     TEXT DEFAULT '',

    district        INTEGER,
    address         TEXT DEFAULT '',
    sub_area        TEXT DEFAULT '',

    price_huf       INTEGER,
    area_sqm        REAL,
    rooms           REAL,
    price_per_sqm   REAL,

    building_type   TEXT DEFAULT '',
    floor           INTEGER,
    year_built      INTEGER,
    condition_text  TEXT DEFAULT '',
    heating         TEXT DEFAULT '',
    balcony         INTEGER DEFAULT 0,
    elevator        INTEGER DEFAULT 0,

    image_urls      TEXT DEFAULT '[]',
    tags            TEXT DEFAULT '[]',

    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL,
    last_price      INTEGER,
    fingerprint     TEXT DEFAULT '',

    condition_class       TEXT,
    condition_confidence  REAL,

    UNIQUE(source, native_id)
);

CREATE TABLE IF NOT EXISTS price_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    price_huf   INTEGER NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_listings_district ON listings(district);
CREATE INDEX IF NOT EXISTS idx_listings_source ON listings(source);
CREATE INDEX IF NOT EXISTS idx_listings_fingerprint ON listings(fingerprint);
CREATE INDEX IF NOT EXISTS idx_price_history_listing ON price_history(listing_id);
"""


class Database:
    """Thin wrapper around SQLite for listing storage."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or str(config.DB_PATH)
        self.conn: Optional[sqlite3.Connection] = None

    # -- lifecycle -----------------------------------------------------------

    def open(self) -> None:
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(_SCHEMA)
        self.conn.commit()
        logger.info("Database opened at %s", self.db_path)

    def close(self) -> None:
        if self.conn:
            self.conn.close()
            self.conn = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    # -- upsert --------------------------------------------------------------

    def upsert_listing(self, raw: RawListing) -> tuple[int, bool, bool]:
        """
        Insert or update a listing.

        Returns (listing_id, is_new, has_price_change).
        """
        assert self.conn is not None
        now = datetime.now(timezone.utc).isoformat()
        raw.compute_price_per_sqm()

        cur = self.conn.execute(
            "SELECT id, price_huf, first_seen FROM listings "
            "WHERE source = ? AND native_id = ?",
            (raw.source, raw.native_id),
        )
        row = cur.fetchone()

        is_new = row is None
        has_price_change = False

        if is_new:
            cur = self.conn.execute(
                """INSERT INTO listings
                   (source, native_id, url, title, description,
                    district, address, sub_area,
                    price_huf, area_sqm, rooms, price_per_sqm,
                    building_type, floor, year_built, condition_text,
                    heating, balcony, elevator,
                    image_urls, tags,
                    first_seen, last_seen, last_price, fingerprint)
                   VALUES (?,?,?,?,?, ?,?,?, ?,?,?,?, ?,?,?,?, ?,?,?, ?,?, ?,?,?,?)""",
                (
                    raw.source, raw.native_id, raw.url, raw.title, raw.description,
                    raw.district, raw.address, raw.sub_area,
                    raw.price_huf, raw.area_sqm, raw.rooms, raw.price_per_sqm,
                    raw.building_type, raw.floor, raw.year_built, raw.condition_text,
                    raw.heating, int(raw.balcony), int(raw.elevator),
                    json.dumps(raw.image_urls), json.dumps(raw.tags),
                    now, now, raw.price_huf, raw.fingerprint(),
                ),
            )
            listing_id = cur.lastrowid

            # First price history entry
            if raw.price_huf:
                self.conn.execute(
                    "INSERT INTO price_history (listing_id, price_huf, recorded_at) VALUES (?,?,?)",
                    (listing_id, raw.price_huf, now),
                )
        else:
            listing_id = row["id"]
            old_price = row["price_huf"]

            # Detect price change
            if raw.price_huf and old_price and raw.price_huf != old_price:
                has_price_change = True
                self.conn.execute(
                    "INSERT INTO price_history (listing_id, price_huf, recorded_at) VALUES (?,?,?)",
                    (listing_id, raw.price_huf, now),
                )

            self.conn.execute(
                """UPDATE listings SET
                   url=?, title=?, description=?,
                   district=?, address=?, sub_area=?,
                   price_huf=?, area_sqm=?, rooms=?, price_per_sqm=?,
                   building_type=?, floor=?, year_built=?, condition_text=?,
                   heating=?, balcony=?, elevator=?,
                   image_urls=?, tags=?,
                   last_seen=?, last_price=?, fingerprint=?
                   WHERE id=?""",
                (
                    raw.url, raw.title, raw.description,
                    raw.district, raw.address, raw.sub_area,
                    raw.price_huf, raw.area_sqm, raw.rooms, raw.price_per_sqm,
                    raw.building_type, raw.floor, raw.year_built, raw.condition_text,
                    raw.heating, int(raw.balcony), int(raw.elevator),
                    json.dumps(raw.image_urls), json.dumps(raw.tags),
                    now, raw.price_huf, raw.fingerprint(),
                    listing_id,
                ),
            )

        self.conn.commit()
        return listing_id, is_new, has_price_change

    # -- queries -------------------------------------------------------------

    def get_all_listings(self, district: Optional[int] = None) -> list[sqlite3.Row]:
        assert self.conn is not None
        if district:
            return self.conn.execute(
                "SELECT * FROM listings WHERE district = ? ORDER BY price_per_sqm",
                (district,),
            ).fetchall()
        return self.conn.execute(
            "SELECT * FROM listings ORDER BY district, price_per_sqm"
        ).fetchall()

    def get_listings_for_district(self, district: int) -> list[sqlite3.Row]:
        assert self.conn is not None
        return self.conn.execute(
            "SELECT * FROM listings WHERE district = ? AND price_huf IS NOT NULL "
            "AND area_sqm IS NOT NULL AND area_sqm > 0",
            (district,),
        ).fetchall()

    def get_price_history(self, listing_id: int) -> list[sqlite3.Row]:
        assert self.conn is not None
        return self.conn.execute(
            "SELECT * FROM price_history WHERE listing_id = ? ORDER BY recorded_at",
            (listing_id,),
        ).fetchall()

    def has_price_drop(self, listing_id: int) -> bool:
        """True if the latest price is lower than any previous price."""
        history = self.get_price_history(listing_id)
        if len(history) < 2:
            return False
        prices = [h["price_huf"] for h in history]
        return prices[-1] < max(prices[:-1])

    def is_new_listing(self, listing_id: int, hours: float = 48.0) -> bool:
        assert self.conn is not None
        row = self.conn.execute(
            "SELECT first_seen FROM listings WHERE id = ?", (listing_id,)
        ).fetchone()
        if not row:
            return False
        first = datetime.fromisoformat(row["first_seen"])
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        age_hours = (datetime.now(timezone.utc) - first).total_seconds() / 3600
        return age_hours <= hours

    def update_condition(
        self, listing_id: int, condition_class: str, confidence: float
    ) -> None:
        assert self.conn is not None
        self.conn.execute(
            "UPDATE listings SET condition_class=?, condition_confidence=? WHERE id=?",
            (condition_class, confidence, listing_id),
        )
        self.conn.commit()

    def get_listing_count(self) -> int:
        assert self.conn is not None
        row = self.conn.execute("SELECT COUNT(*) as cnt FROM listings").fetchone()
        return row["cnt"] if row else 0

    def get_listing_count_by_source(self) -> dict[str, int]:
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT source, COUNT(*) as cnt FROM listings GROUP BY source"
        ).fetchall()
        return {r["source"]: r["cnt"] for r in rows}

    def find_cross_source_duplicates(self) -> list[list[sqlite3.Row]]:
        """Find listings that likely refer to the same property across sources."""
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT fingerprint, COUNT(*) as cnt FROM listings "
            "WHERE fingerprint != '' GROUP BY fingerprint HAVING cnt > 1"
        ).fetchall()
        groups = []
        for r in rows:
            members = self.conn.execute(
                "SELECT * FROM listings WHERE fingerprint = ?",
                (r["fingerprint"],),
            ).fetchall()
            groups.append(members)
        return groups
