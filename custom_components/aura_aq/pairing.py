"""Screen code Security2 provisioning over Hub's bounded HTTP window."""

import asyncio
import base64
from contextlib import suppress
from dataclasses import dataclass, field
import hashlib
import json
import re
import secrets
from uuid import uuid4

import aiohttp
from cryptography.exceptions import InvalidTag
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ._security2 import Security2, SecurityError

PROTOCOL = "aura.ha.pairing.v2"
PORT = 18124
POLL_SECONDS = 5
PIN = re.compile(r"[0-9]{8}")
COOKIE = re.compile(r"session=[0-9]{1,10}")


class PairingError(Exception):
    """A translation key safe to show to the user."""


@dataclass(frozen=True)
class Pair:
    identifier: str
    key: bytes = field(repr=False)

    @classmethod
    def generate(cls):
        return cls(secrets.token_hex(16), secrets.token_bytes(32))

    @property
    def fingerprint(self):
        return hashlib.sha256(bytes.fromhex(self.identifier)).hexdigest()[:12]

    def entry_data(self):
        return {"pair": self.identifier, "pair_key": base64.b64encode(self.key).decode("ascii")}

    @classmethod
    def from_entry(cls, data):
        try:
            pair = data.get("pair")
            key = base64.b64decode(data["pair_key"], validate=True)
            if re.fullmatch(r"[0-9a-f]{32}", pair) and len(key) == 32:
                return cls(pair, key)
        except (KeyError, TypeError, ValueError):
            pass
        return None


def _authority(host):
    return f"[{host}]" if ":" in host else host


async def _read(response, limit):
    body = bytearray()
    async for chunk in response.content.iter_chunked(512):
        if len(body) + len(chunk) > limit:
            raise PairingError("pairing_response")
        body.extend(chunk)
    return bytes(body)


def _document(data):
    try:
        result = json.loads(data)
    except (ValueError, RecursionError):
        raise PairingError("pairing_response") from None
    if not isinstance(result, dict):
        raise PairingError("pairing_response")
    return result


async def read_status(hass, host, hub_id):
    """Read the public window and fingerprint, with Hub identity matching."""
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            f"http://{_authority(host)}/api/hub/ha/pairing", allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=5),
        ) as response:
            if response.status == 404:
                raise PairingError("pairing_unsupported")
            if response.status != 200:
                raise PairingError("pairing_unreachable")
            status = _document(await _read(response, 1024))
    except (aiohttp.ClientError, TimeoutError):
        raise PairingError("pairing_unreachable") from None
    if status.get("hub_id") != hub_id:
        raise PairingError("wrong_hub")
    if (status.get("protocol"), status.get("security"), status.get("security_patch"),
        status.get("port")) != (PROTOCOL, 2, 1, PORT):
        raise PairingError("pairing_unsupported")
    return status


async def show_code(hass, host):
    """Ask for a display-only code. No credentials travel on this route."""
    session = async_get_clientsession(hass)
    try:
        async with session.post(
            f"http://{_authority(host)}/api/hub/ha/pairing/show", allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=5),
        ) as response:
            result = _document(await _read(response, 512))
            if response.status == 409 and result.get("error") in ("first_run", "updating", "resetting"):
                raise PairingError(result["error"])
            if response.status != 200 or result.get("success") is not True:
                raise PairingError("pairing_busy")
    except (aiohttp.ClientError, TimeoutError):
        raise PairingError("pairing_unreachable") from None


class _Channel:
    def __init__(self, session, host):
        self._session = session
        self._base = f"http://{_authority(host)}:{PORT}/"
        self._cookie = None
        self.security = None
        self.usable = True

    async def post(self, endpoint, data, *, timeout=5):
        headers = {"Content-Type": "application/octet-stream"}
        if self._cookie:
            headers["Cookie"] = self._cookie
        # Never retry an exchange once the peer may have consumed its GCM nonce.
        self.usable = False
        try:
            async with self._session.post(
                self._base + endpoint, data=data, headers=headers, allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response:
                if response.status != 200:
                    code = "pairing_auth" if endpoint == "aura-ha-session" else "pairing_closed"
                    raise PairingError(code)
                if not self._cookie:
                    cookie = response.headers.get("Set-Cookie", "")
                    if not COOKIE.fullmatch(cookie):
                        raise PairingError("pairing_response")
                    self._cookie = cookie
                result = await _read(response, 2048)
        except (aiohttp.ClientError, TimeoutError):
            raise PairingError("pairing_interrupted") from None
        self.usable = True
        return result

    async def configure(self, message, *, timeout=5):
        body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode()
        if len(body) > 3072:
            raise PairingError("pairing_response")
        result = await self.post("aura-ha-config", self.security.encrypt(body), timeout=timeout)
        try:
            answer = _document(self.security.decrypt(result))
        except (InvalidTag, SecurityError):
            self.usable = False
            raise PairingError("pairing_interrupted") from None
        if answer == {"error": "pairing_closed"}:
            raise PairingError("pairing_closed")
        if set(answer) != {"status"} or answer["status"] not in (
            "awaiting_confirmation", "saving", "saved", "failed", "cancelled",
        ):
            raise PairingError("pairing_rejected")
        return answer["status"]


async def provision(hass, host, hub_id, code, broker, pair, progress):
    """Deliver one proposal and wait for the Hub to save it."""
    if not PIN.fullmatch(code):
        raise PairingError("pairing_code")
    progress("pair_connecting")
    status = await read_status(hass, host, hub_id)
    seconds = status.get("expires_in")
    if status.get("active") is not True or type(seconds) is not int or not 1 <= seconds <= 300:
        raise PairingError("pairing_closed")
    channel = _Channel(async_get_clientsession(hass), host)
    staged = False
    exchange = None
    try:
        async with asyncio.timeout(seconds):
            security = await hass.async_add_executor_job(Security2)
            challenge = await channel.post("aura-ha-session", security.hello())
            proof = await hass.async_add_executor_job(security.challenge, challenge, code)
            security.authenticate(await channel.post("aura-ha-session", proof))
            channel.security = security
            progress("pair_sending")
            exchange = asyncio.create_task(channel.configure({
                "op": "propose", "protocol": PROTOCOL, "hub_id": hub_id,
                "source_id": str(uuid4()), **pair.entry_data(), "mqtt": broker,
            }))
            answer = await asyncio.shield(exchange)
            exchange = None
            if answer != "awaiting_confirmation":
                raise PairingError("pairing_rejected")
            staged = True
            progress("pair_saving")
            # Check for a quick save even when the code has only a few seconds left.
            # One early poll, then five-second intervals keep us under 64 requests.
            delay = min(1, POLL_SECONDS)
            while answer in {"awaiting_confirmation", "saving"}:
                await asyncio.sleep(delay)
                delay = POLL_SECONDS
                exchange = asyncio.create_task(channel.configure({"op": "status"}))
                answer = await asyncio.shield(exchange)
                exchange = None
            if answer != "saved":
                raise PairingError("pairing_save_failed")
            progress("pair_saved")
    except SecurityError:
        raise PairingError("pairing_auth") from None
    except TimeoutError:
        if exchange:
            exchange.cancel()
            with suppress(asyncio.CancelledError, PairingError):
                await exchange
        raise PairingError("pairing_closed") from None
    except asyncio.CancelledError:
        if exchange:
            # A cancelled UI can race the proposal or a poll. Drain the
            # authenticated reply before advancing the GCM counter again.
            with suppress(PairingError, TimeoutError, SecurityError, InvalidTag):
                async with asyncio.timeout(2):
                    staged = await exchange == "awaiting_confirmation"
        if staged and channel.usable:
            with suppress(PairingError, SecurityError, InvalidTag):
                await channel.configure({"op": "cancel"}, timeout=2)
        raise
