"""The approved fleet firmware, served by the hub to its own satellites over plain HTTP on the home network.

A satellite fetches its firmware with the install_firmware action's link. From firmware.hey-auri.com
that's HTTPS, and TLS needs memory the satellite may not have: 1.1.0, with Bluetooth on all the time,
failed every HTTPS download ("esp-aes: Failed to allocate memory"), so it couldn't fetch its own fix.
Plain HTTP from the hub needs far less, and is faster.

So the hub downloads the file once from Hey Auri (HTTPS, the md5 from the fleet manifest checked), keeps
it in memory for the night's run, and serves it at its own local address. The satellite still refuses
any file not signed with one of Hey Auri's keys, so the plain link carries no risk; the file is public on
firmware.hey-auri.com anyway. Without a plain http local address (a hub with only https), the satellites
get the HTTPS link as before.

The view has no login (a satellite has none), and answers 404, never 401, for anything it doesn't serve.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

URL_PREFIX = "/api/hey_auri_client/satellite_firmware"
FILE_NAME = "firmware.ota.bin"
DOWNLOAD_TIMEOUT_SECONDS = 180
DATA_FILES = f"{DOMAIN}_satellite_files"
_VERSION = re.compile(r"^\d+(\.\d+){1,3}$")


class SatelliteFiles:
    """The fleet file of one version, in memory, and how often satellites fetched it."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._version: str | None = None
        self._data: bytes | None = None
        self._fetches = 0
        self._lock = asyncio.Lock()

    def local_base(self) -> str | None:
        """The hub's own plain-http address on the home network, or None."""
        try:
            base = get_url(self.hass, allow_external=False, allow_cloud=False, require_ssl=False, allow_ip=True,
                           prefer_external=False)
        except NoURLAvailableError:
            return None
        return base.rstrip("/") if base.startswith("http://") else None

    async def async_local_url(self, url: str, md5: str, version: str) -> str | None:
        """The local link to `version`'s file (downloaded and checked first), or None to use `url` itself."""
        if not _VERSION.match(version) or (base := self.local_base()) is None:
            return None
        async with self._lock:
            if self._version != version or self._data is None:
                data = await self._async_download(url, md5, version)
                if data is None:
                    return None
                self._version, self._data, self._fetches = version, data, 0
        return f"{base}{URL_PREFIX}/{version}/{FILE_NAME}"

    async def _async_download(self, url: str, md5: str, version: str) -> bytes | None:
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT_SECONDS):
                response = await async_get_clientsession(self.hass).get(url)
                response.raise_for_status()
                data = await response.read()
        except Exception as err:  # noqa: BLE001 (the satellites get the HTTPS link instead)
            _LOGGER.warning("Couldn't download firmware %s for the satellites: %s", version, err)
            return None
        if hashlib.md5(data).hexdigest() != md5.lower():  # noqa: S324 (the manifest's checksum, not security)
            _LOGGER.warning("Firmware %s downloaded for the satellites doesn't match its manifest's md5", version)
            return None
        return data

    def fetches(self) -> int:
        """How many times a satellite fetched the file since it was downloaded."""
        return self._fetches

    def release(self) -> None:
        """Done with the night's run: free the memory."""
        self._version, self._data, self._fetches = None, None, 0

    def serve(self, version: str) -> bytes | None:
        if version != self._version or self._data is None:
            return None
        self._fetches += 1
        return self._data


class SatelliteFirmwareView(HomeAssistantView):
    """GET /api/hey_auri_client/satellite_firmware/<version>/firmware.ota.bin, for the hub's satellites."""

    url = URL_PREFIX + "/{version}/" + FILE_NAME
    name = "api:hey_auri_client:satellite_firmware"
    requires_auth = False

    def __init__(self, files: SatelliteFiles) -> None:
        self.files = files

    async def get(self, request: web.Request, version: str) -> web.Response:
        data = self.files.serve(version)
        if data is None:
            return web.Response(status=404)
        _LOGGER.debug("Serving firmware %s to %s", version, request.remote)
        return web.Response(body=data, content_type="application/octet-stream")


def async_register_view(hass: HomeAssistant) -> SatelliteFiles:
    """Once per Home Assistant start (async_setup): the view outlives config entry reloads."""
    files: SatelliteFiles | None = hass.data.get(DATA_FILES)
    if files is None:
        files = SatelliteFiles(hass)
        hass.data[DATA_FILES] = files
        if hass.http is not None:
            hass.http.register_view(SatelliteFirmwareView(files))
    return files


def get_files(hass: HomeAssistant) -> SatelliteFiles | None:
    return hass.data.get(DATA_FILES)
