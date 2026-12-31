"""Serve the Aura dashboard cards from the integration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


STATIC_PATH = "/aura_aq_cards"
ASSETS = Path(__file__).with_name("frontend")
# Bump this when any of the shipped card assets change.
MODULE_URL = f"{STATIC_PATH}/aura-cards.js?v=11"
_REGISTRATION = "aura_aq_cards_frontend"


async def _async_register_frontend(hass: HomeAssistant, _domain: str) -> None:
    """Add the route before announcing the module to HA browsers."""
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_PATH, str(ASSETS), False)]
        )
    except Exception:
        hass.data.pop(_REGISTRATION, None)
        raise
    add_extra_js_url(hass, MODULE_URL)


async def async_register_frontend(hass: HomeAssistant) -> None:
    """Schedule one static route even when entries load concurrently."""
    from homeassistant.setup import async_when_setup

    if _REGISTRATION in hass.data:
        return
    hass.data[_REGISTRATION] = True
    if "frontend" in hass.config.components:
        await _async_register_frontend(hass, "frontend")
    else:
        async_when_setup(hass, "frontend", _async_register_frontend)
