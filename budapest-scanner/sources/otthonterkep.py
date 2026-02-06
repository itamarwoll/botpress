"""
Scraper for otthonterkep.hu – Hungarian property portal with map-based search.

Verified URL structure (Feb 2026):
  https://otthonterkep.hu/lakas+budapest/budapest/elado/0/0/0/{offset}

  - "budapest" as the county segment filters to Budapest-only results
  - Offset is the last path segment: 0, 20, 40, 60, ... (20 results per page)
  - Results contain ALL Budapest districts; we filter to V/VI/VII by checking
    the listing detail URL which contains the district (e.g. "budapest-vii-kerulet")

Card structure (div.card.property):
  - Title/link: h5.card-title > a.card-header-link  (href contains district + listing ID)
  - Price: h4.fw-price (e.g. "48 500 000 Ft")
  - Price/sqm: small.text-muted containing "Ft/m2"
  - Data fields in div.d-flex.text-muted > div.col-6:
      Alapterulet (area), Telekterulet (plot), Szobaszam (rooms), Emelet (floor)
      Each field has a span.fw-bolder with the value
  - Images: img inside a.card-header-link (hosted on images2.ingatlantajolo.hu)
"""

from __future__ import annotations

import logging
import re
from typing import Iterator

from bs4 import BeautifulSoup

from sources.base import BaseSource
from storage.models import RawListing

logger = logging.getLogger(__name__)

# Roman numeral to integer mapping for districts found in URLs
_ROMAN_TO_INT = {
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7,
    "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12, "xiii": 13,
    "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18,
    "xix": 19, "xx": 20, "xxi": 21, "xxii": 22, "xxiii": 23,
}

_TARGET_DISTRICTS_SET = {5, 6, 7}

_ITEMS_PER_PAGE = 20


class OtthonterkepSource(BaseSource):
    SOURCE_NAME = "otthonterkep"
    BASE_URL = "https://otthonterkep.hu"

    # Override: this source fetches all Budapest listings in one pass and
    # filters by district afterwards, so we don't iterate per-district.
    def fetch_listings(self) -> Iterator[RawListing]:
        """
        Crawl otthonterkep.hu Budapest listings and yield those in target
        districts (V, VI, VII).
        """
        from datetime import datetime, timezone
        import config

        total_yielded = 0
        offset = 0
        consecutive_empty = 0

        logger.info("[%s] Starting crawl for Budapest (filtering to districts %s)",
                    self.SOURCE_NAME, config.TARGET_DISTRICTS)

        while offset < config.MAX_PAGES_PER_SOURCE * _ITEMS_PER_PAGE:
            try:
                listings = list(self._fetch_page_by_offset(offset))
            except Exception:
                logger.exception("[%s] Error fetching offset %d", self.SOURCE_NAME, offset)
                consecutive_empty += 1
                if consecutive_empty >= 3:
                    logger.warning("[%s] 3 consecutive failures, stopping", self.SOURCE_NAME)
                    break
                offset += _ITEMS_PER_PAGE
                self._polite_delay()
                continue

            if not listings:
                consecutive_empty += 1
                if consecutive_empty >= 2:
                    logger.info("[%s] No more listings after offset %d", self.SOURCE_NAME, offset)
                    break
            else:
                consecutive_empty = 0

            for listing in listings:
                listing.source = self.SOURCE_NAME
                listing.scraped_at = datetime.now(timezone.utc)
                listing.compute_price_per_sqm()
                if listing.district in _TARGET_DISTRICTS_SET and self._passes_filters(listing):
                    total_yielded += 1
                    yield listing

            offset += _ITEMS_PER_PAGE
            self._polite_delay()

        logger.info("[%s] Crawl complete – %d listings yielded for target districts",
                    self.SOURCE_NAME, total_yielded)

    def _fetch_page(self, district: int, page: int) -> Iterator[RawListing]:
        """Not used directly – see fetch_listings override."""
        yield from self._fetch_page_by_offset((page - 1) * _ITEMS_PER_PAGE)

    def _fetch_page_by_offset(self, offset: int) -> Iterator[RawListing]:
        url = f"{self.BASE_URL}/lakas+budapest/budapest/elado/0/0/0/{offset}"
        logger.debug("[otthonterkep] Fetching %s", url)
        resp = self._get(url)
        soup = BeautifulSoup(resp.text, "lxml")

        cards = soup.select("div.card.property")
        if not cards:
            logger.debug("[otthonterkep] No cards at offset %d", offset)
            return

        for card in cards:
            try:
                listing = self._parse_card(card)
                if listing:
                    yield listing
            except Exception:
                logger.debug("[otthonterkep] Card parse error", exc_info=True)

    def _parse_card(self, card) -> RawListing | None:
        # --- Link and title ---
        title_link = card.select_one("h5.card-title a.card-header-link, h5.card-title a")
        if not title_link:
            return None
        link = title_link.get("href", "")
        if link and not link.startswith("http"):
            link = self.BASE_URL + link
        title = title_link.get_text(strip=True)

        # --- Native ID from URL (last numeric segment) ---
        id_match = re.search(r"/(\d{5,})(?:\?|$)", link)
        if not id_match:
            return None
        native_id = id_match.group(1)

        # --- District from URL ---
        district = None
        district_match = re.search(r"budapest[+-](\w+)[+-]ker", link, re.I)
        if district_match:
            roman = district_match.group(1).lower()
            district = _ROMAN_TO_INT.get(roman)

        # --- Price ---
        price_huf = None
        price_el = card.select_one("h4.fw-price, h4.fw-bold")
        if price_el:
            price_huf = self._normalize_price_huf(price_el.get_text())

        # --- Price per sqm ---
        price_per_sqm = None
        for small in card.find_all("small", class_="text-muted"):
            text = small.get_text(strip=True)
            if "Ft/m2" in text:
                price_per_sqm = self._parse_float(text.replace("Ft/m2", "").strip())
                break

        # --- Area, rooms, floor from the data columns ---
        area_sqm = None
        rooms = None
        floor = None
        floor_int = None

        bold_spans = card.select("span.fw-bolder")
        # Order in the card: [area, plot_size, rooms, floor]
        if len(bold_spans) >= 4:
            # Area
            area_text = bold_spans[0].get_text(strip=True)
            area_sqm = self._parse_float(area_text.replace("m2", "").strip())

            # Rooms (index 2)
            rooms_text = bold_spans[2].get_text(strip=True)
            rooms = self._parse_float(rooms_text)

            # Floor (index 3)
            floor_text = bold_spans[3].get_text(strip=True)
            if floor_text and floor_text not in ("nincs megadva", "nincs"):
                if "foldszint" in floor_text.lower():
                    floor_int = 0
                else:
                    floor_int = self._parse_int(floor_text)
        elif len(bold_spans) >= 1:
            # Fallback: try parsing from card text
            text = card.get_text(" ", strip=True)
            m = re.search(r"Alapterulet:\s*([\d.,]+)\s*m2", text)
            if m:
                area_sqm = self._parse_float(m.group(1))
            m = re.search(r"Szobaszam:\s*([\d.,]+)", text)
            if m:
                rooms = self._parse_float(m.group(1))

        # --- Images ---
        image_urls = []
        for img in card.find_all("img", src=True):
            src = img["src"]
            if "ingatlantajolo" in src or ("ingatlan" in src and "logo" not in src.lower()):
                image_urls.append(src)
        # Also check data-src for lazy-loaded images
        for img in card.find_all("img", attrs={"data-src": True}):
            src = img["data-src"]
            if src and "placeholder" not in src.lower():
                image_urls.append(src)

        # --- Sub-area from title (street name or neighbourhood) ---
        sub_area = ""
        # Title is typically "City District. Street" – extract street part
        parts = title.split(",")
        if len(parts) > 1:
            sub_area = parts[-1].strip()

        return RawListing(
            source=self.SOURCE_NAME,
            native_id=native_id,
            url=link,
            title=title,
            district=district,
            address=title,  # Best location info available
            sub_area=sub_area,
            price_huf=price_huf,
            price_per_sqm=price_per_sqm,
            area_sqm=area_sqm,
            rooms=rooms,
            floor=floor_int,
            image_urls=image_urls[:5],
        )
