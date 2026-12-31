"""Expose the paired Hub's read-only card snapshots over HA WebSocket."""

from collections import Counter
from functools import partial

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import mqtt, websocket_api
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
import voluptuous as vol

from .cards_data import InvalidDocument, decode_document, discovery_ids
from .const import DOMAIN


class Cards:
    def __init__(self, bridge):
        self.bridge = bridge
        self.hass = bridge.hass
        self.root = f"aura-cards/v1/{bridge.pair.identifier}/"
        self.documents = {"home": None, "outdoor": None}
        self.rejections = Counter()
        self._unconfirmed = set()
        self._watches = []
        self._listeners = {}
        self._pending = None
        self._closed = False

    async def start(self):
        for kind in self.documents:
            watch = await mqtt.async_subscribe(
                self.hass, self.root + kind, partial(self._receive, kind), qos=1, encoding=None,
            )
            if self._closed:
                watch()
                return
            self._watches.append(watch)
        self._watches.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry))

    @callback
    def _receive(self, kind, message):
        if self._closed:
            return
        self._unconfirmed.discard(kind)
        try:
            document = decode_document(kind, message.payload)
        except InvalidDocument as exc:
            self.rejections[str(exc)] += 1
            return
        if document != self.documents[kind]:
            self.documents[kind] = document
            self.changed()

    @callback
    def reconnected(self):
        """Notice the retained documents that the broker no longer has.

        A document that the Hub took back while Home Assistant was away leaves no message behind.
        """
        self._unconfirmed = set(self.documents)

    @callback
    def _registry(self, event):
        if event.data.get("entity_id", "").startswith("sensor."):
            self.changed()

    @callback
    def changed(self):
        if self._listeners and self._pending is None:
            self._pending = self.hass.loop.call_soon(self._notify)

    @callback
    def _notify(self):
        self._pending = None
        for key in tuple(self._listeners):
            self._send(key)

    def _snapshot(self, user):
        online = self.bridge.connected and self.bridge.verified.is_set()
        if online:  # by now every retained document has arrived
            for kind in self._unconfirmed:
                self.documents[kind] = None
            self._unconfirmed.clear()
        home = self.documents["home"]
        registry = er.async_get(self.hass)
        auras = []
        for aura in home["auras"] if home else ():
            entities = {}
            for metric, unique_id in discovery_ids(aura):
                if (entity_id := registry.async_get_entity_id("sensor", mqtt.DOMAIN, unique_id)) is None:
                    continue
                entry = registry.async_get(entity_id)
                if entry and not entry.disabled and user.permissions.check_entity(entity_id, POLICY_READ):
                    entities[metric] = entity_id
            item = {
                "id": aura["id"], "name": aura["name"], "zone": aura["zone"], "model": aura["model"],
                "online": online and aura["online"], "entities": entities,
            }
            if aura.get("hub") is True:  # the room the Hub itself measures
                item["hub"] = True
            if "metric_levels" in aura:
                item["metric_levels"] = aura["metric_levels"]
            auras.append(item)
        return {"online": online, "home": home, "outdoor": self.documents["outdoor"], "auras": auras}

    def _send(self, key):
        connection, subscription = key
        event = self._snapshot(connection.user)
        if event != self._listeners[key]:
            self._listeners[key] = event
            connection.send_event(subscription, event)

    @callback
    def subscribe(self, connection, subscription):
        key = (connection, subscription)
        self._listeners[key] = None
        connection.subscriptions[subscription] = partial(self._listeners.pop, key, None)
        connection.send_result(subscription)
        self._send(key)

    @callback
    def close(self):
        self._closed = True
        for watch in self._watches:
            watch()
        self._watches.clear()
        if self._pending:
            self._pending.cancel()
            self._pending = None
        for connection, subscription in self._listeners:
            connection.send_event(subscription, {
                "online": False, "home": None, "outdoor": None, "auras": [], "closed": True,
            })
        self._listeners.clear()
        self.documents = dict.fromkeys(self.documents)


@websocket_api.websocket_command({
    vol.Required("type"): "aura_aq/cards/subscribe",
    vol.Optional("entry_id"): str,
})
@callback
def async_subscribe(hass, connection, msg):
    """Subscribe a signed-in user to one loaded, paired Hub."""
    entry_id = msg.get("entry_id")
    cards = [
        bridge.cards for entry in hass.config_entries.async_entries(DOMAIN)
        if (entry_id is None or entry.entry_id == entry_id)
        and (bridge := getattr(entry, "runtime_data", None)) and bridge.cards
    ]
    if len(cards) != 1:
        connection.send_error(
            msg["id"], "entry_required" if cards else "not_paired",
            "Select a Hub entry" if cards else "No paired Hub entry is loaded",
        )
        return
    cards[0].subscribe(connection, msg["id"])
