"""Connect a discovered or manually selected Hub using its display code."""

import asyncio
from collections import Counter

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er, selector
import voluptuous as vol

from . import pairing
from .bridge import Bridge, offer_verified_bridge
from .const import ALLOW_CONTROL, DOMAIN, HUB_ID, IMPORTS, MAX_IMPORTS, ROOMS
from .inventory import controllable, hub_devices, inventory
from .onboarding import (
    OnboardingError,
    broker_defaults,
    check_broker,
    connection_ready,
    inspect_hub,
    local_broker,
    valid_login,
)
from .pairing import PIN, Pair, PairingError, provision
from .projection import shown
from .protocol import new_id
from .rooms import MAX_ROOMS, alike, hub_names, room_icon

MAX_CHECKBOXES = 30
SEPARATE = "keep_separate"
MQTT_USER_URL = "https://github.com/21cncstudio/aura_aq_home_assistant#give-the-hub-its-own-mqtt-user"


class AuraConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Keep the selected Hub through MQTT setup and address corrections."""

    VERSION = 1

    def __init__(self):
        self._hub_id = None
        self._host = None
        self._broker = None
        self._pair = None
        self._pair_task = None
        self._verified_bridge = None
        self._pair_error = None
        self._pair_action = "pair_connecting"
        self._known_areas = None

    async def _set_identity(self, identity):
        self._hub_id, self._host = identity
        await self.async_set_unique_id(self._hub_id)
        self._abort_if_unique_id_configured()

    async def _continue(self):
        if connection_ready(self.hass):
            if self._hub_id is None:
                return await self.async_step_find_hub()
            return await self.async_step_broker()
        return self.async_show_form(step_id="check_connection", data_schema=vol.Schema({}))

    async def async_step_user(self, user_input=None):
        return await self._continue()

    async def async_step_check_connection(self, user_input=None):
        return await self._continue()

    async def async_step_zeroconf(self, discovery_info):
        if discovery_info.port != 80:
            return self.async_abort(reason="not_a_hub")
        try:
            identity = await inspect_hub(self.hass, discovery_info.host)
        except OnboardingError as error:
            reason = "cannot_connect" if str(error) == "cannot_connect" else "not_a_hub"
            return self.async_abort(reason=reason)
        await self._set_identity(identity)
        self.context["title_placeholders"] = {"name": "Aura AQ Hub"}
        # Discovery only registers the flow. Core calls the step when Add opens it.
        return self.async_show_form(step_id="hub_found", data_schema=vol.Schema({}))

    async def async_step_hub_found(self, user_input=None):
        return await self._continue()

    async def async_step_find_hub(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                identity = await inspect_hub(self.hass, user_input[CONF_HOST])
            except OnboardingError as error:
                errors[CONF_HOST] = str(error)
            else:
                await self._set_identity(identity)
                return await self._continue()
        return self.async_show_form(
            step_id="find_hub", errors=errors,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_HOST): selector.TextSelector()}), user_input,
            ),
        )

    async def async_step_reconfigure(self, user_input=None):
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            try:
                hub_id, host = await inspect_hub(self.hass, user_input[CONF_HOST])
                if hub_id != entry.data[HUB_ID]:
                    raise OnboardingError("wrong_hub")
            except OnboardingError as error:
                errors[CONF_HOST] = str(error)
            else:
                self._hub_id, self._host = hub_id, host
                await self.async_set_unique_id(hub_id)
                self._abort_if_unique_id_mismatch()
                return await self._continue()
        return self.async_show_form(
            step_id="reconfigure", errors=errors,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_HOST): selector.TextSelector()}),
                user_input or {CONF_HOST: entry.data[CONF_HOST]},
            ),
        )

    async def async_step_broker(self, user_input=None):
        """Ask for the Hub's own MQTT login and check it before the Hub shows a code."""
        if self._broker is None:
            try:
                status = await pairing.read_status(self.hass, self._host, self._hub_id)
                if status.get("show_code") is not True:
                    return self.async_abort(reason="pairing_unsupported")
                if self.source == config_entries.SOURCE_RECONFIGURE:
                    entry = self._get_reconfigure_entry()
                    pair = Pair.from_entry(entry.data)
                    # A new address alone must not replace the pair that owns the Hub's rooms.
                    if (self._host != entry.data[CONF_HOST] and pair and status.get("paired") is True
                            and status.get("fingerprint") == pair.fingerprint and status.get("active") is False):
                        return self.async_update_and_abort(entry, data_updates={CONF_HOST: self._host})
                self._broker = await broker_defaults(self.hass, self._host)
            except (PairingError, OnboardingError) as error:
                return self.async_abort(reason=str(error))
        errors = {}
        if user_input is not None:
            self._broker.update(user_input, host=user_input[CONF_HOST].strip().lower())
            host = self._broker[CONF_HOST]
            try:
                if not valid_login(self._broker[CONF_USERNAME], self._broker[CONF_PASSWORD]):
                    raise OnboardingError("broker_credentials")
                if (not host or len(host.encode()) >= 128 or local_broker(host.rstrip("."))
                        or any(ch.isspace() or ch in "/\\#+[]" or ord(ch) < 33 or ord(ch) == 127 for ch in host)):
                    raise OnboardingError("broker_address")
                await check_broker(self.hass, self._broker)
                await pairing.show_code(self.hass, self._host)
            except PairingError as error:
                return self.async_abort(reason=str(error))
            except OnboardingError as error:
                errors["base"] = str(error)
            else:
                self._pair_error = None
                return await self.async_step_pairing()
        return self.async_show_form(
            step_id="broker", errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Required(CONF_USERNAME): selector.TextSelector(),
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD),
                ),
                vol.Required(CONF_HOST): selector.TextSelector(),
                vol.Required(CONF_PORT): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            }), user_input or {key: self._broker[key] for key in (CONF_HOST, CONF_PORT)}),
            description_placeholders={"mqtt_user_url": MQTT_USER_URL},
        )

    async def async_step_pairing(self, user_input=None):
        if self._broker is None:
            return await self.async_step_broker()
        errors = {"base": self._pair_error} if self._pair_error else {}
        if user_input is not None:
            code = user_input.get("code", "")
            if not PIN.fullmatch(code):
                errors = {"code": "pairing_code"}
            else:
                self._pair_error = None
                self._pair = Pair.generate()
                self._pair_action = "pair_connecting"
                self._pair_task = self.hass.async_create_task(self._run_pairing(code), eager_start=False)
                return await self.async_step_pairing_progress()
        return self.async_show_form(
            step_id="pairing", errors=errors,
            data_schema=vol.Schema({
                vol.Required("code"): selector.TextSelector(selector.TextSelectorConfig(type="password")),
            }),
            description_placeholders={CONF_HOST: self._host},
        )

    def _progress(self, action):
        self._pair_action = action
        self.async_notify_flow_changed()
        self.async_update_progress({
            "pair_connecting": 0.1, "pair_sending": 0.25,
            "pair_saving": 0.6, "pair_saved": 0.75, "pair_verifying": 0.85,
        }[action])

    async def _run_pairing(self, code):
        bridge = Bridge(self.hass, self._pair, self._host, self._hub_id)
        verified = False
        # Again after a wrong code: the owner may have added areas since.
        self._known_areas = [area.id for area in ar.async_get(self.hass).async_list_areas()]
        try:
            await bridge.start()
            await provision(self.hass, self._host, self._hub_id, code, self._broker, self._pair, self._progress)
            self._progress("pair_verifying")
            async with asyncio.timeout(300):
                await bridge.verified.wait()
            verified = True
            self._verified_bridge = bridge
        except PairingError as error:
            self._pair_error = str(error)
        except (HomeAssistantError, TimeoutError):
            self._pair_error = "pairing_verify"
        finally:
            if not verified:
                await bridge.close()

    async def async_step_pairing_progress(self, user_input=None):
        if not self._pair_task.done():
            return self.async_show_progress(
                step_id="pairing_progress", progress_action=self._pair_action, progress_task=self._pair_task,
            )
        self._pair_task.result()
        self._pair_task = None
        if self._pair_error and self._pair_error != "pairing_auth":
            return self.async_show_progress_done(next_step_id="pairing_failed")
        return self.async_show_progress_done(next_step_id="pairing" if self._pair_error else "pairing_complete")

    async def async_step_pairing_failed(self, user_input=None):
        return self.async_abort(reason=self._pair_error)

    async def async_step_pairing_complete(self, user_input=None):
        data = {HUB_ID: self._hub_id, CONF_HOST: self._host, **self._pair.entry_data()}
        self._pair = self._broker = None
        bridge, self._verified_bridge = self._verified_bridge, None
        if bridge is None or bridge.revoked:
            return self.async_abort(reason="pairing_verify")
        bridge.known_areas = self._known_areas
        offer_verified_bridge(self.hass, bridge)
        if self.source == config_entries.SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return self.async_update_reload_and_abort(entry, data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Aura AQ Hub", data=data, options={IMPORTS: {}})

    async def async_on_create_entry(self, result):
        """Go on to the rooms and devices in the same window."""
        flow = await self.hass.config_entries.options.async_init(result["result"].entry_id)
        if flow["type"] in (FlowResultType.FORM, FlowResultType.MENU):
            result["next_flow"] = (config_entries.FlowType.OPTIONS_FLOW, flow["flow_id"])
        return result

    @callback
    def async_remove(self):
        if self._verified_bridge:
            self.hass.async_create_background_task(self._verified_bridge.close(), "Close Aura AQ pairing")
            self._verified_bridge = None
        self._broker = self._pair = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return AuraOptionsFlow()


def _valid_list(values, allowed, maximum):
    return (
        isinstance(values, list) and len(values) <= maximum
        and all(isinstance(value, str) and value in allowed for value in values)
        and len(set(values)) == len(values)
    )


def _count(number, word):
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _checkboxes(options):
    return selector.SelectSelector(selector.SelectSelectorConfig(
        options=options, multiple=True, mode=selector.SelectSelectorMode.LIST,
    ))


class AuraOptionsFlow(config_entries.OptionsFlow):
    """Bring rooms to the Hub, then store registry IDs and opt-in controls."""

    def __init__(self):
        self._known_areas = None  # Until the rooms and devices are chosen after pairing.
        self._hub_rooms = None  # Without an answer the steps about rooms are skipped.
        self._matched = {}  # Hub room names, as they were during pairing, to area IDs.
        self._extra = {}
        self._imports = []

    async def async_step_init(self, user_input=None):
        # The window after pairing starts a flow of its own, so the bridge keeps the list.
        bridge = getattr(self.config_entry, "runtime_data", None)
        self._known_areas = getattr(bridge, "known_areas", None)
        await self._exchange(wait=3)
        if self._hub_rooms is None and not (bridge and bridge.connected and bridge.epoch):
            return self.async_abort(reason="hub_offline")
        return await self.async_step_match_rooms()

    async def _exchange(self, rooms=(), **kwargs):
        """Keep the Hub's room names and return whether it has these rooms now."""
        bridge = getattr(self.config_entry, "runtime_data", None)
        reply = await bridge.exchange_rooms(rooms, **kwargs) if bridge else None
        if reply is None:
            return False
        status, self._hub_rooms = reply
        names = {name.casefold() for name in self._hub_rooms}
        return status == "saved" and all(room["n"].casefold() in names for room in rooms)

    def _added(self):
        """Return areas that only the Hub's devices added during pairing, and those devices."""
        if self._known_areas is None:
            return {}
        devices, entities = dr.async_get(self.hass), er.async_get(self.hass)
        own = hub_devices(list(devices.devices), self.config_entry.data[HUB_ID])
        added = {}
        for area in ar.async_get(self.hass).async_list_areas():
            if area.id in self._known_areas or area.aliases or area.floor_id or area.icon or area.labels or area.picture:
                continue  # It was here before, or someone set it up.
            inside = dr.async_entries_for_area(devices, area.id)
            if inside and all(device.id in own for device in inside) and not er.async_entries_for_area(entities, area.id):
                added[area.id] = sorted(device.id for device in inside)
        return added

    def _names(self):
        """Return the names of this home's own areas on the Hub."""
        added = self._added()
        return hub_names(area for area in ar.async_get(self.hass).async_list_areas() if area.id not in added)

    def _new_areas(self):
        rooms = {name.casefold() for name in self._hub_rooms or ()}
        areas = ar.async_get(self.hass)
        names = self._names()
        return {area.id: area for area in areas.async_list_areas()
                if area.id in names and names[area.id].casefold() not in rooms}

    def _free(self):
        return MAX_ROOMS - len(self._hub_rooms or ())

    def _extra_areas(self):
        """Return the added areas of rooms that have another area here."""
        areas, added = ar.async_get(self.hass), self._added()
        extra = {}
        for room, area_id in self._matched.items():
            copy = areas.async_get_area_by_name(room)
            if copy and copy.id in added and areas.async_get_area(area_id):
                extra[copy.id] = area_id, added[copy.id]
        return extra

    async def async_step_extra_areas(self, user_input=None):
        """Name the areas to delete and the devices to move, and let the owner decide."""
        areas, devices = ar.async_get(self.hass), dr.async_get(self.hass)
        self._extra = self._extra_areas()
        if not self._extra:
            return await self.async_step_rooms()
        lines = []
        for extra_id, (area_id, inside) in self._extra.items():
            names = sorted(device.name_by_user or device.name or device.id for device in map(devices.async_get, inside))
            lines.append(f"- **{areas.async_get_area(extra_id).name}** → **{areas.async_get_area(area_id).name}**: "
                         f"{', '.join(names)}")
        return self.async_show_menu(
            step_id="extra_areas", menu_options=["merge_areas", "rooms"],
            description_placeholders={"areas": "\n".join(lines)},
        )

    async def async_step_merge_areas(self, user_input=None):
        """Move exactly what the owner saw, then delete the areas this leaves empty."""
        if self._extra != self._extra_areas():
            return await self.async_step_extra_areas()
        for extra_id, (area_id, inside) in self._extra.items():
            for device_id in inside:
                dr.async_get(self.hass).async_update_device(device_id, area_id=area_id)
            ar.async_get(self.hass).async_delete(extra_id)
        return await self.async_step_rooms()

    async def async_step_match_rooms(self, user_input=None):
        """Give a room the same name on both sides."""
        errors = {}
        if user_input is not None:
            chosen = {room: area_id for room, area_id in user_input.items() if area_id != SEPARATE}
            if len(set(chosen.values())) < len(chosen):
                errors["base"] = "same_room_twice"
            for room, area_id in () if errors else chosen.items():
                name = self._names().get(area_id)
                if name is None or not await self._exchange([{"n": name, "o": room}]):
                    errors["base"] = "rooms_not_saved"
                    break
                self._matched[room] = area_id
            if not errors:
                return await self.async_step_extra_areas()
        names, new = self._names(), self._new_areas()
        areas = {name.casefold(): key for key, name in names.items()}
        unmatched = []
        for name in self._hub_rooms or ():
            area_id = areas.get(name.casefold())
            # The Hub may have both Hall and HALL: the exact name wins.
            if area_id and (names[area_id] == name or names[area_id] not in self._hub_rooms):
                self._matched.setdefault(name, area_id)
            else:
                unmatched.append(name)
        if not unmatched or not new:
            return await self.async_step_extra_areas()
        options = [{"value": SEPARATE, "label": "Keep separate"},
                   *({"value": area.id, "label": area.name} for area in new.values())]
        guesses = {}
        for name in unmatched:
            guess = next((a.id for a in new.values() if alike(name, a.name) and a.id not in guesses.values()), None)
            guesses[name] = guess or SEPARATE
        same = [name for name in self._hub_rooms if name not in unmatched]
        return self.async_show_form(
            step_id="match_rooms", errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Optional(name, default=SEPARATE): selector.SelectSelector(selector.SelectSelectorConfig(
                    options=options, mode=selector.SelectSelectorMode.DROPDOWN, translation_key="hub_room",
                )) for name in unmatched
            }), {**guesses, **{k: v for k, v in (user_input or {}).items() if k in guesses}}),
            description_placeholders={
                "same": f"Already the same in both places: {', '.join(same)}." if same else "",
            },
        )

    async def async_step_rooms(self, user_input=None):
        """Add areas to the Hub while it has space."""
        areas, names = self._new_areas(), self._names()
        errors = {}
        if self._hub_rooms is None or not areas or self._free() < 1:
            return await self.async_step_devices()
        if user_input is not None:
            picked = [area_id for area_id in user_input[ROOMS] if area_id in areas]
            if len(picked) <= self._free():
                if not picked or await self._exchange(
                    [{"n": names[area_id], "i": room_icon(areas[area_id])} for area_id in picked]
                ):
                    return await self.async_step_devices()
                # The Hub may have got rooms of its own meanwhile.
                areas = self._new_areas()
                picked = [area_id for area_id in picked if area_id in areas]
                errors["base"] = "rooms_not_saved"
            if len(picked) > self._free():
                errors = {ROOMS: "too_many_rooms"}
            user_input = {ROOMS: picked}
        free = self._free()
        devices = {}
        for entity in self._offered().values():
            devices.setdefault(self._area_id(entity), set()).add(entity.device_id or entity.id)
        # A new Hub starts with the rooms that have something in them.
        likely = [] if self._hub_rooms else sorted(areas, key=lambda area_id: area_id not in devices)[:free]
        return self.async_show_form(
            step_id="rooms", errors=errors,
            data_schema=self.add_suggested_values_to_schema(vol.Schema({
                vol.Optional(ROOMS, default=[]): _checkboxes([{
                    "value": area_id, "label": " · ".join(
                        (area.name, *([_count(len(devices[area_id]), "device")] if area_id in devices else ()))
                    ),
                } for area_id, area in areas.items()]),
            }), user_input or {ROOMS: likely}),
            description_placeholders={"free": str(free)},
        )

    def _offered(self):
        """Return what makes sense on the Hub and everything that is already there."""
        previous = self.config_entry.options.get(IMPORTS, {})
        devices = dr.async_get(self.hass)

        def useful(entity):
            device = devices.async_get(entity.device_id) if entity.device_id else None
            # Services such as Sun and Backup are not in any room.
            service = device and device.entry_type is dr.DeviceEntryType.SERVICE and not self._area_id(entity)
            return not (entity.entity_category or entity.hidden_by or service) and shown(self.hass, entity)

        return {key: entity for key, entity in inventory(self.hass, self.config_entry.data[HUB_ID]).items()
                if entity.id in previous or useful(entity)}

    def _area_id(self, entity):
        device = dr.async_get(self.hass).async_get(entity.device_id) if entity.device_id else None
        return entity.area_id or (device.area_id if device else None)

    def _labels(self, entities):
        """Name each device with its room, like the Hub does."""
        areas = ar.async_get(self.hass)
        options = []
        for entity_id, entity in entities.items():
            state = self.hass.states.get(entity_id)
            area_id = self._area_id(entity)
            area = areas.async_get_area(area_id) if area_id else None
            name = state.name if state else entity.name or entity.original_name or entity_id
            options.append(((area.name if area else "~", name, entity_id), {
                "value": entity_id, "label": f"{name} · {area.name}" if area else name,
            }))
        seen = Counter(option["label"] for _, option in options)
        for _, option in options:
            if seen[option["label"]] > 1:
                option["label"] += f" · {option['value']}"
        return _checkboxes([option for _, option in sorted(options, key=lambda item: item[0])])

    async def async_step_devices(self, user_input=None):
        """Choose what the Hub shows."""
        eligible = self._offered()
        previous = self.config_entry.options.get(IMPORTS, {})
        imported = [key for key, entity in eligible.items() if entity.id in previous]
        errors = {}
        if user_input is not None:
            imports = user_input.get(IMPORTS, [])
            if isinstance(imports, list) and len(imports) > MAX_IMPORTS:
                errors[IMPORTS] = "too_many_entities"
            elif not _valid_list(imports, eligible, MAX_IMPORTS):
                errors[IMPORTS] = "invalid_entities"
            else:
                self._imports = imports
                return await self.async_step_controls()
        if self._hub_rooms is not None:
            # Devices of other rooms would have no place on the Hub.
            elsewhere = self._new_areas()
            eligible = {key: entity for key, entity in eligible.items()
                        if key in imported or self._area_id(entity) not in elsewhere}
        if not eligible:
            return self._save(previous)
        chooser = self._labels(eligible) if len(eligible) <= MAX_CHECKBOXES else selector.EntitySelector(
            selector.EntitySelectorConfig(multiple=True, include_entities=sorted(eligible))
        )
        return self.async_show_form(
            step_id="devices", errors=errors,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(IMPORTS, default=[]): chooser}), user_input or {IMPORTS: imported},
            ),
        )

    def _save(self, imports):
        """Finish, and from now on treat every area here as the owner's."""
        if bridge := getattr(self.config_entry, "runtime_data", None):
            bridge.known_areas = None
        return self.async_create_entry(title="", data={IMPORTS: imports})

    async def async_step_controls(self, user_input=None):
        """Choose what the Hub may switch, then save."""
        eligible = inventory(self.hass, self.config_entry.data[HUB_ID])
        previous = self.config_entry.options.get(IMPORTS, {})
        selected = {key: eligible[key] for key in self._imports if key in eligible}
        controls = {key: entity for key, entity in selected.items() if controllable(self.hass, entity)}
        errors = {}
        if user_input is not None or not controls:
            allow = (user_input or {}).get(ALLOW_CONTROL, [])
            if _valid_list(allow, controls, MAX_IMPORTS):
                return self._save({
                    entity.id: {
                        "bridge_id": previous[entity.id]["bridge_id"] if entity.id in previous else new_id(),
                        ALLOW_CONTROL: key in allow,
                    } for key, entity in selected.items()
                })
            errors[ALLOW_CONTROL] = "invalid_controls"
        # A plug can feed a fridge, so only lights start ticked.
        likely = [key for key, entity in controls.items() if (
            previous[entity.id][ALLOW_CONTROL] if entity.id in previous else entity.domain == "light"
        )]
        return self.async_show_form(
            step_id="controls", errors=errors,
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Optional(ALLOW_CONTROL, default=[]): self._labels(controls)}),
                user_input or {ALLOW_CONTROL: likely},
            ),
        )
