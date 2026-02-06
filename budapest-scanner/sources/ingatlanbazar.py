"""
Scraper for ingatlanbazar.hu – Hungarian real estate classifieds portal.

NOTE: ingatlanbazar.hu is a client-side rendered SPA (Angular).  The HTML
returned by a simple HTTP GET contains only a shell with no listing data.
A headless browser (Playwright, Selenium) would be needed to render the
JavaScript and extract listing data.

In this environment headless browsers cannot reach external hosts through
the network proxy, so this scraper detects the SPA shell and degrades
gracefully, logging a clear explanation.

When deployed on a workstation with headless browser access, the
_fetch_page method can be extended to use Playwright.

Search URL pattern:
  https://www.ingatlanbazar.hu/elado-lakas/budapest/{district}-kerulet

Pagination via ?oldal=2 etc.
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


class IngatlanbazarSource(BaseSource):
    SOURCE_NAME = "ingatlanbazar"
    BASE_URL = "https://www.ingatlanbazar.hu"

    def _search_url(self, district: int, page: int) -> str:
        slug = _DISTRICT_SLUGS[district]
        base = f"{self.BASE_URL}/elado-lakas/budapest/{slug}-kerulet"
        if page > 1:
            return f"{base}?oldal={page}"
        return base

    def _is_spa_shell(self, html: str) -> bool:
        """Detect if the response is just a SPA shell without listing data."""
        # ingatlanbazar returns ~16KB of shell HTML with <rea-app-root> custom element
        if "<rea-app-root>" in html or "<rea-root>" in html:
            return True
        # Also check if the body is essentially empty
        soup = BeautifulSoup(html, "lxml")
        body = soup.find("body")
        if body:
            text = body.get_text(strip=True)
            if len(text) < 200:  # Shell pages have almost no visible text
                return True
        return False

    def fetch_listings(self) -> Iterator[RawListing]:
        """Override to detect SPA before spending time on pagination."""
        try:
            url = self._search_url(5, 1)
            resp = self._get(url)
            if self._is_spa_shell(resp.text):
                logger.warning(
                    "[ingatlanbazar] Site is a client-side SPA – listing data "
                    "is not available in the HTML response.  A headless browser "
                    "(Playwright/Selenium) is needed to scrape this source.  "
                    "Skipping."
                )
                return
        except Exception as exc:
            logger.warning("[ingatlanbazar] Probe failed: %s. Skipping.", exc)
            return

        # If we get here, the site returned real HTML (maybe the site changed)
        yield from super().fetch_listings()

    def _fetch_page(self, district: int, page: int) -> Iterator[RawListing]:
        url = self._search_url(district, page)
        logger.debug("[ingatlanbazar] Fetching %s", url)
        resp = self._get(url)

        if self._is_spa_shell(resp.text):
            return

        soup = BeautifulSoup(resp.text, "lxml")

        cards = soup.select(
            ".listing, .ad-card, .property-card, .result-item, "
            ".classified, article, [data-ad-id]"
        )
        if not cards:
            cards = soup.find_all(
                "div", class_=re.compile(r"listing|card|property|classified|result|hirdetes", re.I)
            )

        if not cards:
            logger.debug("[ingatlanbazar] No cards on page %d district %d", page, district)
            return

        seen_ids: set[str] = set()
        for card in cards:
            try:
                listing = self._parse_card(card, district)
                if listing and listing.native_id not in seen_ids:
                    seen_ids.add(listing.native_id)
                    yield listing
            except Exception:
                logger.debug("[ingatlanbazar] Card parse error", exc_info=True)

    def _parse_card(self, card, district: int) -> RawListing | None:
        link = card.get("href", "")
        if not link:
            a = card.find("a", href=True)
            if a:
                link = a["href"]
        if link and not link.startswith("http"):
            link = self.BASE_URL + link

        native_id = card.get("data-ad-id", "") or card.get("data-id", "")
        if not native_id and link:
            m = re.search(r"/(\d{4,})", link)
            if m:
                native_id = m.group(1)
        if not native_id:
            return None

        text = card.get_text(" ", strip=True)

        title_el = card.find(["h2", "h3", "h4", "span"], class_=re.compile(r"title|cim|name", re.I))
        if not title_el:
            title_el = card.find(["h2", "h3", "h4"])
        title = title_el.get_text(strip=True) if title_el else ""

        price_huf = None
        price_el = card.find(class_=re.compile(r"price|ar|osszeg", re.I))
        if price_el:
            price_huf = self._normalize_price_huf(price_el.get_text())
        if not price_huf:
            m = re.search(r"([\d\s.,]+)\s*(?:M\s*)?Ft", text, re.I)
            if m:
                price_huf = self._normalize_price_huf(m.group(0))

        area_sqm = None
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*m[²2]", text)
        if m:
            area_sqm = self._parse_float(m.group(1))

        rooms = None
        m = re.search(r"(\d+(?:[.,]\d)?)\s*(?:szoba|félszoba|room)", text, re.I)
        if m:
            rooms = self._parse_float(m.group(1))
        if not rooms:
            m = re.search(r"(\d+)\+(\d+)", text)
            if m:
                rooms = float(m.group(1)) + float(m.group(2)) * 0.5

        building_type = ""
        for keyword in ["tégla", "panel", "csúszó", "könnyűszerkezetes", "brick", "block"]:
            if keyword.lower() in text.lower():
                building_type = keyword
                break

        condition_text = ""
        for cond in [
            "felújított", "felújítandó", "jó állapotú", "újszerű",
            "közepes", "új építésű", "befejezetlen",
        ]:
            if cond.lower() in text.lower():
                condition_text = cond
                break

        image_urls = []
        for img in card.find_all("img", src=True):
            src = img["src"]
            if "placeholder" not in src.lower() and "logo" not in src.lower():
                image_urls.append(src if src.startswith("http") else self.BASE_URL + src)

        address = ""
        addr_el = card.find(class_=re.compile(r"address|location|cim|hely", re.I))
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
            building_type=building_type,
            condition_text=condition_text,
            image_urls=image_urls[:5],
        )
