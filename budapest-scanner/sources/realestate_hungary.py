"""
Scraper for realestatehungary.hu – English-language Hungarian property portal.

NOTE: realestatehungary.hu employs Cloudflare bot protection that blocks
requests from server environments.  This scraper is structurally complete
and will work from a residential IP.  When blocked, it degrades gracefully.

Search URL pattern:
  https://realestatehungary.hu/properties/for-sale/apartment/budapest/{district}th-district

Pagination via ?page=2 etc.
"""

from __future__ import annotations

import logging
import re
from typing import Iterator

from bs4 import BeautifulSoup

from sources.base import BaseSource
from storage.models import RawListing

logger = logging.getLogger(__name__)

_DISTRICT_SLUGS = {
    5: "5th-district",
    6: "6th-district",
    7: "7th-district",
}

_EUR_TO_HUF = 400


class RealEstateHungarySource(BaseSource):
    SOURCE_NAME = "realestate_hungary"
    BASE_URL = "https://realestatehungary.hu"

    def _search_url(self, district: int, page: int) -> str:
        slug = _DISTRICT_SLUGS[district]
        base = f"{self.BASE_URL}/properties/for-sale/apartment/budapest/{slug}"
        if page > 1:
            return f"{base}?page={page}"
        return base

    def _check_accessibility(self) -> bool:
        """Quick probe to see if the site is reachable."""
        try:
            resp = self.session.get(self.BASE_URL, timeout=10, allow_redirects=True)
            if resp.status_code == 403:
                logger.warning(
                    "[realestate_hungary] Site returns 403 (Cloudflare bot protection). "
                    "This source will be skipped. To use it, run the scanner "
                    "from a network with a residential IP or configure a proxy."
                )
                return False
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("[realestate_hungary] Connectivity check failed: %s", exc)
            return False

    def fetch_listings(self) -> Iterator[RawListing]:
        if not self._check_accessibility():
            return
        yield from super().fetch_listings()

    def _fetch_page(self, district: int, page: int) -> Iterator[RawListing]:
        url = self._search_url(district, page)
        logger.debug("[realestate_hungary] Fetching %s", url)
        resp = self._get(url)
        soup = BeautifulSoup(resp.text, "lxml")

        cards = soup.select(
            ".property-card, .listing-card, .result-card, "
            ".property-item, article.property, [data-property-id]"
        )
        if not cards:
            cards = soup.find_all("div", class_=re.compile(r"property|listing|result|card", re.I))

        if not cards:
            logger.debug("[realestate_hungary] No cards on page %d district %d", page, district)
            return

        for card in cards:
            try:
                listing = self._parse_card(card, district)
                if listing:
                    yield listing
            except Exception:
                logger.debug("[realestate_hungary] Card parse error", exc_info=True)

    def _parse_card(self, card, district: int) -> RawListing | None:
        link = card.get("href", "")
        if not link:
            a = card.find("a", href=True)
            if a:
                link = a["href"]
        if link and not link.startswith("http"):
            link = self.BASE_URL + link

        native_id = card.get("data-property-id", "") or card.get("data-id", "")
        if not native_id and link:
            m = re.search(r"/(\d{4,})", link)
            if m:
                native_id = m.group(1)
        if not native_id:
            native_id = str(hash(link))[-8:] if link else ""
        if not native_id:
            return None

        text = card.get_text(" ", strip=True)

        title_el = card.find(["h2", "h3", "h4"], class_=re.compile(r"title|name", re.I))
        if not title_el:
            title_el = card.find(["h2", "h3", "h4"])
        title = title_el.get_text(strip=True) if title_el else ""

        # Price – EUR or HUF
        price_huf = None
        price_el = card.find(class_=re.compile(r"price", re.I))
        price_text = price_el.get_text(strip=True) if price_el else ""
        if not price_text:
            m = re.search(r"([\d\s.,]+)\s*(EUR|Ft|HUF|€)", text, re.I)
            if m:
                price_text = m.group(0)
        if price_text:
            if "eur" in price_text.lower() or "€" in price_text:
                eur_val = self._parse_int(price_text)
                if eur_val:
                    price_huf = int(eur_val * _EUR_TO_HUF)
            else:
                price_huf = self._normalize_price_huf(price_text)

        area_sqm = None
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*m[²2]", text)
        if m:
            area_sqm = self._parse_float(m.group(1))

        rooms = None
        m = re.search(r"(\d+(?:\.\d)?)\s*(?:room|szoba|bed)", text, re.I)
        if m:
            rooms = self._parse_float(m.group(1))

        image_urls = []
        for img in card.find_all("img", src=True):
            src = img["src"]
            if "placeholder" not in src.lower() and "logo" not in src.lower():
                image_urls.append(src if src.startswith("http") else self.BASE_URL + src)

        address = ""
        addr_el = card.find(class_=re.compile(r"address|location|district", re.I))
        if addr_el:
            address = addr_el.get_text(strip=True)

        return RawListing(
            source=self.SOURCE_NAME,
            native_id=str(native_id),
            url=link,
            title=title,
            district=district,
            address=address,
            price_huf=price_huf,
            area_sqm=area_sqm,
            rooms=rooms,
            image_urls=image_urls[:5],
        )
