"""Select registry-backed entities and prevent import loops."""

from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN
from .protocol import CONTROL_DOMAINS, DOMAINS

AURA_PLATFORMS = {DOMAIN, "aura"}
AURA_MODELS = {"aura aq hub", "aura aq", "aura satellite"}


def _aura_device(device):
    model = (device.model or "").casefold()
    return any(domain in AURA_PLATFORMS for domain, _ in device.identifiers) or (
        model in AURA_MODELS and any(domain == "mqtt" for domain, _ in device.identifiers)
    )


def _descendants(devices, roots):
    scope = set(roots)
    while True:
        children = {
            device.id for device in devices
            if device.via_device_id in scope or getattr(device, "parent_device_id", None) in scope
        }
        if children <= scope:
            return scope
        scope.update(children)


def hub_devices(devices, hub_id):
    """Return the IDs of the Hub and of everything connected to it."""
    return _descendants(devices, {d.id for d in devices if ("mqtt", hub_id) in d.identifiers})


def inventory(hass, hub_id):
    """Return eligible imports keyed by entity ID."""
    devices = list(dr.async_get(hass).devices)
    owned = _descendants(devices, hub_devices(devices, hub_id) | {d.id for d in devices if _aura_device(d)})
    mqtt_source_ids = {
        identifier for device in devices if device.id in owned
        for domain, identifier in device.identifiers if domain == "mqtt"
    }
    # Current Hub descendants include via_device; older MQTT mirrors can also
    # carry the original source ID as a prefix in an independent device record.
    mirrors = {
        device.id for device in devices
        if any(
            domain == "mqtt" and any(identifier.startswith(source + "_") for source in mqtt_source_ids)
            for domain, identifier in device.identifiers
        )
    }
    excluded = _descendants(devices, owned | mirrors)
    entities = er.async_get(hass).entities.values()
    return {
        entity.entity_id: entity for entity in entities
        if entity.domain in DOMAINS and not entity.disabled_by
        and entity.platform not in AURA_PLATFORMS and entity.device_id not in excluded
        and not (
            entity.platform == "mqtt"
            and any(entity.unique_id.startswith(source + "_") for source in mqtt_source_ids)
        )
    }


def controllable(hass, entity):
    """Limit control to explicit light/switch selection and reject known hazards."""
    if entity.domain not in CONTROL_DOMAINS:
        return False
    state = hass.states.get(entity.entity_id)
    device = dr.async_get(hass).async_get(entity.device_id) if entity.device_id else None
    descriptors = (
        entity.original_device_class, entity.device_class, entity.original_name, entity.name,
        state.attributes.get("device_class") if state else None,
        device.model if device else None,
        device.name_by_user if device else None,
    )
    hazards = ("boiler", "thermostat", "heater", "hvac", "climate", "alarm", "lock")
    return not any(
        hazard in descriptor.casefold()
        for descriptor in descriptors if isinstance(descriptor, str)
        for hazard in hazards
    )
