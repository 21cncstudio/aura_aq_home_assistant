"""Project the selected HA registry entries onto the bounded bridge catalog."""

import json
import math
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from homeassistant.components.light import ColorMode, brightness_supported
from homeassistant.helpers import area_registry as ar, device_registry as dr

from .const import ALLOW_CONTROL, MAX_IMPORTS
from .inventory import controllable, inventory
from .protocol import BINARY_CLASSES, CONTACT_CLASSES, HEX, MAX_INTEGER, SENSOR_UNITS


def bounded_text(value, size=48):
    clean = "".join(ch for ch in value if ord(ch) >= 32 and not (
        127 <= ord(ch) <= 159 or 0xD800 <= ord(ch) <= 0xDFFF
    ))
    return clean.encode("utf-8")[:size].decode("utf-8", "ignore")


def wire_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


@dataclass(frozen=True)
class Source:
    entity_id: str
    record: dict
    device_id: str | None
    area_id: str | None
    unsupported: bool = False

    @property
    def contact(self):
        return self.record.get("d") in CONTACT_CLASSES

    def value(self, state):
        if not state or state.state in {"unknown", "unavailable"} or self.unsupported:
            return {"a": False}
        kind = self.record["k"]
        if kind == "sensor":
            if "u" not in self.record:
                return {"a": True, "x": bounded_text(state.state)}
            try:
                reading = Decimal(state.state)
                value = float(reading)
            except (ValueError, OverflowError, InvalidOperation):
                return {"a": False}
            if math.isfinite(value) and abs(value) <= MAX_INTEGER and (value or reading.is_zero()):
                return {"a": True, "x": value}
            return {"a": False}
        if state.state not in {"on", "off"}:
            return {"a": False}
        value = {"a": True, "x": state.state == "on"}
        brightness = state.attributes.get("brightness")
        if value["x"] and self.record["c"] & 2 and type(brightness) is int and 0 <= brightness <= 255:
            value["b"] = brightness
        return value


def project(hass, hub_id, imports):
    """Return projectable sources and count failures without recording names."""
    if not imports:
        return {}, Counter()
    eligible = inventory(hass, hub_id)
    registry = {entity.id: entity for entity in eligible.values()}
    areas = ar.async_get(hass)
    devices = dr.async_get(hass)
    sources, reasons = {}, Counter()
    for registry_id, option in list(imports.items())[:MAX_IMPORTS]:
        entity = registry.get(registry_id)
        if entity is None:
            reasons["missing_or_excluded"] += 1
            continue
        identifier = option.get("bridge_id") if isinstance(option, dict) else None
        if (not isinstance(identifier, str) or len(identifier) != 32
                or any(ch not in HEX for ch in identifier) or identifier in sources):
            reasons["invalid_bridge_id"] += 1
            continue
        kind = entity.domain
        safe_control = controllable(hass, entity)
        if kind in {"light", "switch"} and not safe_control:
            reasons["excluded_equipment"] += 1
            continue
        state = hass.states.get(entity.entity_id)
        attrs = state.attributes if state else {}
        device = devices.async_get(entity.device_id) if entity.device_id else None
        area_id = entity.area_id or (device.area_id if device else None)
        area = areas.async_get_area(area_id) if area_id else None
        name = bounded_text(entity.name or attrs.get("friendly_name") or entity.original_name or entity.entity_id)
        record = {"id": identifier, "k": kind, "n": name or kind, "c": 0}
        if safe_control and option.get(ALLOW_CONTROL) is True:
            record["c"] = 1
        if kind == "light":
            modes = attrs.get("supported_color_modes", (entity.capabilities or {}).get("supported_color_modes", ()))
            try:
                if brightness_supported({ColorMode(mode) for mode in modes}):
                    record["c"] |= 2
            except (TypeError, ValueError):
                pass
        device_class = entity.device_class or attrs.get("device_class") or entity.original_device_class
        unit = attrs.get("unit_of_measurement") or entity.unit_of_measurement
        unsupported = False
        if kind == "binary_sensor" and device_class in BINARY_CLASSES:
            record["d"] = device_class
        if kind == "sensor" and (device_class or unit):
            if isinstance(device_class, str) and unit in SENSOR_UNITS.get(device_class, ()):
                record.update(d=device_class, u=unit)
            else:
                unsupported = True
                reasons["unsupported_sensor"] += 1
        if area and (zone := bounded_text(area.name)):
            record["z"] = zone
        if wire_size(record) > 192:
            record.pop("z", None)
        while wire_size(record) > 192:
            record["n"] = record["n"][:-1]
        sources[identifier] = Source(entity.entity_id, record, entity.device_id, area_id, unsupported)
    return sources, reasons
