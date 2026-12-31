"""Publish selected Home Assistant entities through the native MQTT session."""

import asyncio
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from time import time_ns

from homeassistant.components import mqtt
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event

from .const import DOMAIN, IMPORTS
from .commands import Commands, clock_sample
from .contact_stream import Contact
from .pairing import PairingError, read_status
from .projection import project
from .protocol import HEX, MAX_INTEGER, MAX_PAGES, PAGE_SIZE, ProtocolError, catalog_hash, decode, encode, new_id

HEARTBEAT = 30
STALE = 90
HANDOFF = DOMAIN + "_verified_bridge"
STATE_INTERVAL = 0.125
ROOMS_REPEAT = 1


def offer_verified_bridge(hass, bridge):
    """Keep the confirmed MQTT session through entry creation or reload."""
    identifier = bridge.pair.identifier
    pending = hass.data.setdefault(HANDOFF, {})

    def expire():
        if pending.pop(identifier, None):
            hass.async_create_background_task(bridge.close(), "Close unclaimed Aura AQ bridge")

    pending[identifier] = bridge, hass.loop.call_later(30, expire)


def take_verified_bridge(hass, pair):
    if pending := hass.data.get(HANDOFF, {}).pop(pair.identifier, None):
        bridge, expiry = pending
        expiry.cancel()
        if not bridge.revoked:
            return bridge
    return None


@dataclass
class Catalog:
    epoch: str
    revision: int
    sources: dict
    frames: tuple
    created: float
    nonce: str | None = None
    clock_offset: int = 0
    state_seq: int = 0
    dirty: dict = field(default_factory=dict)
    contacts: dict = field(default_factory=dict)
    contact_floors: dict = field(default_factory=dict)


class Bridge:
    def __init__(self, hass, pair, host, hub_id, entry_id=None):
        self.hass = hass
        self.pair = pair
        self.host = host
        self.hub_id = hub_id
        self.entry_id = entry_id
        self.root = f"aura-ha/v1/{pair.identifier}/"
        self.active = self.staged = self.pending = None
        self.last_received = self.receive_seq = self.sent = self.next_send = 0
        self.verified = asyncio.Event()
        self.revoked = self.connected = False
        self._subscription = self._watch_connection = self._task = None
        self._watch_state = None
        self._registry_watches = []
        self._watch_entry = None
        self._entry = None
        self._sources = {}
        self._by_entity = {}
        self._selected_topics = set()
        self._retained_ids = set()
        self._interrupted = set()
        self._projection_reasons = Counter()
        self._invalid_values = set()
        self._refresh = True
        self._cleanup = None
        self._catalog_needs_send = False
        self._inbox = asyncio.Queue(maxsize=64)
        self._next_status = self._next_state = self._generation = 0
        self.commands = Commands(self)
        self.cards = None
        self._rooms_request = self._rooms_reply = None
        self.known_areas = None  # Areas from before pairing, until the rooms and devices are chosen.

    @property
    def epoch(self):
        return self.active.epoch if self.active else None

    @property
    def projection_reasons(self):
        reasons = self._projection_reasons.copy()
        if self._invalid_values:
            reasons["invalid_state_value"] = len(self._invalid_values)
        return dict(reasons)

    def attach(self, entry):
        self.entry_id = entry.entry_id
        self._entry = entry
        self._watch_entry = entry.add_update_listener(self._entry_updated)
        for event in (er.EVENT_ENTITY_REGISTRY_UPDATED, dr.EVENT_DEVICE_REGISTRY_UPDATED, ar.EVENT_AREA_REGISTRY_UPDATED):
            self._registry_watches.append(self.hass.bus.async_listen(event, self._registry_updated))
        self._update_sources()

    async def _entry_updated(self, _hass, entry):
        self.host = entry.data[CONF_HOST]
        self._update_sources()

    @callback
    def _registry_updated(self, _event):
        self._refresh = True

    def _update_sources(self):
        self._refresh = False
        imports = self._entry.options.get(IMPORTS, {}) if self._entry else {}
        sources, self._projection_reasons = project(self.hass, self.hub_id, imports)
        self._invalid_values.intersection_update(
            identifier for identifier, source in sources.items() if source == self._sources.get(identifier)
        )
        self._sources = sources
        self._selected_topics = {
            identifier for option in imports.values() if isinstance(option, dict)
            if isinstance(identifier := option.get("bridge_id"), str)
            and len(identifier) == 32 and all(c in HEX for c in identifier)
        }
        self._interrupted.intersection_update(self._sources)
        by_entity = {source.entity_id: identifier for identifier, source in self._sources.items()}
        if by_entity.keys() != self._by_entity.keys():
            if self._watch_state:
                self._watch_state()
            self._watch_state = (
                async_track_state_change_event(self.hass, by_entity, self._state_changed) if by_entity else None
            )
        self._by_entity = by_entity

    @callback
    def _state_changed(self, event):
        entity_id = event.data["entity_id"]
        identifier = self._by_entity.get(entity_id)
        old, new = event.data["old_state"], event.data["new_state"]
        metadata = ("friendly_name", "device_class", "unit_of_measurement", "supported_color_modes")
        if not old or not new or any(old.attributes.get(k) != new.attributes.get(k) for k in metadata):
            self._refresh = True
        self.commands.observe(identifier, new)
        for catalog in (self.active, self.staged, self.pending):
            if catalog and (source := catalog.sources.get(identifier)) and source.entity_id == entity_id:
                catalog.dirty[identifier] = None
                if contact := catalog.contacts.get(identifier):
                    contact.update(source.value(new))

    async def start(self):
        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            raise PairingError("pairing_verify")
        self.connected = mqtt.is_connected(self.hass)
        self._subscription = await mqtt.async_subscribe(
            self.hass, self.root + "to-ha/#", self._receive, qos=1, encoding=None,
        )
        self._watch_connection = mqtt.async_subscribe_connection_status(self.hass, self._connection)
        self._task = self.hass.async_create_background_task(self._run(), "Aura AQ bridge")

    async def close(self):
        self.close_cards()
        self._unsubscribe()
        self._reset()
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self.clear_retained()

    def close_cards(self):
        if self.cards:
            self.cards.close()
            self.cards = None

    def _unsubscribe(self):
        for watch in (self._watch_connection, self._subscription, self._watch_state, self._watch_entry,
                      *self._registry_watches):
            if watch:
                watch()
        self._watch_connection = self._subscription = self._watch_state = self._watch_entry = None
        self._registry_watches.clear()

    def _reset(self):
        self.commands.clear()
        for catalog in (self.active, self.staged, self.pending):
            if catalog:
                self._interrupted.update(
                    identifier for identifier, contact in catalog.contacts.items() if contact.interrupted
                )
        self._interrupted.intersection_update(self._sources)
        self.active = self.staged = self.pending = None
        self.last_received = self.receive_seq = self.sent = self.next_send = self._next_state = 0
        self._cleanup = None
        self._generation += 1
        self.verified.clear()
        if self.cards:
            self.cards.changed()
        while not self._inbox.empty():
            self._inbox.get_nowait()

    @callback
    def _connection(self, connected):
        self.connected = connected
        if not connected:
            self._reset()
        elif self.cards:
            self.cards.reconnected()

    @callback
    def _receive(self, message):
        suffix = message.topic.removeprefix(self.root + "to-ha/")
        ack_prefix = "contact-ack/"
        command = suffix == "command"
        limit = 512 if command else 1024 if suffix == "rooms-result" else 256
        if (self.connected and message.topic != suffix and len(message.payload) <= limit
                and (suffix in ("sync", "heartbeat", "revoked", "command", "rooms-result")
                     or (suffix.startswith(ack_prefix) and self.active
                         and suffix[len(ack_prefix):] in self.active.contacts))
                and not self._inbox.full()):
            self._inbox.put_nowait((message, self.hass.loop.time(), clock_sample() if command else None))

    def _frame(self, kind, suffix, epoch, seq, **fields):
        return encode(
            self.pair.key, self.root + "to-hub/" + suffix,
            {"v": 1, "t": kind, "e": epoch, "s": seq, "ts": time_ns() // 1_000_000, **fields},
            pair=self.pair.identifier, direction="to-hub",
        )

    async def _publish(self, suffix, data, retain=False):
        generation = self._generation
        if not self.connected:
            raise HomeAssistantError("Aura AQ MQTT disconnected")
        async with asyncio.timeout(5):
            await mqtt.async_publish(self.hass, self.root + "to-hub/" + suffix, data, 1, retain)
        if generation != self._generation:
            raise HomeAssistantError("Aura AQ bridge session changed")

    async def clear_retained(self):
        """Clear the exact retained topics owned by this entry where reachable."""
        if not self.connected:
            return
        with suppress(HomeAssistantError, TimeoutError):
            async with asyncio.timeout(5):
                await self._publish("catalog/manifest", b"", True)
                await self._clear_obsolete(0, (), self._selected_topics)

    async def _clear_obsolete(self, pages, ids, extra=()):
        for index in range(pages, MAX_PAGES):
            await self._publish(f"catalog/{index:02}", b"", True)
        for identifier in sorted(self._retained_ids.union(extra).difference(ids)):
            await self._publish("state/" + identifier, b"", True)
            self._retained_ids.discard(identifier)

    def _catalog(self, epoch, revision, now, nonce=None):
        records = [source.record for source in self._sources.values()]
        pages = []
        for index, start in enumerate(range(0, len(records), PAGE_SIZE)):
            suffix = f"catalog/{index:02}"
            wire = self._frame("page", suffix, epoch, revision, r=revision, p=index,
                               items=records[start:start + PAGE_SIZE])
            pages.append((suffix, wire, True))
        digest = catalog_hash(wire[44:] for _, wire, _ in pages)
        manifest = self._frame("manifest", "catalog/manifest", epoch, revision, r=revision,
                               h=digest, n=len(records), p=len(pages))
        frames = [*pages, ("catalog/manifest", manifest, True)]
        if nonce:
            session = self._frame("session", "session", epoch, 0, nonce=nonce, r=revision, h=digest)
            frames.insert(0, ("session", session, False))
        catalog = Catalog(epoch, revision, self._sources, tuple(frames), now, nonce)
        utc, mono = clock_sample()
        catalog.clock_offset = utc - mono
        if not nonce and self.active:
            catalog.state_seq = self.active.state_seq
            catalog.clock_offset = self.active.clock_offset
            catalog.nonce = self.active.nonce
            # The Hub keeps the sequence for an ID while a revision changes its class.
            catalog.contact_floors = {
                identifier: seq for identifier, seq in self.active.contact_floors.items()
                if identifier in catalog.sources
            }
            catalog.contact_floors.update(
                (identifier, contact.seq) for identifier, contact in self.active.contacts.items()
                if identifier in catalog.sources
            )
        catalog.dirty = dict.fromkeys(catalog.sources)
        for identifier, source in catalog.sources.items():
            if not source.contact:
                continue
            previous = self.active.contacts.get(identifier) if self.active else None
            catalog.contacts[identifier] = Contact(
                source.value(self.hass.states.get(source.entity_id)),
                catalog.contact_floors.get(identifier, 0),
                identifier in self._interrupted or bool(previous and previous.interrupted),
            )
        return catalog

    async def _send_catalog(self, catalog):
        for suffix, wire, retained in catalog.frames:
            await self._publish(suffix, wire, retained)

    async def _heartbeat(self, now, revision=None):
        if self.sent >= MAX_INTEGER:
            self._reset()
            return
        self.sent += 1
        await self._publish("heartbeat", self._frame("heartbeat", "heartbeat", self.epoch, self.sent,
                                                    r=revision or self.active.revision))
        self.next_send = now + HEARTBEAT

    async def _handle(self, message, now, sample=None):
        try:
            frame, body = decode(
                self.pair.key, message.topic, message.payload, pair=self.pair.identifier,
                direction="to-ha", retained=message.retain,
            )
        except ProtocolError:
            return
        if not frame:
            return
        kind = frame["t"]
        if kind == "revoked":
            self.revoked = True
            self._reset()
            self.close_cards()
            await self.clear_retained()
            if self.entry_id and (entry := self.hass.config_entries.async_get_entry(self.entry_id)):
                if entry.data.get("pair") == self.pair.identifier:
                    self.hass.config_entries.async_update_entry(
                        entry, data={k: v for k, v in entry.data.items() if k not in {"pair", "pair_key"}},
                    )
                    self._pairing_issue()
            self.pair = None
        elif kind == "sync":
            nonce = frame["nonce"]
            if self.active and self.active.nonce == nonce:
                return
            if not self.pending or self.pending.nonce != nonce:
                self.pending = self._catalog(new_id(), 1, now, nonce)
            await self._send_catalog(self.pending)
        elif kind == "contact_ack":
            identifier = message.topic.rsplit("/", 1)[-1]
            if self.active and frame["e"] == self.epoch and frame["r"] == self.active.revision:
                if contact := self.active.contacts.get(identifier):
                    contact.ack(frame["ack"], frame["s"])
        elif kind == "heartbeat":
            await self._ack_catalog(frame, now)
        elif kind == "command":
            await self.commands.handle(frame, body, now, sample)
        elif kind == "rooms_result":
            # A busy Hub gets the same request again.
            if frame["q"] == self._rooms_request and frame["status"] != "busy" and not self._rooms_reply.done():
                self._rooms_reply.set_result((frame["status"], frame["rooms"]))

    async def exchange_rooms(self, rooms=(), wait=10):
        """Send rooms until the Hub answers with a status and its room names."""
        self._rooms_request = request = new_id()
        self._rooms_reply = reply = self.hass.loop.create_future()
        deadline = self.hass.loop.time() + wait
        while not reply.done() and self.hass.loop.time() < deadline:
            if self.connected and self.epoch:
                with suppress(HomeAssistantError, TimeoutError):
                    await self._publish("rooms", self._frame(
                        "rooms", "rooms", self.epoch, 1, q=request, rooms=list(rooms),
                    ))
            await asyncio.wait((reply,), timeout=ROOMS_REPEAT)
        return reply.result() if reply.done() else None

    async def _ack_catalog(self, frame, now):
        promoted = None
        if self.pending and frame["e"] == self.pending.epoch and frame["r"] == self.pending.revision:
            promoted = self.pending
            if self.active:
                for identifier, contact in promoted.contacts.items():
                    source = promoted.sources[identifier]
                    previous = self.active.contacts.get(identifier)
                    promoted.contacts[identifier] = Contact(
                        source.value(self.hass.states.get(source.entity_id)),
                        interrupted=contact.interrupted or bool(previous and previous.interrupted),
                    )
            self.pending = self.staged = None
            self.receive_seq = self.sent = 0
            self.commands.clear()
            self._interrupted.clear()
        elif (frame["e"] != self.epoch or frame["s"] <= self.receive_seq
              or not self.active or frame["r"] < self.active.revision):
            return
        elif self.staged and frame["r"] == self.staged.revision:
            promoted, self.staged = self.staged, None
        elif frame["r"] != self.active.revision:
            return
        if promoted:
            self.active = promoted
            self.verified.clear()
            if self.cards:
                self.cards.changed()
            self.active.dirty = dict.fromkeys(self.active.sources)
        self.receive_seq = frame["s"]
        self.last_received = now
        if promoted:
            pages = (len(promoted.sources) + PAGE_SIZE - 1) // PAGE_SIZE
            # Run cleanup after the heartbeat and after snapshots are eligible to send.
            self._cleanup = (pages, promoted.sources)
        if promoted or not self.sent or now >= self.next_send:
            await self._heartbeat(now)
        if not promoted and self.connected and self.sent and frame["s"] >= 2 and not self.staged:
            self.verified.set()
            if self.cards:
                self.cards.changed()
            self._clear_issue()

    async def _service(self, now):
        if self.active and not self.staged and not self.pending and self.active.sources != self._sources:
            if self.active.revision == MAX_INTEGER:
                self._reset()
                return
            self.staged = self._catalog(self.epoch, self.active.revision + 1, now)
            self.verified.clear()
            if self.cards:
                self.cards.changed()
            self._catalog_needs_send = True
            self.commands.invalidate_revision()
        if self.active:
            await self.commands.flush()
        if self.staged and self._catalog_needs_send:
            await self._send_catalog(self.staged)
            self._catalog_needs_send = False
        if self.active and now >= self.next_send:
            revision = self.staged.revision if self.staged and now - self.staged.created >= 15 else None
            await self._heartbeat(now, revision)
        catalog = self.staged or self.active or self.pending
        if not catalog:
            return
        if catalog is self.active:
            for identifier, contact in catalog.contacts.items():
                if contact.seq >= MAX_INTEGER:
                    self._reset()
                    return
                suffix = "contact/" + identifier
                try:
                    wire = contact.next_wire(now, lambda seq, fields: self._frame(
                        "contact", suffix, catalog.epoch, seq, r=catalog.revision, **fields,
                    ))
                except TimeoutError:
                    self._reset()
                    return
                if wire:
                    await self._publish(suffix, wire)
        if catalog.dirty and now >= self._next_state:
            identifier = next(iter(catalog.dirty))
            del catalog.dirty[identifier]
            self._next_state = now + STATE_INTERVAL
            try:
                await self._send_state(catalog, identifier)
            except (HomeAssistantError, TimeoutError):
                catalog.dirty[identifier] = None
                raise
        if self._cleanup and not self.pending and not self.staged:
            pages, ids = self._cleanup
            await self._clear_obsolete(pages, ids)
            self._cleanup = None

    async def _send_state(self, catalog, identifier, *, observed=None):
        source = catalog.sources[identifier]
        current = self.hass.states.get(source.entity_id)
        state = current if observed is None else observed
        if state is not current:
            catalog.dirty[identifier] = None
        value = source.value(state)
        if source == self._sources.get(identifier):
            if state and state.state not in {"unknown", "unavailable"} and not source.unsupported and not value["a"]:
                self._invalid_values.add(identifier)
            else:
                self._invalid_values.discard(identifier)
        suffix = "state/" + identifier
        if catalog.state_seq >= MAX_INTEGER:
            self._reset()
            return
        catalog.state_seq += 1
        sequence = catalog.state_seq
        while True:
            try:
                wire = self._frame("state", suffix, catalog.epoch, catalog.state_seq, r=catalog.revision,
                                   k=source.record["k"], **value)
                break
            except ProtocolError as error:
                if error.code != "size" or not isinstance(value.get("x"), str) or not value["x"]:
                    wire = self._frame("state", suffix, catalog.epoch, catalog.state_seq, r=catalog.revision,
                                       k=source.record["k"], a=False)
                    break
                else:
                    value["x"] = value["x"][:-1]
        self._retained_ids.add(identifier)
        await self._publish(suffix, wire, True)
        return sequence

    def _clear_issue(self):
        if self.entry_id:
            ir.async_delete_issue(self.hass, DOMAIN, f"pairing_{self.entry_id}")

    def _pairing_issue(self):
        ir.async_create_issue(
            self.hass, DOMAIN, f"pairing_{self.entry_id}", is_fixable=False,
            severity=ir.IssueSeverity.WARNING, translation_key="pairing_changed",
        )

    async def _check_pair(self, now):
        if not self.entry_id or self.verified.is_set() or now < self._next_status:
            return
        self._next_status = now + 30
        try:
            status = await read_status(self.hass, self.host, self.hub_id)
        except PairingError:
            return
        if status.get("paired") is False or (
            status.get("paired") is True and status.get("fingerprint") != self.pair.fingerprint
        ):
            self._pairing_issue()

    async def _run(self):
        loop = asyncio.get_running_loop()
        self._next_status = loop.time() + 10
        while True:
            try:
                async with asyncio.timeout(STATE_INTERVAL):
                    message = await self._inbox.get()
            except TimeoutError:
                message = None
            now = loop.time()
            if self.pending and now - self.pending.created >= 15:
                self.pending = None
            if self.active and now - self.last_received >= STALE:
                self._reset()
                message = None
            if self._refresh:
                self._update_sources()
            try:
                if self.connected and message:
                    await self._handle(*message)
                if self.revoked:
                    self._unsubscribe()
                    return
                if self.connected:
                    await self._service(now)
            except (HomeAssistantError, TimeoutError):
                pass
            await self._check_pair(now)
