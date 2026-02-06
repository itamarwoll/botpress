"""
Abstract base class that every portal scraper must implement.

Each source module provides a concrete subclass that knows how to
fetch search result pages, parse individual listings, and yield
RawListing objects.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Iterator

import requests

import config
from storage.models import RawListing

logger = logging.getLogger(__name__)


class BaseSource(ABC):
    """Common contract for all portal scrapers."""

    # Subclasses must set these
    SOURCE_NAME: str = ""
    BASE_URL: str = ""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": config.USER_AGENT,
            "Accept-Language": "hu-HU,hu;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })

    # -- public interface ----------------------------------------------------

    def fetch_listings(self) -> Iterator[RawListing]:
        """
        Main entry point.  Yields RawListing objects for every qualifying
        listing found on this portal.
        """
        total = 0
        for district in config.TARGET_DISTRICTS:
            logger.info(
                "[%s] Starting crawl for district %d", self.SOURCE_NAME, district
            )
            page = 1
            consecutive_empty = 0
            while page <= config.MAX_PAGES_PER_SOURCE:
                try:
                    listings = list(self._fetch_page(district, page))
                except Exception:
                    logger.exception(
                        "[%s] Error fetching district %d page %d",
                        self.SOURCE_NAME, district, page,
                    )
                    consecutive_empty += 1
                    if consecutive_empty >= 3:
                        logger.warning(
                            "[%s] 3 consecutive failures for district %d, moving on",
                            self.SOURCE_NAME, district,
                        )
                        break
                    page += 1
                    self._polite_delay()
                    continue

                if not listings:
                    consecutive_empty += 1
                    if consecutive_empty >= 2:
                        logger.info(
                            "[%s] No more listings for district %d after page %d",
                            self.SOURCE_NAME, district, page,
                        )
                        break
                else:
                    consecutive_empty = 0

                for listing in listings:
                    listing.source = self.SOURCE_NAME
                    listing.district = district
                    listing.scraped_at = datetime.now(timezone.utc)
                    listing.compute_price_per_sqm()
                    if self._passes_filters(listing):
                        total += 1
                        yield listing

                page += 1
                self._polite_delay()

        logger.info("[%s] Crawl complete – %d listings yielded", self.SOURCE_NAME, total)

    # -- methods subclasses must implement -----------------------------------

    @abstractmethod
    def _fetch_page(self, district: int, page: int) -> Iterator[RawListing]:
        """Fetch one page of search results and yield parsed RawListings."""
        ...

    # -- helpers available to subclasses -------------------------------------

    def _get(self, url: str, **kwargs) -> requests.Response:
        """HTTP GET with retries and timeout."""
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                resp = self.session.get(
                    url, timeout=config.REQUEST_TIMEOUT_SECONDS, **kwargs
                )
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                logger.warning(
                    "[%s] GET %s attempt %d failed: %s",
                    self.SOURCE_NAME, url, attempt, exc,
                )
                if attempt < config.MAX_RETRIES:
                    time.sleep(2 ** attempt)
        raise requests.RequestException(f"All {config.MAX_RETRIES} attempts failed for {url}")

    @staticmethod
    def _polite_delay() -> None:
        time.sleep(config.REQUEST_DELAY_SECONDS)

    @staticmethod
    def _passes_filters(listing: RawListing) -> bool:
        """Apply global config filters to a single listing."""
        if listing.area_sqm is not None:
            if listing.area_sqm < config.MIN_AREA_SQM or listing.area_sqm > config.MAX_AREA_SQM:
                return False
        if listing.price_huf is not None:
            if listing.price_huf < config.MIN_PRICE_HUF or listing.price_huf > config.MAX_PRICE_HUF:
                return False
        if listing.rooms is not None:
            if listing.rooms < config.MIN_ROOMS or listing.rooms > config.MAX_ROOMS:
                return False
        return True

    @staticmethod
    def _parse_int(text: str | None) -> int | None:
        """Extract an integer from text, ignoring non-digit characters."""
        if not text:
            return None
        cleaned = "".join(c for c in text if c.isdigit())
        return int(cleaned) if cleaned else None

    @staticmethod
    def _parse_float(text: str | None) -> float | None:
        """Extract a float from text."""
        if not text:
            return None
        cleaned = text.replace(",", ".").replace("\xa0", "").replace(" ", "")
        digits = ""
        for c in cleaned:
            if c.isdigit() or c == ".":
                digits += c
        try:
            return float(digits) if digits else None
        except ValueError:
            return None

    @staticmethod
    def _normalize_price_huf(text: str | None) -> int | None:
        """
        Parse price text from Hungarian portals.
        Handles formats like '49.9 M Ft', '49 900 000 Ft', '49,9 MFt', etc.
        """
        if not text:
            return None
        text = text.strip().lower().replace("\xa0", " ").replace(",", ".")

        # Check for million shorthand
        multiplier = 1
        if "mft" in text or "m ft" in text or "millió" in text:
            multiplier = 1_000_000
            text = text.replace("mft", "").replace("m ft", "").replace("millió", "")
            text = text.replace("ft", "").strip()
        elif "mrd" in text:
            multiplier = 1_000_000_000
            text = text.replace("mrd", "").replace("ft", "").strip()
        else:
            text = text.replace("ft", "").replace("huf", "").strip()

        # Remove spaces used as thousands separators
        text = text.replace(" ", "")

        try:
            value = float(text) * multiplier
            return int(round(value))
        except (ValueError, TypeError):
            return None
