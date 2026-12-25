"""Satellite firmware updates on hubs Auri set up: the version a manager approved, at night, one satellite at a time.

Satellites that Hey Auri set up run firmware that downloads its own updates (AuriESPAssets
auri-remote-updates.yaml): each has an "Auri firmware" update entity (ESPHome's http_request update),
fed by the satellite's private manifest on firmware.hey-auri.com, and installs only firmware signed by
Hey Auri. The nightly update check (updates.py) gets the approved version with the client's own
(`satellite_firmware: {version}` in POST /hub/update) and hands it here first.

For each satellite, in turn:
- already on the approved version: nothing to do;
- it's offline (unplugged, or off the Wi-Fi): left for the next night, however long that takes; one
  offline for 7 days is reported (satellites_offline) so staff notice a satellite that's gone;
- its update entity doesn't offer that version yet: ask it to check (the satellite reads its manifest);
  still not offered (the firmware wasn't published for it) counts as a failed night;
- it's in a conversation, ringing, or an alarm rings within 15 minutes: left for a later night;
- otherwise install, and wait for it to come back on the new version (it restarts by itself; Home
  Assistant doesn't restart). Not back on it in 10 minutes counts as a failed night.

A satellite stops being tried after 3 failed nights for a version (online but not offered it, or an install
that didn't come back on it; offline nights don't count), and Auri staff see it on their Hubs to
check list (the security summary's firmware_status). A satellite Hey Auri set up without the "Auri
firmware" entity (its firmware updates only by USB, as satellites flashed before this did) is reported as
no_entity.

Only satellites Hey Auri set up count: those with the "Auri firmware" entity, and those flashed from the
staff page (ESPHome name `auri-voice-<id>`) that still update only by USB. Other ESPHome satellites (an
ESP32-S3 Box, the household's own builds) are left alone: they never get Hey Auri's firmware, so they'd
keep the hub on Hubs to check for good. The device model can't tell them apart: a Voice PE on the
USB-only Auri firmware reports the same board (esp32-s3-devkitc-1) as other ESP32-S3 satellites.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# The update entity in AuriESPAssets auri-remote-updates.yaml (`name: Auri firmware`).
FIRMWARE_ENTITY_NAME = "Auri firmware"
FIRMWARE_ENTITY_SUFFIX = "auri_firmware"
RING_SWITCH_NAME = "Timer Ringing"
# The ESPHome name the staff page gives a satellite (AuriPortal StaffSatellites: `name: auri-voice-${id}`),
# kept by Home Assistant's ESPHome entry as `device_name`.
SATELLITE_NAME_PREFIX = "auri-voice-"
FAILED_NIGHTS_BEFORE_GIVING_UP = 3
# A satellite offline this long is reported (satellites_offline): staff look into it.
OFFLINE_REPORTED_AFTER = timedelta(days=7)
# How long a satellite gets to read its manifest after being asked to check.
CHECK_TIMEOUT = timedelta(seconds=60)
# Download, install and restart: about a minute on a home connection.
INSTALL_TIMEOUT = timedelta(minutes=10)
BUSY_SATELLITE_STATES = frozenset({"listening", "processing", "responding"})
_UNAVAILABLE = frozenset({"unavailable", "unknown"})
_STORAGE_VERSION = 1
_STORAGE_KEY = f"{DOMAIN}_satellite_firmware"


@dataclass(frozen=True)
class SatelliteUpdate:
    """A satellite (an ESPHome device with an Assist satellite) and its Auri firmware entity, if it has one."""

    device_id: str
    satellite_entity_id: str
    update_entity_id: str | None
    ring_entity_id: str | None


def _is_firmware_entity(entry: er.RegistryEntry) -> bool:
    return entry.domain == "update" and entry.platform == "esphome" and (
        (entry.original_name or entry.name) == FIRMWARE_ENTITY_NAME
        or str(entry.unique_id).endswith(FIRMWARE_ENTITY_SUFFIX)
    )


def _is_ring_switch(entry: er.RegistryEntry) -> bool:
    return entry.domain == "switch" and (
        (entry.original_name or entry.name) == RING_SWITCH_NAME or str(entry.unique_id).endswith("timer_ringing")
    )


def _flashed_by_hey_auri(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """Whether the staff page named this satellite (its ESPHome entry's `device_name`)."""
    config = hass.config_entries.async_get_entry(entry.config_entry_id) if entry.config_entry_id else None
    return config is not None and str(config.data.get("device_name") or "").startswith(SATELLITE_NAME_PREFIX)


def find_satellites(hass: HomeAssistant) -> list[SatelliteUpdate]:
    """The ESPHome voice satellites Hey Auri set up on this hub, by device, with their Auri firmware entity."""
    registry = er.async_get(hass)
    found: dict[str, SatelliteUpdate] = {}
    for entry in registry.entities.values():
        if entry.domain != "assist_satellite" or entry.platform != "esphome" or not entry.device_id:
            continue
        if entry.disabled_by is not None or entry.device_id in found:
            continue
        on_device = er.async_entries_for_device(registry, entry.device_id)
        update = next((item.entity_id for item in on_device if _is_firmware_entity(item)), None)
        if update is None and not _flashed_by_hey_auri(hass, entry):
            continue  # not one of Hey Auri's satellites
        ring = next((item.entity_id for item in on_device if _is_ring_switch(item)), None)
        found[entry.device_id] = SatelliteUpdate(entry.device_id, entry.entity_id, update, ring)
    return sorted(found.values(), key=lambda satellite: satellite.satellite_entity_id)


class SatelliteFirmware:
    """Puts the approved firmware on each satellite, and says how far that got."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        self._asked = False
        self._target: str | None = None
        # Failed nights for the target, by device ID.
        self._failures: dict[str, int] = {}
        # Since when a satellite has been seen offline at its nightly turn, by device ID (UTC, ISO 8601).
        self._offline_since: dict[str, str] = {}

    async def async_start(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._asked = bool(stored.get("asked"))
            self._target = str(stored.get("target") or "") or None
            failures = stored.get("failures") or {}
            self._failures = {str(key): int(value) for key, value in failures.items()} if isinstance(failures, dict) else {}
            offline = stored.get("offline_since") or {}
            self._offline_since = {str(key): str(value) for key, value in offline.items()} if isinstance(offline, dict) else {}

    def _installed(self, satellite: SatelliteUpdate) -> str | None:
        state = self.hass.states.get(satellite.update_entity_id) if satellite.update_entity_id else None
        if state is None or state.state in _UNAVAILABLE:
            return None
        return str(state.attributes.get("installed_version") or "") or None

    def summary(self) -> dict[str, Any]:
        """For the hub's security summary: firmware_status, firmware_target, satellites, satellites_current."""
        if not self._asked:
            return {
                "firmware_status": None,
                "firmware_target": None,
                "satellites": None,
                "satellites_current": None,
                "satellites_offline": None,
            }
        satellites = find_satellites(self.hass)
        target = self._target
        current = sum(1 for satellite in satellites if target and self._installed(satellite) == target)
        if target is None:
            status = "off"
        elif any(
            self._failures.get(satellite.device_id, 0) >= FAILED_NIGHTS_BEFORE_GIVING_UP
            and self._installed(satellite) != target
            for satellite in satellites
        ):
            status = "failed"
        elif any(satellite.update_entity_id is None for satellite in satellites):
            status = "no_entity"
        elif current == len(satellites):
            status = "current"
        else:
            status = "pending"
        return {
            "firmware_status": status,
            "firmware_target": target,
            "satellites": len(satellites),
            "satellites_current": current,
            "satellites_offline": sum(1 for satellite in satellites if self._long_offline(satellite)),
        }

    async def async_run(self, target: str | None, busy: Callable[[], bool]) -> dict[str, Any]:
        """Put `target` on every satellite that hasn't got it. `busy` says the household needs the hub now."""
        if target != self._target:
            self._failures = {}  # a new version gets its own tries
        self._asked, self._target = True, target
        await self._async_save()
        if target is None:
            return {"result": "off"}
        results: dict[str, str] = {}
        for satellite in find_satellites(self.hass):
            results[satellite.satellite_entity_id] = await self._async_one(satellite, target, busy)
        return {"result": "done", "version": target, "satellites": results}

    def _long_offline(self, satellite: SatelliteUpdate) -> bool:
        since = self._offline_since.get(satellite.device_id)
        if since is None or not self._is_offline(satellite):
            return False
        try:
            return dt_util.utcnow() - datetime.fromisoformat(since) >= OFFLINE_REPORTED_AFTER
        except ValueError:
            return False

    def _is_offline(self, satellite: SatelliteUpdate) -> bool:
        state = self.hass.states.get(satellite.update_entity_id) if satellite.update_entity_id else None
        return state is None or state.state in _UNAVAILABLE

    async def _async_one(self, satellite: SatelliteUpdate, target: str, busy: Callable[[], bool]) -> str:
        name = satellite.satellite_entity_id
        if satellite.update_entity_id is None:
            return "no_entity"
        if self._is_offline(satellite):
            # Unplugged or off the Wi-Fi: not a failure; tried again the next night.
            if satellite.device_id not in self._offline_since:
                self._offline_since[satellite.device_id] = dt_util.utcnow().isoformat()
                await self._async_save()
            return "offline"
        if self._offline_since.pop(satellite.device_id, None) is not None:
            await self._async_save()
        if self._installed(satellite) == target:
            if self._failures.pop(satellite.device_id, None) is not None:
                await self._async_save()
            return "current"
        if self._failures.get(satellite.device_id, 0) >= FAILED_NIGHTS_BEFORE_GIVING_UP:
            return "failed"

        entity_id = satellite.update_entity_id
        if not self._offers(self.hass.states.get(entity_id), target):
            # The satellite reads its manifest every 6 hours: ask it now.
            try:
                await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": entity_id}, blocking=True)
            except Exception as err:  # noqa: BLE001 (counted; tried again the next night)
                return await self._async_failed(satellite, target, f"couldn't ask it to check: {type(err).__name__}: {err}")
            offered = await self._async_wait(entity_id, lambda state: self._offers(state, target), CHECK_TIMEOUT)
            if not offered:
                state = self.hass.states.get(entity_id)
                latest = state.attributes.get("latest_version") if state else None
                return await self._async_failed(
                    satellite, target, f"it doesn't offer {target} (offers {latest or 'nothing'}; offline, or not published for it)"
                )

        if busy() or self._satellite_busy(satellite):
            return "busy"

        _LOGGER.info("Updating %s's firmware from %s to %s", name, self._installed(satellite), target)
        try:
            await self.hass.services.async_call("update", "install", {"entity_id": entity_id}, blocking=True)
        except Exception as err:  # noqa: BLE001 (counted; tried again the next night)
            return await self._async_failed(satellite, target, f"{type(err).__name__}: {err}")
        back = await self._async_wait(
            entity_id,
            lambda state: state is not None and state.state not in _UNAVAILABLE
            and state.attributes.get("installed_version") == target,
            INSTALL_TIMEOUT,
        )
        if not back:
            return await self._async_failed(
                satellite, target, f"it wasn't back on {target} within {int(INSTALL_TIMEOUT.total_seconds() // 60)} minutes"
            )
        if self._failures.pop(satellite.device_id, None) is not None:
            await self._async_save()
        _LOGGER.info("%s runs firmware %s", name, target)
        return "installed"

    @staticmethod
    def _offers(state: State | None, target: str) -> bool:
        return state is not None and state.state not in _UNAVAILABLE and state.attributes.get("latest_version") == target

    def _satellite_busy(self, satellite: SatelliteUpdate) -> bool:
        """In a conversation, or ringing: an install restarts it."""
        state = self.hass.states.get(satellite.satellite_entity_id)
        if state is not None and state.state in BUSY_SATELLITE_STATES:
            _LOGGER.info("Not updating %s now: it's in a conversation", satellite.satellite_entity_id)
            return True
        ring = self.hass.states.get(satellite.ring_entity_id) if satellite.ring_entity_id else None
        if ring is not None and ring.state == "on":
            _LOGGER.info("Not updating %s now: it's ringing", satellite.satellite_entity_id)
            return True
        return False

    async def _async_wait(self, entity_id: str, done: Callable[[State | None], bool], timeout: timedelta) -> bool:
        """Whether the entity's state becomes `done` within `timeout`."""
        if done(self.hass.states.get(entity_id)):
            return True
        reached = asyncio.Event()

        @callback
        def changed(event: Event[EventStateChangedData]) -> None:
            if done(event.data["new_state"]):
                reached.set()

        unsub = async_track_state_change_event(self.hass, [entity_id], changed)
        try:
            async with asyncio.timeout(timeout.total_seconds()):
                await reached.wait()
            return True
        except TimeoutError:
            return False
        finally:
            unsub()

    async def _async_failed(self, satellite: SatelliteUpdate, target: str, why: str) -> str:
        nights = self._failures.get(satellite.device_id, 0) + 1
        self._failures[satellite.device_id] = nights
        await self._async_save()
        _LOGGER.warning(
            "Couldn't put firmware %s on %s (night %s of %s): %s",
            target, satellite.satellite_entity_id, nights, FAILED_NIGHTS_BEFORE_GIVING_UP, why,
        )
        return "failed_tonight"

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"asked": self._asked, "target": self._target, "failures": self._failures, "offline_since": self._offline_since}
        )
