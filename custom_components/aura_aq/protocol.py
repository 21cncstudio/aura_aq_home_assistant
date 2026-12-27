"""Aura AQ bridge v1 wire codec, independent of Home Assistant."""

import base64
import hashlib
import hmac
import json
import secrets

LABEL = b"aura-ha/v1\0"
MAX_INTEGER = (1 << 53) - 1
MAX_TIME = 9_999_999_999_999
MAX_TTL = 5000
MAX_RECORD_BYTES = 192
PAGE_SIZE = 4
MAX_PAGES = 8
MAX_ENTITIES = PAGE_SIZE * MAX_PAGES
DOMAINS = ("light", "switch", "sensor", "binary_sensor")
CONTROL_DOMAINS = ("light", "switch")
SENSOR_UNITS = {
    "temperature": ("°C", "°F", "K"),
    "humidity": ("%",),
    "battery": ("%",),
    "illuminance": ("lx",),
    "power": ("W", "kW"),
    "energy": ("Wh", "kWh"),
    "voltage": ("V", "mV"),
    "current": ("A", "mA"),
    "pressure": ("Pa", "hPa", "kPa", "mbar", "bar", "inHg", "psi"),
    "carbon_dioxide": ("ppm",),
    "carbon_monoxide": ("ppm",),
    "pm25": ("µg/m³",),
}
CONTACT_CLASSES = ("door", "window", "opening", "garage_door")
BINARY_CLASSES = CONTACT_CLASSES + ("motion", "occupancy", "presence", "moisture", "smoke", "carbon_monoxide")
LIMITS = {
    "manifest": 256, "page": 1024, "state": 256, "contact": 256,
    "contact_ack": 256, "sync": 256, "session": 256, "heartbeat": 256,
    "command": 512, "result": 512, "revoked": 256, "rooms": 1024, "rooms_result": 1024,
}
STATIC_TOPICS = {
    ("to-hub", "catalog/manifest"): "manifest",
    ("to-ha", "sync"): "sync",
    ("to-hub", "session"): "session",
    ("to-ha", "heartbeat"): "heartbeat",
    ("to-ha", "revoked"): "revoked",
    ("to-hub", "heartbeat"): "heartbeat",
    ("to-ha", "command"): "command",
    ("to-hub", "result"): "result",
    ("to-hub", "rooms"): "rooms",
    ("to-ha", "rooms-result"): "rooms_result",
}
RETAINED = {"manifest", "page", "state", "revoked"}
PAGE_KEYS = {f"{index:02d}": index for index in range(MAX_PAGES)}
BASE_FIELDS = {"v", "t", "e", "s", "ts"}
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
HEX = "0123456789abcdef"
REJECTION_REASONS = ("not_selected", "read_only", "unsupported", "unavailable", "busy", "clock", "no_session")
FAILURE_REASONS = ("service_error", "target_changed", "unavailable")


class ProtocolError(ValueError):
    """A stable rejection code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def new_id():
    """Return an opaque 128-bit ID."""
    return secrets.token_hex(16)


def _is_hex(value):
    return isinstance(value, str) and len(value) == 32 and all(ch in HEX for ch in value)


def _is_b64(value):
    # The final base64url character of a 32-byte digest has two zero pad bits.
    return (
        isinstance(value, str) and len(value) == 43
        and all(ch in B64 for ch in value) and value[-1] in B64[::4]
    )


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def _topic(topic, pair, direction):
    if not isinstance(topic, str) or not 1 <= len(topic) <= 96:
        raise ProtocolError("topic")
    parts = topic.split("/", 4)
    if len(parts) != 5 or parts[:2] != ["aura-ha", "v1"] or not _is_hex(parts[2]):
        raise ProtocolError("topic")
    if parts[2] != pair:
        raise ProtocolError("pair")
    if parts[3] != direction or direction not in {"to-ha", "to-hub"}:
        raise ProtocolError("direction")
    tail = parts[4]
    kind = STATIC_TOPICS.get((direction, tail))
    if kind is not None:
        return kind, None
    group, _, item = tail.partition("/")
    if direction == "to-hub" and group == "catalog" and item in PAGE_KEYS:
        return "page", PAGE_KEYS[item]
    if _is_hex(item):
        if direction == "to-hub" and group in {"state", "contact"}:
            return group, item
        if direction == "to-ha" and group == "contact-ack":
            return "contact_ack", item
    raise ProtocolError("topic")


def _mac(key, topic, body):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ProtocolError("key")
    return _b64(hmac.digest(key, LABEL + topic.encode("ascii") + b"\0" + body, "sha256"))


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ProtocolError("duplicate_key")
        result[name] = value
    return result


def _integer(token):
    if len(token) > 17:
        raise ProtocolError("number")
    value = int(token)
    if abs(value) > MAX_INTEGER:
        raise ProtocolError("number")
    return value


def _real(token):
    value = float(token)
    if not -MAX_INTEGER <= value <= MAX_INTEGER:
        raise ProtocolError("number")
    if value == 0 and any(ch in "123456789" for ch in token.lower().split("e", 1)[0]):
        raise ProtocolError("number")
    return value


def _nonfinite(_token):
    raise ProtocolError("number")


DECODER = json.JSONDecoder(
    object_pairs_hook=_object, parse_int=_integer, parse_float=_real, parse_constant=_nonfinite
)


def _validate_strings(value):
    if isinstance(value, str):
        if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ProtocolError("characters")
    elif isinstance(value, list):
        for item in value:
            _validate_strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_strings(key)
            _validate_strings(item)


def _text(value, limit, *, empty=False):
    return (
        isinstance(value, str) and (empty or bool(value))
        and len(value.encode("utf-8")) <= limit
    )


def _uint(value, high=MAX_INTEGER, low=0):
    return type(value) is int and low <= value <= high


def _fields(obj, required, optional=(), *, envelope=False):
    if not isinstance(obj, dict):
        raise ProtocolError("schema")
    required = set(required) | (BASE_FIELDS if envelope else set())
    if not required <= obj.keys() <= required.union(optional):
        raise ProtocolError("schema")


def _require(condition):
    if not condition:
        raise ProtocolError("schema")


def _record(record):
    _fields(record, ("id", "k", "n", "c"), ("u", "d", "z"))
    kind = record["k"]
    if kind not in DOMAINS:
        raise ProtocolError("domain")
    _require(_is_hex(record["id"]) and _text(record["n"], 48))
    _require("z" not in record or _text(record["z"], 48))
    allowed_caps = {"light": 3, "switch": 1, "sensor": 0, "binary_sensor": 0}
    _require(_uint(record["c"], allowed_caps[kind]))
    if kind == "sensor" and ("d" in record or "u" in record):
        _require(_text(record.get("u"), 16) and _text(record.get("d"), 32))
        _require(record["u"] in SENSOR_UNITS.get(record["d"], ()))
    elif kind == "binary_sensor":
        _require("u" not in record and ("d" not in record or record["d"] in BINARY_CLASSES))
    else:
        _require("u" not in record and "d" not in record)


def _skip_spaces(document, pos):
    while document[pos] == " ":
        pos += 1
    return pos


def _record_wire_sizes(document):
    """Measure exact record spans after the full JSON structure is validated."""
    pos = 1
    while True:
        name, end = DECODER.raw_decode(document, _skip_spaces(document, pos))
        pos = _skip_spaces(document, _skip_spaces(document, end) + 1)
        if name == "items":
            pos += 1
            while True:
                start = _skip_spaces(document, pos)
                _, end = DECODER.raw_decode(document, start)
                if len(document[start:end].encode("utf-8")) > MAX_RECORD_BYTES:
                    raise ProtocolError("record_size")
                pos = _skip_spaces(document, end)
                if document[pos] == "]":
                    return
                pos += 1
        _, end = DECODER.raw_decode(document, pos)
        pos = _skip_spaces(document, end) + 1


def _catalog(obj, kind, suffix, document):
    if kind == "page":
        _fields(obj, ("r", "p", "items"), envelope=True)
        records = obj["items"]
        _require(type(obj["p"]) is int and obj["p"] == suffix)
        _require(isinstance(records, list) and 1 <= len(records) <= PAGE_SIZE)
        for record in records:
            _record(record)
        _require(len({record["id"] for record in records}) == len(records))
        _record_wire_sizes(document)
    else:
        _fields(obj, ("r", "n", "p", "h"), envelope=True)
        _require(_uint(obj["n"], MAX_ENTITIES) and _uint(obj["p"], MAX_PAGES))
        _require(obj["p"] == (obj["n"] + PAGE_SIZE - 1) // PAGE_SIZE and _is_b64(obj["h"]))
    _require(_uint(obj["r"], low=1))


def _state(obj):
    _fields(obj, ("r", "k", "a"), ("x", "b"), envelope=True)
    _require(_uint(obj["r"], low=1) and type(obj["a"]) is bool)
    kind = obj["k"]
    if kind not in DOMAINS:
        raise ProtocolError("domain")
    if not obj["a"]:
        _require("x" not in obj and "b" not in obj)
        return
    value = obj.get("x")
    if kind == "sensor":
        _require(type(value) in (int, float) or _text(value, 48, empty=True))
    else:
        _require(type(value) is bool)
    if "b" in obj:
        _require(kind == "light" and value is True and _uint(obj["b"], 255))


def _contact(obj, kind):
    if kind == "contact_ack":
        _fields(obj, ("r", "ack"), envelope=True)
        _require(_uint(obj["ack"], low=1))
    else:
        _fields(obj, ("r", "m"), ("a", "x"), envelope=True)
        mode = obj["m"]
        if mode == "gap":
            _require("a" not in obj and "x" not in obj)
        elif mode == "edge":
            _require("a" not in obj and type(obj.get("x")) is bool)
        else:
            _require(mode == "snapshot" and type(obj.get("a")) is bool)
            _require(type(obj.get("x")) is bool if obj["a"] else "x" not in obj)
    _require(_uint(obj["r"], low=1))


def _command(obj):
    _fields(obj, ("r", "q", "id", "op", "exp", "ttl"), ("b",), envelope=True)
    _require(_uint(obj["r"], low=1))
    _require(_is_hex(obj["q"]) and _is_hex(obj["id"]))
    _require(obj["op"] in ("turn_on", "turn_off", "set_brightness"))
    if obj["op"] == "set_brightness":
        _require(_uint(obj.get("b"), 255, 1))
    else:
        _require("b" not in obj)
    _require(_uint(obj["exp"], MAX_TIME) and _uint(obj["ttl"], MAX_TTL, 1))
    _require(obj["ttl"] <= obj["exp"] - obj["ts"] <= MAX_TTL)


def _result(obj):
    _fields(obj, ("q", "id", "status"), ("why", "obs"), envelope=True)
    _require(_is_hex(obj["q"]) and _is_hex(obj["id"]))
    status = obj["status"]
    if status == "confirmed":
        _require("why" not in obj and _uint(obj.get("obs"), low=1))
    elif status in ("rejected", "failed"):
        reasons = REJECTION_REASONS if status == "rejected" else FAILURE_REASONS
        _require(obj.get("why") in reasons and "obs" not in obj)
        if obj["why"] == "no_session":
            _require(obj["s"] == 1)
    else:
        _require(status in ("accepted", "expired", "timeout"))
        _require("why" not in obj and "obs" not in obj)


def _rooms(obj):
    _fields(obj, ("q", "rooms"), envelope=True)
    rooms = obj["rooms"]
    _require(_is_hex(obj["q"]) and isinstance(rooms, list) and len(rooms) <= 8)
    for room in rooms:
        # A new room brings its icon. A renamed one travels alone with its old name.
        _require(isinstance(room, dict) and "n" in room and len(room) == 2)
        _require(_text(room["n"], 47))
        _require(_text(room["i"], 19) if "i" in room else len(rooms) == 1 and _text(room.get("o"), 47))


def _rooms_result(obj):
    _fields(obj, ("q", "status", "rooms"), envelope=True)
    _require(_is_hex(obj["q"]) and obj["status"] in ("saved", "full", "busy", "failed"))
    _require(isinstance(obj["rooms"], list) and all(_text(name, 47) for name in obj["rooms"]))


def _body(raw, kind, suffix):
    try:
        document = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ProtocolError("utf8") from None
    if any(ord(ch) < 32 for ch in document):
        raise ProtocolError("characters")
    document = document.strip(" ")
    try:
        obj = DECODER.decode(document)
        _validate_strings(obj)
    except (json.JSONDecodeError, RecursionError):
        raise ProtocolError("json") from None

    if not isinstance(obj, dict):
        raise ProtocolError("schema")
    if type(obj.get("v")) is not int or obj["v"] != 1:
        raise ProtocolError("version")
    if obj.get("t") != kind:
        raise ProtocolError("type")
    _require(_uint(obj.get("ts"), MAX_TIME))
    handshake = kind in ("sync", "session")
    _require(_uint(obj.get("s"), 0 if handshake else MAX_INTEGER, 0 if handshake else 1))
    _require(obj.get("e") is None if kind == "sync" else _is_hex(obj.get("e")))

    if kind in ("page", "manifest"):
        _catalog(obj, kind, suffix, document)
    elif kind == "state":
        _state(obj)
    elif kind in ("contact", "contact_ack"):
        _contact(obj, kind)
    elif kind == "command":
        _command(obj)
    elif kind == "result":
        _result(obj)
    elif kind == "rooms":
        _rooms(obj)
    elif kind == "rooms_result":
        _rooms_result(obj)
    elif kind == "session":
        _fields(obj, ("nonce", "r", "h"), envelope=True)
        _require(_is_hex(obj["nonce"]) and _uint(obj["r"], low=1) and _is_b64(obj["h"]))
    elif kind == "sync":
        _fields(obj, ("nonce",), envelope=True)
        _require(_is_hex(obj["nonce"]))
    elif kind == "revoked":
        _fields(obj, (), envelope=True)
        _require(obj["s"] == 1)
    else:
        _fields(obj, ("r",), envelope=True)
        _require(_uint(obj["r"], low=1))
    return obj


def encode(key, topic, message, *, pair, direction):
    """Serialize and sign a structurally valid v1 message."""
    kind, suffix = _topic(topic, pair, direction)
    try:
        body = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise ProtocolError("json") from None
    if len(body) + 44 > LIMITS[kind]:
        raise ProtocolError("size")
    _body(body, kind, suffix)
    return _mac(key, topic, body) + b"." + body


def decode(key, topic, payload, *, pair, direction, retained=False,
           epoch=None, last_seq=None, now_ms=None):
    """Authenticate and parse a frame, with optional receiver freshness checks.

    Returns the message and exact authenticated body. A cache deletion returns
    (None, None). The live bridge supplies session and sequence context and checks
    its command cache before checking sequence and TTL for a retry.
    """
    kind, suffix = _topic(topic, pair, direction)
    if len(payload) > LIMITS[kind]:
        raise ProtocolError("size")
    if retained and kind not in RETAINED:
        raise ProtocolError("retained")
    if not payload and kind in RETAINED:
        return None, None
    if len(payload) < 46 or payload[43:44] != b".":
        raise ProtocolError("frame")
    try:
        tag = payload[:43].decode("ascii")
    except UnicodeDecodeError:
        raise ProtocolError("base64") from None
    if not _is_b64(tag):
        raise ProtocolError("base64")
    raw = payload[44:]
    if not hmac.compare_digest(payload[:43], _mac(key, topic, raw)):
        raise ProtocolError("mac")
    obj = _body(raw, kind, suffix)
    if kind not in ("sync", "session", "revoked"):
        if epoch is not None and obj["e"] != epoch:
            raise ProtocolError("epoch")
        if last_seq is not None and obj["s"] <= last_seq:
            raise ProtocolError("sequence")
    if kind == "command" and now_ms is not None:
        command_budget_ms(obj, now_ms)
    return obj, raw


def command_budget_ms(command, now_ms):
    """Bound the local monotonic admission window using a valid UTC reading."""
    if not _uint(now_ms, MAX_TIME, 1) or command["ts"] > now_ms + 1000:
        raise ProtocolError("clock")
    remaining = min(command["ttl"], command["exp"] - now_ms)
    if remaining <= 0:
        raise ProtocolError("expired")
    return remaining


def catalog_hash(pages):
    """Hash exact authenticated page bodies in page order, length delimited."""
    digest = hashlib.sha256()
    for body in pages:
        digest.update(len(body).to_bytes(2, "big"))
        digest.update(body)
    return _b64(digest.digest()).decode("ascii")


def validate_catalog(manifest, pages):
    """Validate decoded pages in index order and return the complete records."""
    if len(pages) != manifest["p"]:
        raise ProtocolError("catalog")
    records = []
    for index, (page, _) in enumerate(pages):
        expected = min(PAGE_SIZE, manifest["n"] - index * PAGE_SIZE)
        if (
            page["p"] != index or page["e"] != manifest["e"] or page["r"] != manifest["r"]
            or len(page["items"]) != expected
        ):
            raise ProtocolError("catalog")
        records.extend(page["items"])
    if (
        len({record["id"] for record in records}) != len(records)
        or catalog_hash(raw for _, raw in pages) != manifest["h"]
    ):
        raise ProtocolError("catalog")
    return records
