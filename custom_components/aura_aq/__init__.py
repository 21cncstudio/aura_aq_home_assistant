"""Own the native MQTT bridge for each paired Hub entry."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .frontend import async_register_frontend

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Register the card command and the map once, including for unpaired entries."""
    from homeassistant.components import websocket_api

    from .cards import async_subscribe
    from .map_layers import MapView

    websocket_api.async_register_command(hass, async_subscribe)
    hass.http.register_view(MapView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep unpaired entries available for reconfigure and start paired ones."""
    from homeassistant.const import CONF_HOST
    from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError

    from .bridge import Bridge, take_verified_bridge
    from .cards import Cards
    from .const import HUB_ID
    from .pairing import Pair, PairingError

    await async_register_frontend(hass)
    entry.runtime_data = None
    if pair := Pair.from_entry(entry.data):
        bridge = take_verified_bridge(hass, pair)
        if bridge is None:
            bridge = Bridge(hass, pair, entry.data[CONF_HOST], entry.data[HUB_ID], entry.entry_id)
            try:
                await bridge.start()
            except (PairingError, HomeAssistantError):
                await bridge.close()
                raise ConfigEntryNotReady("Aura AQ MQTT is unavailable") from None
        bridge.attach(entry)
        bridge.cards = Cards(bridge)
        try:
            await bridge.cards.start()
        except HomeAssistantError:
            await bridge.close()
            raise ConfigEntryNotReady("Aura AQ card subscriptions are unavailable") from None
        if bridge.revoked:
            bridge.close_cards()
        if bridge.verified.is_set():
            bridge._clear_issue()
        entry.runtime_data = bridge
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop the bridge and release its subscriptions."""
    if bridge := entry.runtime_data:
        await bridge.close()
    entry.runtime_data = None
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clear the retained cache for this exact pair on explicit removal."""
    from homeassistant.components import mqtt
    from homeassistant.const import CONF_HOST
    from homeassistant.helpers import issue_registry as ir

    from .bridge import Bridge
    from .const import DOMAIN, HUB_ID
    from .pairing import Pair

    if pair := Pair.from_entry(entry.data):
        bridge = Bridge(hass, pair, entry.data[CONF_HOST], entry.data[HUB_ID], entry.entry_id)
        bridge.attach(entry)
        bridge.connected = mqtt.is_connected(hass)
        await bridge.close()
    ir.async_delete_issue(hass, DOMAIN, f"pairing_{entry.entry_id}")
