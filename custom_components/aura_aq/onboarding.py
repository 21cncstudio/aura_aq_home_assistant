"""Native MQTT setup and a bounded read-only Hub identity probe."""

import asyncio
import ipaddress
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event

import aiohttp
from homeassistant.components import mqtt, network
from homeassistant.components.mqtt.client import MqttClientSetup
from homeassistant.components.mqtt.const import CONF_BROKER, CONF_CERTIFICATE
from homeassistant.const import CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.hassio import is_hassio

from .const import HUB_ID
from .protocol import new_id

BROKER_CHECK_TIMEOUT = 10
MAX_RESPONSE_BYTES = 65_536
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
HUB_IDENTIFIER = re.compile(r"[a-z0-9_-]{1,64}")


class OnboardingError(Exception):
    """A translation key without response content."""


def connection_ready(hass):
    """Check that the native MQTT integration actually has a connection."""
    return mqtt.mqtt_config_entry_enabled(hass) and mqtt.is_connected(hass)


def local_broker(host):
    """Names that only work inside Home Assistant or on its own host."""
    if host in {"core-mosquitto", "core-mosquitto.local.hass.io", "localhost", "localhost.localdomain"}:
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


async def _mosquitto_port(hass, port):
    if is_hassio(hass):
        from aiohasupervisor.exceptions import SupervisorError
        from homeassistant.components.hassio import get_supervisor_client

        try:
            info = await get_supervisor_client(hass).addons.addon_info("core_mosquitto")
            return (info.network or {}).get(f"{port}/tcp") or 1883
        except (SupervisorError, HomeAssistantError, OSError, TimeoutError):
            pass
    return 1883


def _valid_field(value, size):
    return (isinstance(value, str) and 0 < len(value.encode()) < size
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value))


async def broker_defaults(hass, hub):
    """Use the same loaded settings and option overrides as Core's MQTT client."""
    entries = hass.config_entries.async_loaded_entries("mqtt")
    if not entries:
        raise OnboardingError("connection_not_ready")
    settings = entries[0].data | entries[0].options
    if settings.get("transport", "tcp") != "tcp":
        raise OnboardingError("broker_websocket")
    if settings.get("client_cert") or settings.get("client_key"):
        raise OnboardingError("broker_client_cert")
    ca = (settings.get(CONF_CERTIFICATE) or "").strip()
    if settings.get("tls_insecure") or (ca and (
        not ca.isascii() or len(ca) > 2048 or not ca.startswith("-----BEGIN CERTIFICATE-----")
        or not ca.endswith("-----END CERTIFICATE-----")
    )):
        raise OnboardingError("broker_ca")
    username, password = settings.get(CONF_USERNAME), settings.get(CONF_PASSWORD)
    prefix = settings.get("discovery_prefix", "homeassistant")
    if not _valid_field(username, 96) or not _valid_field(password, 128):
        raise OnboardingError("broker_credentials")
    if not _valid_field(prefix, 64) or "#" in prefix or "+" in prefix:
        raise OnboardingError("broker_prefix")
    host = settings[CONF_BROKER].lower().rstrip(".")
    port = settings.get(CONF_PORT, 1883)
    if local_broker(host):
        if host.startswith("core-mosquitto"):
            port = await _mosquitto_port(hass, port)
        try:
            if hub.endswith(".local"):
                addresses = await asyncio.get_running_loop().getaddrinfo(hub, 80)
                hub = addresses[0][4][0]
            host = await network.async_get_source_ip(hass, target_ip=hub)
        except (OSError, HomeAssistantError):
            host = ""
    broker = {"host": host, "port": port, "username": username, "password": password,
              "tls": bool(ca), "discovery_prefix": prefix}
    if ca:
        broker["ca"] = ca
    return broker


def _publish_probe(broker, topic, payload):
    config = {
        CONF_BROKER: broker["host"], CONF_PORT: broker["port"],
        CONF_USERNAME: broker["username"], CONF_PASSWORD: broker["password"],
    }
    with TemporaryDirectory(prefix="aura-aq-ca-") as directory:
        if broker["tls"]:
            certificate = Path(directory) / "broker.pem"
            certificate.write_text(broker["ca"], encoding="ascii")
            config[CONF_CERTIFICATE] = str(certificate)
        setup = MqttClientSetup(config)
        setup.setup()
        client = setup.client
        finished = Event()
        logged_in = False
        denied = False

        def on_connect(client, _userdata, _flags, reason, _properties):
            nonlocal logged_in, denied
            denied = reason.value in (134, 135)  # Bad credentials or not authorized.
            logged_in = not reason.is_failure
            if not logged_in or client.publish(topic, payload, qos=1).rc:
                finished.set()

        def on_publish(_client, _userdata, _mid, _reason, _properties):
            finished.set()

        client.on_connect = on_connect
        client.on_publish = on_publish
        client.connect_timeout = 4
        client.connect_async(broker["host"], broker["port"])
        client.loop_start()
        try:
            finished.wait(5)
        finally:
            client.disconnect()
            client.loop_stop()
        if denied:
            raise OnboardingError("broker_login")
        return logged_in


async def check_broker(hass, broker):
    """Verify delivery from the proposed account to HA's running MQTT client."""
    topic = f"aura-ha/v1/{new_id()}/to-ha/probe"
    payload = new_id().encode("ascii")
    subscribed, received = asyncio.Event(), asyncio.Event()

    @callback
    def receive(message):
        if not message.retain and message.payload == payload:
            received.set()

    remove = stop_watch = None
    error = "broker_unreachable"
    try:
        async with asyncio.timeout(BROKER_CHECK_TIMEOUT):
            remove = await mqtt.async_subscribe(hass, topic, receive, qos=1, encoding=None)
            stop_watch = mqtt.async_on_subscribe_done(hass, topic, 1, subscribed.set)
            await subscribed.wait()
            error = "broker_unreachable"
            if await hass.async_add_executor_job(_publish_probe, broker, topic, payload):
                error = "broker_mismatch"
                await received.wait()
                return
    except (HomeAssistantError, OSError, TimeoutError, ValueError):
        pass
    finally:
        if stop_watch:
            stop_watch()
        if remove:
            remove()
    raise OnboardingError(error)


def normalize_host(value):
    """Accept a LAN IP or mDNS hostname for the fixed HTTP endpoint."""
    if not isinstance(value, str):
        raise OnboardingError("invalid_host")
    host = value.strip().lower().removesuffix(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if "%" in host:
        raise OnboardingError("invalid_host")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if (
            len(host) > 253 or not host.endswith(".local")
            or not all(HOST_LABEL.fullmatch(label) for label in host.split("."))
        ):
            raise OnboardingError("invalid_host") from None
    else:
        if (
            not address.is_private or address.is_loopback or address.is_unspecified
            or address.is_multicast or address.is_link_local or address.is_reserved
        ):
            raise OnboardingError("invalid_host")
        host = str(address)
    return host


async def inspect_hub(hass, value):
    """Read public product and ID fields. This probe supplies no pairing proof."""
    host = normalize_host(value)
    authority = f"[{host}]" if ":" in host else host
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            f"http://{authority}/api/hub/status", allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=5),
        ) as response:
            if response.status != 200:
                raise OnboardingError("cannot_connect")
            body = bytearray()
            async for chunk in response.content.iter_chunked(4096):
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise OnboardingError("not_a_hub")
                body.extend(chunk)
            document = json.loads(body.decode("utf-8"))
    except (aiohttp.ClientError, TimeoutError):
        raise OnboardingError("cannot_connect") from None
    except (ValueError, RecursionError):
        raise OnboardingError("not_a_hub") from None
    if not isinstance(document, dict):
        raise OnboardingError("not_a_hub")
    hub_id = document.get(HUB_ID)
    firmware = document.get("firmware")
    if (
        document.get("success") is not True or not isinstance(hub_id, str)
        or not HUB_IDENTIFIER.fullmatch(hub_id) or not isinstance(firmware, dict)
        or firmware.get("product") != "Aura AQ Hub"
    ):
        raise OnboardingError("not_a_hub")
    return hub_id, host
