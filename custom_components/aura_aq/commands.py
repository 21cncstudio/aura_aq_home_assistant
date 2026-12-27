"""Admit bounded command work and publish results from observed HA state."""

import asyncio
from dataclasses import dataclass, field
from time import monotonic_ns, time_ns

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_report_event

from .const import IMPORTS, MAX_IMPORTS
from .projection import project
from .protocol import MAX_INTEGER, MAX_TIME, ProtocolError, command_budget_ms

ACTIVE_LIMIT = 4
CACHE_LIMIT = 16
EPOCH_LIMIT = 1024
OBSERVATION_SECONDS = 10
BRIGHTNESS_TOLERANCE = 3
MIN_WALL_MS = 946684800000  # Before any supported HA release.
MAX_CLOCK_STEP_MS = 1000


def clock_sample():
    return time_ns() // 1_000_000, monotonic_ns() // 1_000_000


def trusted_clock(offset, sample):
    utc, mono = sample
    return MIN_WALL_MS <= utc <= MAX_TIME and abs(utc - mono - offset) <= MAX_CLOCK_STEP_MS


def matches_request(frame, value):
    if not value["a"] or value["x"] != (frame["op"] != "turn_off"):
        return False
    if "b" not in frame:
        return True
    brightness = value.get("b")
    return brightness is not None and abs(frame["b"] - brightness) <= BRIGHTNESS_TOLERANCE


@dataclass
class Work:
    frame: dict
    body: bytes
    catalog: object
    target: object
    deadline: float
    observe_until: float
    wire: bytes = b""
    needs_send: bool = True
    task: asyncio.Task | None = None
    observing: bool = False
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    observed: object = None
    outcome: dict | None = None
    observation_seq: int | None = None


class Commands:
    def __init__(self, bridge):
        self.bridge = bridge
        self.cache = {}
        self.busy = {}
        self.seen = set()
        self.active = {}
        self.sequence = self.result_sequence = 0
        self.rotate = False

    def clear(self):
        for work in self.active.values():
            if work.task:
                work.task.cancel()
        self.cache.clear()
        self.busy.clear()
        self.seen.clear()
        self.active.clear()
        self.sequence = self.result_sequence = 0
        self.rotate = False

    def invalidate_revision(self):
        for work in self.active.values():
            if work.task:
                work.task.cancel()
            work.outcome = {"status": "failed", "why": "target_changed"}
            work.observation_seq = None

    async def _busy_result(self, frame, body):
        if len(self.busy) >= CACHE_LIMIT:
            del self.busy[next(iter(self.busy))]
        wire = self._result(frame, "rejected", why="busy")
        self.busy[frame["q"]] = body, wire
        await self.bridge._publish("result", wire)

    def _target(self, frame, catalog):
        bridge = self.bridge
        imports = bridge._entry.options.get(IMPORTS, {}) if bridge._entry else {}
        identifier = frame["id"]
        advertised = catalog.sources.get(identifier)
        selected = {
            key: option for key, option in list(imports.items())[:MAX_IMPORTS]
            if isinstance(option, dict) and option.get("bridge_id") == identifier
        }
        if not advertised or len(selected) != 1:
            return None, "not_selected"
        sources, _ = project(bridge.hass, bridge.hub_id, selected)
        source = sources.get(identifier)
        if not source:
            return None, "unsupported"
        if not advertised.record["c"] & 1 or not source.record["c"] & 1:
            return None, "read_only"
        if frame["op"] == "set_brightness" and not (advertised.record["c"] & source.record["c"] & 2):
            return None, "unsupported"
        if source != advertised:
            return None, "not_selected"
        if not source.value(bridge.hass.states.get(source.entity_id))["a"]:
            return None, "unavailable"
        return source, None

    def _result(self, frame, status, **fields):
        self.result_sequence += 1
        return self.bridge._frame(
            "result", "result", frame["e"], self.result_sequence,
            q=frame["q"], id=frame["id"], status=status, **fields,
        )

    def _space(self, now):
        if len(self.cache) < CACHE_LIMIT:
            return True
        for request, work in self.cache.items():
            if request not in self.active and not work.needs_send and work.observe_until <= now:
                del self.cache[request]
                return True
        return False

    async def handle(self, frame, body, now, sample):
        bridge = self.bridge
        catalog = bridge.active
        if not bridge.connected:
            return
        if not catalog:
            # The Hub still has a live request. Echo its identity so it can
            # start a fresh handshake without dispatching this command.
            wire = bridge._frame("result", "result", frame["e"], 1,
                                 q=frame["q"], id=frame["id"], status="rejected", why="no_session")
            await bridge._publish("result", wire)
            return
        if frame["e"] != catalog.epoch or now - bridge.last_received >= 90:
            return
        request = frame["q"]
        if cached := self.cache.get(request):
            if cached.body == body:
                cached.needs_send = True
                await self.flush()
            return
        if cached := self.busy.get(request):
            if cached[0] == body:
                await bridge._publish("result", cached[1])
            return
        if (frame["s"] <= self.sequence or request in self.seen or frame["r"] != catalog.revision
                or bridge.staged or bridge.pending or not bridge.verified.is_set()):
            return
        if self.result_sequence >= MAX_INTEGER - 2 * EPOCH_LIMIT:
            self.rotate = True
            return
        self.sequence = frame["s"]
        if len(self.seen) >= EPOCH_LIMIT:
            first = not self.rotate
            self.rotate = True
            if first:
                await self._busy_result(frame, body)
            return
        self.seen.add(request)
        if not self._space(now):
            await self._busy_result(frame, body)
            return
        sample = sample or clock_sample()
        if not trusted_clock(catalog.clock_offset, sample):
            budget, reason = 0, "clock"
        else:
            try:
                budget, reason = command_budget_ms(frame, sample[0]), None
            except ProtocolError as error:
                budget, reason = 0, error.code
        deadline = now + budget / 1000
        admitted_at = bridge.hass.loop.time()
        if not reason and admitted_at >= deadline:
            reason = "expired"
        target, reason = (None, reason) if reason else self._target(frame, catalog)
        if not reason and (len(self.active) >= ACTIVE_LIMIT or
                           any(work.frame["id"] == frame["id"] for work in self.active.values())):
            reason = "busy"
        status = "expired" if reason == "expired" else "rejected" if reason else "accepted"
        work = Work(frame, body, catalog, target, deadline,
                    admitted_at + OBSERVATION_SECONDS if not reason else admitted_at)
        work.wire = self._result(frame, status, **({"why": reason} if status == "rejected" else {}))
        self.cache[request] = work
        if not reason:
            self.active[request] = work
        await self.flush()

    async def flush(self):
        bridge = self.bridge
        # Work already finished before this tick takes priority over ordinary state traffic.
        for request, work in tuple(self.cache.items()):
            if work.needs_send:
                await bridge._publish("result", work.wire)
                work.needs_send = False
            if request not in self.active:
                continue
            if work.outcome and (work.task is None or work.task.done()):
                if work.observed is not None and work.outcome["status"] == "confirmed":
                    if work.observation_seq is None:
                        work.observation_seq = await bridge._send_state(
                            work.catalog, work.frame["id"], observed=work.observed,
                        )
                    if work.observation_seq is None:
                        return
                    work.outcome["obs"] = work.observation_seq
                wire = self._result(work.frame, **work.outcome)
                del self.active[request]
                work.wire, work.needs_send = wire, True
                await bridge._publish("result", wire)
                work.needs_send = False
            elif work.task is None:
                work.task = bridge.hass.async_create_background_task(self._execute(work), "Aura AQ command")
        if self.rotate and not self.active:
            bridge._reset()

    def observe(self, identifier, state):
        now = self.bridge.hass.loop.time()
        for work in self.active.values():
            if not work.observing or identifier != work.frame["id"] or now >= work.observe_until:
                continue
            value = work.target.value(state)
            if not value["a"]:
                work.outcome = {"status": "failed", "why": "unavailable"}
            elif matches_request(work.frame, value):
                work.observed = state
                work.outcome = {"status": "confirmed"}
            else:
                continue
            work.observing = False
            work.wake.set()

    async def _execute(self, work):
        bridge, frame = self.bridge, work.frame
        unsubscribe = None
        try:
            if (bridge.active is not work.catalog or bridge.staged or bridge.pending
                    or not bridge.verified.is_set()):
                work.outcome = {"status": "failed", "why": "target_changed"}
                return
            target, reason = self._target(frame, work.catalog)
            if reason or target != work.target:
                work.outcome = {"status": "failed", "why": "unavailable" if reason == "unavailable" else "target_changed"}
                return
            sample = clock_sample()
            if (bridge.hass.loop.time() >= work.deadline or not trusted_clock(work.catalog.clock_offset, sample)
                    or sample[0] >= frame["exp"]):
                work.outcome = {"status": "timeout"}
                return
            data = {"entity_id": target.entity_id}
            if "b" in frame:
                data["brightness"] = frame["b"]
            service = "turn_off" if frame["op"] == "turn_off" else "turn_on"
            @callback
            def reported(event):
                self.observe(frame["id"], event.data["new_state"])

            unsubscribe = async_track_state_report_event(bridge.hass, target.entity_id, reported)
            already_matched = matches_request(frame, target.value(bridge.hass.states.get(target.entity_id)))
            # Set this before dispatch so synchronous service-side events are observed.
            work.observing = True
            async with asyncio.timeout_at(work.observe_until):
                await bridge.hass.services.async_call(target.record["k"], service, data, blocking=True)
                if already_matched and work.observing:
                    current = bridge.hass.states.get(target.entity_id)
                    if matches_request(frame, target.value(current)):
                        self.observe(frame["id"], current)
                await work.wake.wait()
        except TimeoutError:
            if not work.outcome:
                work.outcome = ({"status": "timeout"} if bridge.hass.loop.time() >= work.observe_until
                                else {"status": "failed", "why": "service_error"})
        except Exception:
            work.outcome = {"status": "failed", "why": "service_error"}
        finally:
            work.observing = False
            if unsubscribe:
                unsubscribe()
