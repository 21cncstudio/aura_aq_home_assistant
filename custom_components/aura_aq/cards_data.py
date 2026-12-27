"""Decode the bounded v1 MQTT documents and map discovery suffixes."""

import json
import math

MAX_PAYLOAD = 8192
LEVELS = (None, "good", "caution", "watch", "alert")
METRICS = {
    "temperature": "temperature_c",
    "humidity": "humidity_percent",
    "dew_point": "dew_point_c",
    "absolute_humidity": "absolute_humidity_gm3",
    "mold_risk": "mold_risk",
    "pressure_absolute": "pressure_hpa",
    "pm05": "pm05_count_cm3",
    "pm1": "pm1_ugm3",
    "pm25": "pm25_ugm3",
    "pm4": "pm4_ugm3",
    "pm10": "pm10_ugm3",
    "co2": "co2_ppm",
    "voc_index": "voc_index",
    "nox_index": "nox_index",
    "hcho": "hcho_ppb",
    "co": "co_ppm",
    "aqi": "aqi",
    "optional_gas": "optional_gas_ppm",
    "o2": "o2_percent",
    "rssi_dbm": "rssi_dbm",
}


def discovery_ids(aura):
    """Yield the metric key and exact discovery unique ID."""
    prefix = aura.get("mqtt_prefix")
    for metric, legacy in METRICS.items():
        yield metric, f"{prefix}_{legacy}" if prefix is not None else f"{aura['id']}_{metric}"


class InvalidDocument(ValueError):
    """Carry a fixed diagnostic reason without exposing payload text."""


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("nonfinite number")
    return value


def _integer(text):
    value = int(text)
    if not -(2**53 - 1) <= value <= 2**53 - 1:
        raise ValueError("integer outside exact JSON range")
    return value


def _text(value):
    return isinstance(value, str) and all(not 0xD800 <= ord(c) <= 0xDFFF for c in value)


def _number(value):
    return value is None or type(value) in (int, float)


def _nullable_text(value):
    return value is None or _text(value)


def _boolean(value):
    return type(value) is bool


def _level(value):
    return value in LEVELS


def _fields(obj, **fields):
    return isinstance(obj, dict) and all(k in obj and check(obj[k]) for k, check in fields.items())


def _rows(value, limit, check):
    return isinstance(value, list) and len(value) <= limit and all(map(check, value))


def _line(value):
    return _fields(value, text=_text, level=_level)


def _zone(value):
    return _fields(
        value, id=_text, name=_text, icon=_text, level=_level,
        offline=_boolean, no_data=_boolean, device_warning=_boolean,
        alarms=lambda n: type(n) is int and n >= 0,
        aura_ids=lambda ids: _rows(ids, 10, _text),
        line=lambda line: line is None or _line(line),
    )


def _aura(value):
    return _fields(value, id=_text, name=_text, zone=_nullable_text, model=_nullable_text,
                   online=_boolean) and ("mqtt_prefix" not in value or _text(value["mqtt_prefix"]))


def _home(value):
    return _fields(
        value, zones=lambda zones: _rows(zones, 8, _zone),
        outdoor_level=_level, auras=lambda auras: _rows(auras, 10, _aura),
        current=lambda cur: _fields(
            cur, zone=_nullable_text, icon=_nullable_text, level=_level,
            badge=_text, room=_text, headline=_text, action=_text,
            rest=lambda rest: _rows(rest, 3, _line),
        ),
    )


def _column(value, checks):
    return value is None or (isinstance(value, list) and len(value) == len(checks)
                             and all(check(item) for check, item in zip(checks, value)))


def _slots(value, count, checks):
    return isinstance(value, list) and len(value) == count and all(_column(row, checks) for row in value)


def _reading(value):
    return _fields(value, value=_number, level=_level)


def _outdoor(value):
    return _fields(
        value, location=_nullable_text, stale=_boolean,
        units=lambda units: _fields(units, **dict.fromkeys(
            ("temperature", "pressure", "wind", "precipitation", "humidity", "pollutants", "pollen"), _text
        )),
        weather=lambda weather: _fields(
            weather, stale=_boolean, condition=_nullable_text,
            is_day=lambda v: v is None or _boolean(v),
            **dict.fromkeys(("code", "temperature", "feels_like", "min", "max", "humidity",
                             "dew_point", "pressure", "pressure_change_3h", "wind_speed",
                             "wind_direction", "wind_gusts", "rain"), _number),
        ),
        air=lambda air: _fields(
            air, stale=_boolean,
            aqi=lambda aqi: _fields(aqi, value=_number, label=_nullable_text, level=_level),
            **dict.fromkeys(("pm25", "pm10", "o3", "no2", "so2", "pollen", "dust", "co"), _reading),
        ),
        airing=lambda airing: _fields(
            airing, state=lambda state: state in ("info", "check", "open", "closed"),
            level=_level, title=_text, text=_text,
        ),
        forecast=lambda forecast: _fields(
            forecast, stale=_boolean,
            hours=lambda rows: _slots(rows, 12, (_text, _number, lambda v: v is None or _boolean(v),
                                                 _number, _number, _level, _boolean)),
            days=lambda rows: _slots(rows, 4, (_text, *(_number,) * 6, _nullable_text, _level, _level)),
        ),
    )


def decode_document(kind, payload):
    """Return a document or the empty retained tombstone."""
    if len(payload) > MAX_PAYLOAD:
        raise InvalidDocument("too_large")
    if not payload:
        return None
    try:
        value = json.loads(payload.decode("utf-8"), parse_int=_integer,
                           parse_float=_finite, parse_constant=_finite)
    except (ValueError, RecursionError) as exc:
        raise InvalidDocument("invalid_json") from exc
    if not isinstance(value, dict):
        raise InvalidDocument("invalid_shape")
    if type(value.get("v")) is not int or value["v"] != 1:
        raise InvalidDocument("unsupported_version")
    if not _fields(value, ts=lambda ts: ts is None or type(ts) is int and ts >= 0):
        raise InvalidDocument("invalid_shape")
    if not (_home(value) if kind == "home" else _outdoor(value)):
        raise InvalidDocument("invalid_shape")
    return value
