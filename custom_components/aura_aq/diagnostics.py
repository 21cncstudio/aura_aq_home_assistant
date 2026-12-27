"""Allowlisted connection and option diagnostics."""

from .const import IMPORTS


async def async_get_config_entry_diagnostics(hass, entry):
    """Return bridge readiness and option counts without connection data."""
    imports = entry.options.get(IMPORTS, {})
    bridge = getattr(entry, "runtime_data", None)
    return {
        **({"projection_rejections": bridge.projection_reasons} if bridge else {}),
        **({"cards_rejections": dict(bridge.cards.rejections)} if bridge and bridge.cards else {}),
        "paired": "pair" in entry.data and "pair_key" in entry.data,
        "bridge_enabled": bool(bridge and bridge.verified.is_set()),
        "selected_entity_count": len(imports),
        "control_allowed_count": sum(item["allow_control"] for item in imports.values()),
    }
