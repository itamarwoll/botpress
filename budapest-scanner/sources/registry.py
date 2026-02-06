"""
Source registry – discovers and instantiates all available portal scrapers.
"""

from __future__ import annotations

import logging
from typing import Iterator

from sources.base import BaseSource
from sources.ingatlan import IngatlanSource
from sources.realestate_hungary import RealEstateHungarySource
from sources.otthonterkep import OtthonterkepSource
from sources.ingatlanbazar import IngatlanbazarSource

logger = logging.getLogger(__name__)

# All known sources.  Add new source classes here.
_ALL_SOURCES: list[type[BaseSource]] = [
    IngatlanSource,
    RealEstateHungarySource,
    OtthonterkepSource,
    IngatlanbazarSource,
]


def get_enabled_sources(enabled_names: list[str] | None = None) -> Iterator[BaseSource]:
    """
    Yield instantiated source objects.

    If *enabled_names* is provided only sources whose SOURCE_NAME is in the
    list are returned.  Otherwise all sources are returned.
    """
    for cls in _ALL_SOURCES:
        if enabled_names and cls.SOURCE_NAME not in enabled_names:
            continue
        try:
            yield cls()
            logger.info("Loaded source: %s", cls.SOURCE_NAME)
        except Exception:
            logger.exception("Failed to instantiate source %s", cls.SOURCE_NAME)


def list_source_names() -> list[str]:
    return [cls.SOURCE_NAME for cls in _ALL_SOURCES]
