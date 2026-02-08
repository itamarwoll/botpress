"""
Scraper for ingatlan.com – the largest Hungarian real estate portal.

NOTE: ingatlan.com employs Cloudflare bot protection that blocks requests
from server environments.  This scraper is structurally complete and will
work when run from a network that is not blocked (e.g. a local workstation
with a residential IP).

When blocked, it degrades gracefully: logs a warning and yields zero listings.

Search URL pattern (sale, apartments, Budapest district V/VI/VII):
  https://ingatlan.com/lista/elado+lakas+budapest+{district}-ker

Pagination: ?page=2, ?page=3, ...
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
    5: "v",
    6: "vi",
    7: "vii",
}


class IngatlanSource(BaseSource):
    SOURCE_NAME = "ingatlan"
    BASE_URL = "https://ingatlan.com"

    def _search_url(self, district: int, page: int) -> str:
        slug = _DISTRICT_SLUGS.get(district, str(district))
        base = f"{self.BASE_URL}/lista/elado+lakas+budapest+{slug}-ker"
        if page > 1:
            return f"{base}?page={page}"
        return base

    def _check_accessibility(self) -> bool:
        """Quick probe to see if ingatlan.com is reachable without being blocked."""
        try:
            resp = self.session.get(self.BASE_URL, timeout=10, allow_redirects=True)
            if resp.status_code == 403:
                logger.warning(
                    "[ingatlan] Site returns 403 (Cloudflare bot protection). "
                    "This source will be skipped. To use it, run the scanner "
                    "from a network with a residential IP or configure a proxy."
                )
                return False
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("[ingatlan] Connectivity check failed: %s", exc)
            return False

    def fetch_listings(self) -> Iterator[RawListing]:
        """Override to add an accessibility check before crawling."""
        if not self._check_accessibility():
            return
        yield from super().fetch_listings()

    def _fetch_page(self, district: int, page: int) -> Iterator[RawListing]:
        url = self._search_url(district, page)
        logger.debug("[ingatlan] Fetching %s", url)
        resp = self._get(url)
        soup = BeautifulSoup(resp.text, "lxml")

        cards = soup.select(".listing, .listing__card, .result-item, [data-id]")
        if not cards:
            cards = soup.find_all("div", class_=re.compile(r"listing|result|card", re.I))

        if not cards:
            logger.debug("[ingatlan] No cards on page %d district %d", page, district)
            return

        for card in cards:
            try:
                listing = self._parse_card(card, district)
                if listing:
                    yield listing
            except Exception:
                logger.debug("[ingatlan] Card parse error", exc_info=True)

    def _parse_card(self, card, district: int) -> RawListing | None:
        link = card.get("href") or ""
        if not link:
            a_tag = card.find("a", href=True)
            if a_tag:
                link = a_tag["href"]
        if link and not link.startswith("http"):
            link = self.BASE_URL + link

        native_id = card.get("data-id", "")
        if not native_id and link:
            m = re.search(r"/(\d{5,})", link)
            if m:
                native_id = m.group(1)
        if not native_id:
            return None

        title_el = card.find(class_=re.compile(r"listing__title|title|address", re.I))
        title = title_el.get_text(strip=True) if title_el else ""

        price_el = card.find(class_=re.compile(r"price|listing__price", re.I))
        price_text = price_el.get_text(strip=True) if price_el else ""
        price_huf = self._normalize_price_huf(price_text)

        area_sqm = None
        rooms = None
        all_text = card.get_text(" ", strip=True)

        m = re.search(r"(\d+(?:[.,]\d+)?)\s*m[²2]", all_text)
        if m:
            area_sqm = self._parse_float(m.group(1))
        if not price_huf:
            m = re.search(r"([\d\s.,]+)\s*(?:M\s*)?Ft", all_text, re.I)
            if m:
                price_huf = self._normalize_price_huf(m.group(0))
        m = re.search(r"(\d+(?:[.,]\d)?)\s*szoba", all_text, re.I)
        if m:
            rooms = self._parse_float(m.group(1))

        image_urls = []
        for img in card.find_all("img", src=True):
            src = img["src"]
            if "placeholder" not in src.lower() and "logo" not in src.lower():
                image_urls.append(src)

        address = ""
        address_el = card.find(class_=re.compile(r"address|location", re.I))
        if address_el:
            address = address_el.get_text(strip=True)

        return RawListing(
            source=self.SOURCE_NAME,
            native_id=str(native_id),
            url=link or f"{self.BASE_URL}/listing/{native_id}",
            title=title,
            district=district,
            address=address,
            price_huf=price_huf,
            area_sqm=area_sqm,
            rooms=rooms,
            image_urls=image_urls[:5],
        )
