"""Hand the Aura Map card the forecast layers that Aura Link publishes.

The layers cover the whole world, so the position of the home is not sent anywhere.
"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
import json
import logging
import time

from aiohttp import ClientError, ClientTimeout, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

LOGGER = logging.getLogger(__name__)
LINK = "https://link.aura-aq.com/api/demo/map"
TIMEOUT = ClientTimeout(total=25)
# New weather comes four times a day and new air data twice.
INDEX_SECONDS = 3600
RETRY_SECONDS = 120
WEATHER = ("rain", "heat", "wind")
AIR = {
    "air": ("pm25", "particulate_matter_2.5um"),
    "smoke": ("smoke", "black_carbon_aerosol_optical_depth_550nm"),
    "dust": ("dust", "dust_aerosol_optical_depth_550nm"),
}


class MapLayers:
    """Keep the current forecast run so that every screen in the house shares one download."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._index = None
        self._index_until = 0.0
        self._index_lock = asyncio.Lock()
        self._layers = {}
        self._downloads = asyncio.Semaphore(4)

    async def _get(self, path: str, params: dict | None = None) -> bytes:
        async with (
            self._downloads,
            async_get_clientsession(self._hass).get(LINK + path, params=params, timeout=TIMEOUT) as response,
        ):
            response.raise_for_status()
            return await response.read()

    async def index(self) -> dict | None:
        """Return what can be shown now, or the last answer while Link is away."""
        async with self._index_lock:
            if time.monotonic() < self._index_until:
                return self._index
            try:
                self._index = _short_index(json.loads(await self._get("")))
                complete = self._index["weather"]["run"] and self._index["air"]["run"]
                self._index_until = time.monotonic() + (INDEX_SECONDS if complete else RETRY_SECONDS)
            except (ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
                LOGGER.debug("Map index is unavailable: %s", type(error).__name__)
                self._index_until = time.monotonic() + RETRY_SECONDS
            return self._index

    async def layer(self, name: str, version: str, lead: int | None) -> bytes | None:
        """Return one weather picture, or all the hours of one air layer."""
        index = await self.index()
        if index is None or version != index["weather" if name in WEATHER else "air"]["run"]:
            return None
        for old in [key for key in self._layers if key[1] not in (index["weather"]["run"], index["air"]["run"])]:
            del self._layers[old]
        key = (name, version, lead)
        if key not in self._layers:
            self._layers[key] = self._hass.async_create_task(self._download(name, index, lead), eager_start=True)
        task = self._layers[key]
        try:
            return await asyncio.shield(task)
        except (ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
            LOGGER.debug("Map layer %s is unavailable: %s", name, type(error).__name__)
            # Link may already have a newer run and no longer give out this one.
            self._index_until = min(self._index_until, time.monotonic() + RETRY_SECONDS)
            if self._layers.get(key) is task:
                del self._layers[key]
            return None

    async def _download(self, name: str, index: dict, lead: int | None) -> bytes:
        if name in WEATHER:
            layer = "rainDetail" if name == "rain" and index["weather"]["rain_detail"] else name
            return await self._get("/gfs", {"run": index["weather"]["run"], "lead": str(lead), "layer": layer})
        kind, variable = AIR[name]
        air = index["air"]
        body = json.loads(await self._get("/cams", {"run": air["model_run"], "v": air["run"], "kind": kind}))
        values = {key.rpartition(":")[2]: value for key, value in body["values"].items()
                  if key.startswith(variable + ":")}
        return json.dumps(values).encode()


def _short_index(data: dict) -> dict:
    """Keep the few kilobytes the card needs out of the index of the whole Link map."""
    weather, air = data["gfs"], data["cams"]
    index = {"weather": {"run": None}, "air": {"run": None}}
    if weather["status"] == "ok":
        # Rain without the blur of the globe in Link. A run stored by an older Link does not have it.
        detail = weather.get("rainDetail") is True
        grids = {name: weather["encodings"][name] for name in WEATHER}
        if detail:
            grids["rain"] = weather["encodings"]["rainDetail"]
        index["weather"] = {
            "run": weather["run"],
            "rain": weather["hours"],
            "wind": weather["windAndHeatHours"],
            "heat": weather["windAndHeatHours"],
            "rain_detail": detail,
            "grids": {name: {key: grid[key] for key in ("width", "height", "north", "west", "step")}
                      for name, grid in grids.items()},
        }
    if air["status"] == "ok":
        run = air["forecastRun"]
        grids = {name: [] for name in AIR}
        for grid in air["grids"]:
            for name, (kind, variable) in AIR.items():
                if (grid["kind"], grid["variable"]) == (kind, variable):
                    grids[name].append({key: grid[key] for key in (
                        "validAt", "leadtimeHour", "width", "height", "south", "west", "degrees", "scale", "offset")})
        index["air"] = {"run": air["fetchedAt"], "model_run": f"{run['date']}T{run['time']}:00.000Z", "grids": grids}
    return index


class MapView(HomeAssistantView):
    """Serve the layers to signed-in Home Assistant screens."""

    url = "/api/aura_aq/map"
    extra_urls = ["/api/aura_aq/map/{name}"]
    name = "api:aura_aq:map"

    def __init__(self, hass: HomeAssistant) -> None:
        self._layers = MapLayers(hass)

    async def get(self, request: web.Request, name: str | None = None) -> web.Response:
        if name is None:
            index = await self._layers.index()
            return self.json(index) if index else self.json_message("Unavailable", HTTPStatus.BAD_GATEWAY)
        lead = request.query.get("lead", "")
        if name not in AIR and not (name in WEATHER and lead.isdecimal() and len(lead) < 3):
            return self.json_message("Unknown layer", HTTPStatus.NOT_FOUND)
        body = await self._layers.layer(name, request.query.get("run", ""), None if name in AIR else int(lead))
        if body is None:
            return self.json_message("Unavailable", HTTPStatus.BAD_GATEWAY)
        return web.Response(
            body=body, content_type="application/json" if name in AIR else "image/png",
            headers={"Cache-Control": "private, max-age=21600, immutable"},
        )
