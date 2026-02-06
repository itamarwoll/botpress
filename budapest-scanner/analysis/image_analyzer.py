"""
Image-based condition estimation using Pillow heuristics.

Classifies apartment photos into rough condition classes without deep
learning.  Uses colour statistics, brightness, contrast and edge density
as proxies for renovation quality.

Condition classes
-----------------
  poor    – needs full gut renovation (dark, low contrast, messy)
  basic   – liveable but dated (neutral, moderate)
  mid     – decent mid-level finish (bright, moderate contrast)
  high    – high quality / luxury finish (very bright, sharp, uniform)

The classifier is deliberately conservative: it is better to say "unknown"
than to confidently misclassify.
"""

from __future__ import annotations

import io
import logging
import re
from typing import Optional

import requests
from PIL import Image, ImageFilter, ImageStat

import config

logger = logging.getLogger(__name__)

# -- condition classes -------------------------------------------------------
CONDITION_POOR = "poor"
CONDITION_BASIC = "basic"
CONDITION_MID = "mid"
CONDITION_HIGH = "high"
CONDITION_UNKNOWN = "unknown"

ALL_CONDITIONS = [CONDITION_POOR, CONDITION_BASIC, CONDITION_MID, CONDITION_HIGH]

# Map condition text from Hungarian portals to our classes
_CONDITION_TEXT_MAP: dict[str, str] = {
    "felújítandó": CONDITION_POOR,
    "befejezetlen": CONDITION_POOR,
    "felújított": CONDITION_MID,
    "jó állapotú": CONDITION_BASIC,
    "közepes": CONDITION_BASIC,
    "újszerű": CONDITION_HIGH,
    "új építésű": CONDITION_HIGH,
    "renovated": CONDITION_MID,
    "good condition": CONDITION_BASIC,
    "to be renovated": CONDITION_POOR,
    "new": CONDITION_HIGH,
    "excellent": CONDITION_HIGH,
}


def classify_from_text(condition_text: str, description: str = "") -> tuple[str, float]:
    """
    Try to classify condition from the portal's textual condition field
    and/or the free-text description.

    Returns (condition_class, confidence).
    """
    text = (condition_text + " " + description).lower().strip()
    if not text:
        return CONDITION_UNKNOWN, 0.0

    for pattern, cls in _CONDITION_TEXT_MAP.items():
        if pattern in text:
            return cls, 0.7

    # Hungarian keyword heuristics in description
    poor_kw = ["felújítandó", "rossz állapot", "bontandó", "romos", "leromlott"]
    basic_kw = ["lakható", "közepes", "régi", "használt"]
    mid_kw = ["felújított", "rendezett", "karbantartott"]
    high_kw = ["luxus", "prémium", "exkluzív", "csúcsminőség", "luxury", "premium"]

    for kw in high_kw:
        if kw in text:
            return CONDITION_HIGH, 0.6
    for kw in poor_kw:
        if kw in text:
            return CONDITION_POOR, 0.6
    for kw in mid_kw:
        if kw in text:
            return CONDITION_MID, 0.5
    for kw in basic_kw:
        if kw in text:
            return CONDITION_BASIC, 0.5

    return CONDITION_UNKNOWN, 0.0


def _download_image(url: str) -> Optional[Image.Image]:
    """Download and open a single image, returning None on failure."""
    try:
        resp = requests.get(
            url,
            timeout=config.REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": config.USER_AGENT},
        )
        resp.raise_for_status()
        img = Image.open(io.BytesIO(resp.content))
        return img.convert("RGB")
    except Exception:
        logger.debug("Failed to download image: %s", url)
        return None


def _analyze_single_image(img: Image.Image) -> dict:
    """Compute heuristic features from a single image."""
    # Resize for speed
    img = img.resize((256, 256))
    stat = ImageStat.Stat(img)

    # Mean brightness (average of R, G, B means)
    brightness = sum(stat.mean) / 3.0

    # Standard deviation (proxy for contrast / richness)
    contrast = sum(stat.stddev) / 3.0

    # Colour saturation heuristic (using RMS spread across channels)
    channel_spread = max(stat.mean) - min(stat.mean)

    # Edge density (Laplacian-like filter)
    grey = img.convert("L")
    edges = grey.filter(ImageFilter.FIND_EDGES)
    edge_stat = ImageStat.Stat(edges)
    edge_density = edge_stat.mean[0]

    # Uniformity (low stddev in greyscale = more uniform surfaces)
    grey_stat = ImageStat.Stat(grey)
    uniformity = 1.0 / (1.0 + grey_stat.stddev[0])

    return {
        "brightness": brightness,
        "contrast": contrast,
        "channel_spread": channel_spread,
        "edge_density": edge_density,
        "uniformity": uniformity,
    }


def _classify_from_features(features: dict) -> tuple[str, float]:
    """
    Rule-based classifier from image features.

    These thresholds are approximate and tuned for typical Hungarian
    apartment listing photos.
    """
    b = features["brightness"]
    c = features["contrast"]
    e = features["edge_density"]
    u = features["uniformity"]

    score = 0.0

    # Brightness scoring (luxury tends to be bright, well-lit)
    if b > 160:
        score += 3
    elif b > 130:
        score += 2
    elif b > 100:
        score += 1
    elif b < 70:
        score -= 2

    # Contrast scoring
    if c > 65:
        score += 1
    elif c < 35:
        score -= 1

    # Edge density (renovated spaces have cleaner lines)
    if e > 50:
        score -= 1  # Very busy / cluttered
    elif e < 20:
        score += 1  # Clean, modern surfaces

    # Uniformity (higher = more uniform wall/surface colours)
    if u > 0.025:
        score += 1

    # Map score to class
    if score >= 4:
        return CONDITION_HIGH, 0.5
    elif score >= 2:
        return CONDITION_MID, 0.45
    elif score >= 0:
        return CONDITION_BASIC, 0.4
    else:
        return CONDITION_POOR, 0.4


def classify_condition(
    image_urls: list[str],
    condition_text: str = "",
    description: str = "",
) -> tuple[str, float]:
    """
    Classify the condition of a property using all available signals.

    Priority:
      1. Explicit condition text from portal (highest confidence)
      2. Image analysis (moderate confidence)
      3. Description text keywords (lower confidence)
      4. Unknown fallback

    Returns (condition_class, confidence) where confidence is 0.0-1.0.
    """
    # Try text first
    text_cls, text_conf = classify_from_text(condition_text, description)

    if not image_urls:
        # No images – return text result or unknown
        if text_cls != CONDITION_UNKNOWN:
            return text_cls, text_conf
        return CONDITION_UNKNOWN, 0.0

    # Analyse images
    all_features = []
    for url in image_urls[: config.MAX_IMAGES_PER_LISTING]:
        img = _download_image(url)
        if img:
            feat = _analyze_single_image(img)
            all_features.append(feat)

    if not all_features:
        # Images couldn't be downloaded
        if text_cls != CONDITION_UNKNOWN:
            return text_cls, text_conf
        return CONDITION_UNKNOWN, 0.0

    # Average features across images
    avg_features = {}
    for key in all_features[0]:
        avg_features[key] = sum(f[key] for f in all_features) / len(all_features)

    img_cls, img_conf = _classify_from_features(avg_features)

    # Combine text and image signals
    if text_cls != CONDITION_UNKNOWN:
        # Text and image agree
        if text_cls == img_cls:
            return text_cls, min(1.0, text_conf + img_conf * 0.5)
        # Disagree – trust text slightly more
        return text_cls, text_conf * 0.7
    else:
        return img_cls, img_conf
