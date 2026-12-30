"""Serve the MedTrack dashboard cards and load them in the frontend.

The cards (MedTrack Today and MedTrack History) ship inside the integration,
so one HACS install gives everything. Each is one JS file, served from this
package and added to every frontend page with
`add_extra_js_url` (no entry under Dashboards → Resources is needed, and it
works with YAML dashboards too).

Each URL carries `?v=<version>-<file hash>`: browsers and the Companion App
may cache the file for a long time, and any change to the file (an update,
or a test copy with the same version number) gives it a new URL.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_FILES = tuple(
    Path(__file__).parent / "frontend" / name
    for name in ("medtrack-today-card.js", "medtrack-history-card.js")
)


def card_url(path: Path) -> str:
    """Where a card file is served."""
    return f"/{DOMAIN}/{path.name}"


def _file_hashes() -> list[str]:
    return [hashlib.sha256(p.read_bytes()).hexdigest()[:8] for p in CARD_FILES]


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card files and have the frontend load them (once per start)."""
    if hass.http is None or "frontend" not in hass.config.components:
        return  # no web interface (e.g. some test setups): nothing to load into
    integration = await async_get_integration(hass, DOMAIN)
    digests = await hass.async_add_executor_job(_file_hashes)
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(card_url(path), str(path), cache_headers=True)
            for path in CARD_FILES
        ]
    )
    for path, digest in zip(CARD_FILES, digests, strict=True):
        url = f"{card_url(path)}?v={integration.version}-{digest}"
        add_extra_js_url(hass, url)
        _LOGGER.debug("Dashboard card loaded: %s", url)
