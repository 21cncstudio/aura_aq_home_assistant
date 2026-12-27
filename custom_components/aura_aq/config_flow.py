"""Connect a discovered or manually selected Hub using its display code."""

import asyncio
from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector
import voluptuous as vol

from . import pairing
from .bridge import Bridge, offer_verified_bridge
from .const import ALLOW_CONTROL, DOMAIN, HUB_ID, IMPORTS, MAX_IMPORTS
from .inventory import controllable, inventory
from .onboarding import (
    OnboardingError,
    broker_defaults,
    check_broker,
    connection_ready,
    inspect_hub,
    local_broker,
)
from .pairing import PIN, Pair, PairingError, provision
from .protocol import new_id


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
        try:
            if self._broker is None:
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
            if user_input is not None:
                self._broker.update(host=user_input["host"].strip().lower(), port=user_input["port"])
            host = self._broker["host"]
            if (not host or len(host.encode()) >= 128 or local_broker(host.rstrip("."))
                    or any(ch.isspace() or ch in "/\\#+[]" or ord(ch) < 33 or ord(ch) == 127 for ch in host)):
                raise OnboardingError("broker_address")
            await check_broker(self.hass, self._broker)
            await pairing.show_code(self.hass, self._host)
        except PairingError as error:
            return self.async_abort(reason=str(error))
        except OnboardingError as error:
            if str(error) not in {"broker_address", "broker_unreachable", "broker_mismatch"}:
                return self.async_abort(reason=str(error))
            schema = vol.Schema({
                vol.Required("host"): selector.TextSelector(),
                vol.Required("port"): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            })
            return self.async_show_form(
                step_id="broker", errors={"base": str(error)},
                data_schema=self.add_suggested_values_to_schema(
                    schema, {key: self._broker[key] for key in ("host", "port")},
                ),
            )
        self._pair_error = None
        return await self.async_step_pairing()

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
        offer_verified_bridge(self.hass, bridge)
        if self.source == config_entries.SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return self.async_update_reload_and_abort(entry, data_updates=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Aura AQ Hub", data=data, options={IMPORTS: {}})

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


class AuraOptionsFlow(config_entries.OptionsFlow):
    """Store registry IDs and opt-in controls without activating MQTT traffic."""

    async def async_step_init(self, user_input=None):
        eligible = inventory(self.hass, self.config_entry.data[HUB_ID])
        controls = {key for key, entity in eligible.items() if controllable(self.hass, entity)}
        saved = self.config_entry.options
        previous = saved.get(IMPORTS, {})
        errors = {}
        if user_input is not None:
            imports = user_input.get(IMPORTS, [])
            allow = user_input.get(ALLOW_CONTROL, [])
            if isinstance(imports, list) and len(imports) > MAX_IMPORTS:
                errors[IMPORTS] = "too_many_entities"
            elif not _valid_list(imports, eligible, MAX_IMPORTS):
                errors[IMPORTS] = "invalid_entities"
            if (
                not _valid_list(allow, controls, MAX_IMPORTS)
                or (IMPORTS not in errors and not set(allow) <= set(imports))
            ):
                errors[ALLOW_CONTROL] = "invalid_controls"
            if not errors:
                selected = {}
                for entity_id in imports:
                    registry_id = eligible[entity_id].id
                    existing = previous.get(registry_id)
                    selected[registry_id] = {
                        "bridge_id": existing["bridge_id"] if existing else new_id(),
                        ALLOW_CONTROL: entity_id in allow,
                    }
                return self.async_create_entry(title="", data={IMPORTS: selected})

        imported = [key for key, entity in eligible.items() if entity.id in previous]
        schema = vol.Schema({
            vol.Optional(IMPORTS, default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(multiple=True, include_entities=sorted(eligible))
            ),
            vol.Optional(ALLOW_CONTROL, default=[]): selector.EntitySelector(
                selector.EntitySelectorConfig(multiple=True, include_entities=sorted(controls))
            ),
        })
        suggestions = {
            IMPORTS: imported,
            ALLOW_CONTROL: [
                key for key in imported if key in controls and previous[eligible[key].id][ALLOW_CONTROL]
            ],
        }
        return self.async_show_form(
            step_id="init", errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or suggestions),
        )
