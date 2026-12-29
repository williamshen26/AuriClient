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

Fleet firmware (plan auri-satellite-fleet-firmware): from a version POST /hub/update marks `fleet`, one
signed file serves every satellite. Its answer names the fleet manifest (the file's link and md5).
- A satellite still on its own build installs it through its "Auri firmware" entity: Hey Auri points
  that satellite's private manifest at the fleet file.
- A satellite on the fleet firmware has no such entity: the client runs its `install_firmware` action
  with the link and md5. Its version is the ESPHome device's software version.
- The fleet firmware has no API key built in. The first time a satellite comes back on it (and after a
  factory reset) it has none, so the client gives it the key Home Assistant already has, while it waits
  (satellite_keys.py). A check every 10 minutes does the same for any keyless Hey Auri satellite.
- Each satellite's own setup-hotspot password comes from Hey Auri (POST /hub/satellite-setup) and is
  written once with its `set_setup_password` action; the client remembers which it wrote (a hash).
- A fleet satellite gets the file from the hub itself over plain HTTP (satellite_files.py): TLS needs
  memory a satellite may lack. If it hasn't fetched it within 30 seconds, it gets the HTTPS link.
- A satellite with an old key left in its flash refuses Home Assistant's key (satellite_keys STALE_KEY):
  a Repairs notice says so until Home Assistant reaches it again.
- Each fleet satellite has an "Auri firmware" update entity on its device page (update.py), installing
  the approved version now through the same steps (async_install_one).
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import logging
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .satellite_files import get_files
from .satellite_keys import STALE_KEY, async_resend_key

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
KEY_CHECK_INTERVAL = timedelta(minutes=10)
FLEET_POLL_SECONDS = 5
MANIFEST_TIMEOUT_SECONDS = 30
INSTALL_ACTION = "install_firmware"
SET_PASSWORD_ACTION = "set_setup_password"
_STORAGE_KEY = f"{DOMAIN}_satellite_firmware"
# How long a satellite gets to start fetching the hub's local copy before it's given the HTTPS link.
FETCH_START_TIMEOUT = timedelta(seconds=30)
STALE_KEY_ISSUE = "satellite_stale_key"


@dataclass(frozen=True)
class SatelliteUpdate:
    """A satellite (an ESPHome device with an Assist satellite) and its Auri firmware entity, if it has one."""

    device_id: str
    satellite_entity_id: str
    update_entity_id: str | None
    ring_entity_id: str | None
    config_entry_id: str | None = None
    # The ESPHome name (`auri-voice-<id>`): its actions are `esphome.<name with _>_<action>`
    device_name: str = ""

    @property
    def satellite_id(self) -> str:
        return self.device_name[len(SATELLITE_NAME_PREFIX):] if self.device_name.startswith(SATELLITE_NAME_PREFIX) else ""

    def action(self, name: str) -> str:
        return f"{self.device_name.replace('-', '_')}_{name}"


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
        config = hass.config_entries.async_get_entry(entry.config_entry_id) if entry.config_entry_id else None
        name = str(config.data.get("device_name") or "") if config else ""
        found[entry.device_id] = SatelliteUpdate(entry.device_id, entry.entity_id, update, ring, entry.config_entry_id, name)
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
        # Which setup password was written to each fleet satellite (a hash, never the password), by device ID.
        self._passwords_written: dict[str, str] = {}
        # The approved fleet version's manifest (for installs from the update entities between nights).
        self._manifest: str | None = None
        self._unsub_key_check: Callable[[], None] | None = None
        # One install at a time: the nightly run and the update entities' Install buttons.
        self._lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self.installing: set[str] = set()

    async def async_start(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._asked = bool(stored.get("asked"))
            self._target = str(stored.get("target") or "") or None
            failures = stored.get("failures") or {}
            self._failures = {str(key): int(value) for key, value in failures.items()} if isinstance(failures, dict) else {}
            offline = stored.get("offline_since") or {}
            self._offline_since = {str(key): str(value) for key, value in offline.items()} if isinstance(offline, dict) else {}
            written = stored.get("passwords_written") or {}
            self._passwords_written = {str(key): str(value) for key, value in written.items()} if isinstance(written, dict) else {}
            self._manifest = str(stored.get("fleet_manifest") or "") or None

    @property
    def target(self) -> str | None:
        """The version Hey Auri approved for this hub's satellites, when it's a fleet version."""
        return self._target if self._manifest else None

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Called when the approved version, a satellite's install, or the satellites change (update.py)."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def async_start_key_check(self) -> None:
        """Every 10 minutes, a keyless Hey Auri satellite gets its key back (the updater starts and stops it)."""
        self.async_stop()
        self._unsub_key_check = async_track_time_interval(self.hass, self._async_key_check, KEY_CHECK_INTERVAL)

    @callback
    def async_stop(self) -> None:
        if self._unsub_key_check is not None:
            self._unsub_key_check()
            self._unsub_key_check = None

    async def _async_key_check(self, _now: datetime | None = None) -> None:
        """Every 10 minutes: a Hey Auri satellite that's offline to Home Assistant may be keyless (after a
        factory reset): give it its key back. Quick when it isn't: the satellite refuses the all-zeros key."""
        for satellite in find_satellites(self.hass):
            if satellite.config_entry_id is None:
                continue
            if not self._is_offline(satellite):
                self._stale_key_notice(satellite, False)
                continue
            entry = self.hass.config_entries.async_get_entry(satellite.config_entry_id)
            if entry is not None:
                self._stale_key_notice(satellite, await async_resend_key(self.hass, entry) == STALE_KEY)
        self._notify()

    @callback
    def _stale_key_notice(self, satellite: SatelliteUpdate, stale: bool) -> None:
        """The Repairs notice for a satellite whose old key locks Home Assistant out."""
        issue_id = f"{STALE_KEY_ISSUE}_{satellite.device_id}"
        if not stale:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        device = dr.async_get(self.hass).async_get(satellite.device_id)
        ir.async_create_issue(
            self.hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING,
            translation_key=STALE_KEY_ISSUE,
            translation_placeholders={"name": (device.name_by_user or device.name) if device else satellite.device_name},
        )

    def _installed(self, satellite: SatelliteUpdate) -> str | None:
        if satellite.update_entity_id is not None:
            state = self.hass.states.get(satellite.update_entity_id)
            if state is not None and state.state not in _UNAVAILABLE:
                return str(state.attributes.get("installed_version") or "") or None
        # The fleet firmware has no update entity (and an old one is left unavailable): the device's version
        return self._device_version(satellite)

    def device_version(self, satellite: SatelliteUpdate) -> str | None:
        """The firmware version the satellite reports, or None while it's offline."""
        return self._device_version(satellite)

    def _device_version(self, satellite: SatelliteUpdate) -> str | None:
        state = self.hass.states.get(satellite.satellite_entity_id)
        if state is None or state.state in _UNAVAILABLE:
            return None
        device = dr.async_get(self.hass).async_get(satellite.device_id)
        version = str(device.sw_version or "") if device else ""
        return version.split(" (", 1)[0].strip() or None  # "1.1.0 (ESPHome 2026.12.2)"

    def _on_fleet(self, satellite: SatelliteUpdate) -> bool:
        """Runs the fleet firmware: it has the install_firmware action."""
        return bool(satellite.device_name) and self.hass.services.has_service("esphome", satellite.action(INSTALL_ACTION))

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
        elif any(satellite.update_entity_id is None and not self._on_fleet(satellite) for satellite in satellites):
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

    async def async_run(
        self,
        target: str | None,
        busy: Callable[[], bool],
        fleet: dict[str, Any] | None = None,
        passwords: Callable[[], Awaitable[dict[str, str]]] | None = None,
        only: Collection[str] | None = None,
    ) -> dict[str, Any]:
        """Put `target` on every satellite that hasn't got it. `busy` says the household needs the hub now.

        `fleet` is /hub/update's satellite_firmware for a fleet version (with `manifest`); `passwords` asks Hey
        Auri for the satellites' own setup passwords (POST /hub/satellite-setup). `only` (assist_satellite entity
        IDs) limits the run to those satellites: a later try the same night for the ones that were busy."""
        async with self._lock:
            try:
                return await self._async_run(target, busy, fleet, passwords, only)
            finally:
                if (files := get_files(self.hass)) is not None:
                    files.release()
                self._notify()

    async def _async_run(
        self,
        target: str | None,
        busy: Callable[[], bool],
        fleet: dict[str, Any] | None,
        passwords: Callable[[], Awaitable[dict[str, str]]] | None,
        only: Collection[str] | None = None,
    ) -> dict[str, Any]:
        if target != self._target:
            self._failures = {}  # a new version gets its own tries
        self._asked, self._target = True, target
        self._manifest = (str(fleet.get("manifest") or "") or None) if fleet and fleet.get("fleet") and target else None
        await self._async_save()
        if target is None:
            return {"result": "off"}
        source: tuple[str, str] | None = None
        if fleet and fleet.get("fleet"):
            source = await self._async_fleet_source(str(fleet.get("manifest") or ""), target)
            if source is None:
                return {"result": "no_manifest", "version": target}
        results: dict[str, str] = {}
        for satellite in find_satellites(self.hass):
            if only is not None and satellite.satellite_entity_id not in only:
                continue
            if source is None:
                results[satellite.satellite_entity_id] = await self._async_one(satellite, target, busy)
            else:
                results[satellite.satellite_entity_id] = await self._async_one_fleet(satellite, target, busy, source)
        if source is not None and passwords is not None:
            await self._async_write_passwords(passwords)
        return {"result": "done", "version": target, "satellites": results}

    async def _async_fleet_source(self, manifest_url: str, target: str) -> tuple[str, str] | None:
        """The fleet file's link and md5, from its manifest (only https on the firmware host's own path)."""
        if not manifest_url.startswith("https://") or f"/fleet/{target}/" not in manifest_url:
            _LOGGER.warning("Not a fleet manifest for %s: %s", target, manifest_url)
            return None
        try:
            async with asyncio.timeout(MANIFEST_TIMEOUT_SECONDS):
                response = await async_get_clientsession(self.hass).get(manifest_url)
                response.raise_for_status()
                manifest = await response.json(content_type=None)
            ota = manifest["builds"][0]["ota"]
            url, md5 = str(ota["path"]), str(ota["md5"])
        except Exception as err:  # noqa: BLE001 (tried again the next night)
            _LOGGER.warning("Couldn't read the fleet manifest for %s: %s", target, err)
            return None
        if str(manifest.get("version")) != target or not url.startswith("https://") or len(md5) != 32:
            _LOGGER.warning("The fleet manifest for %s doesn't match it", target)
            return None
        return url, md5

    async def _async_one_fleet(
        self, satellite: SatelliteUpdate, target: str, busy: Callable[[], bool], source: tuple[str, str],
        *, manual: bool = False,
    ) -> str:
        """One satellite to a fleet version: through its old entity (its manifest points at the fleet file) or
        its install_firmware action, then its key back if it comes back without one.

        `manual` (the update entity's Install): tried even after 3 failed nights, and not counted as one."""
        name = satellite.satellite_entity_id
        on_fleet = self._on_fleet(satellite)
        if satellite.update_entity_id is None and not on_fleet:
            return "no_entity"
        if self._is_offline(satellite) and not on_fleet:
            return await self._async_offline(satellite)
        if on_fleet and self._device_version(satellite) is None:
            return await self._async_offline(satellite)
        if self._offline_since.pop(satellite.device_id, None) is not None:
            await self._async_save()
        if self._installed(satellite) == target:
            if self._failures.pop(satellite.device_id, None) is not None:
                await self._async_save()
            return "current"
        if not manual and self._failures.get(satellite.device_id, 0) >= FAILED_NIGHTS_BEFORE_GIVING_UP:
            return "failed"
        failed = self._async_failed if not manual else self._async_failed_once
        if not on_fleet:
            entity_id = str(satellite.update_entity_id)
            if not self._offers(self.hass.states.get(entity_id), target):
                try:
                    await self.hass.services.async_call("homeassistant", "update_entity", {"entity_id": entity_id}, blocking=True)
                except Exception as err:  # noqa: BLE001
                    return await failed(satellite, target, f"couldn't ask it to check: {type(err).__name__}: {err}")
                if not await self._async_wait(entity_id, lambda state: self._offers(state, target), CHECK_TIMEOUT):
                    return await failed(satellite, target, f"it doesn't offer {target} (its manifest isn't moved yet)")
        if busy() or self._satellite_busy(satellite):
            return "busy"

        _LOGGER.info("Updating %s's firmware from %s to %s (fleet)", name, self._installed(satellite), target)
        self.installing.add(satellite.device_id)
        self._notify()
        try:
            try:
                if on_fleet:
                    await self._async_install_action(satellite, target, source)
                else:
                    await self.hass.services.async_call("update", "install", {"entity_id": satellite.update_entity_id}, blocking=True)
            except Exception as err:  # noqa: BLE001 (counted; tried again the next night)
                return await failed(satellite, target, f"{type(err).__name__}: {err}")
            if not await self._async_wait_fleet(satellite, target):
                return await failed(
                    satellite, target, f"it wasn't back on {target} within {int(INSTALL_TIMEOUT.total_seconds() // 60)} minutes"
                )
        finally:
            self.installing.discard(satellite.device_id)
            self._notify()
        if self._failures.pop(satellite.device_id, None) is not None:
            await self._async_save()
        _LOGGER.info("%s runs firmware %s", name, target)
        return "installed"

    async def _async_install_action(self, satellite: SatelliteUpdate, target: str, source: tuple[str, str]) -> None:
        """The install_firmware action: with the hub's own plain-http copy, or the HTTPS link if the satellite
        doesn't fetch that (or the hub has no plain-http address)."""
        url, md5 = source
        files = get_files(self.hass)
        local = await files.async_local_url(url, md5, target) if files is not None else None
        if local is not None and files is not None:
            before = files.fetches()
            await self.hass.services.async_call(
                "esphome", satellite.action(INSTALL_ACTION), {"firmware_url": local, "firmware_md5": md5}, blocking=True
            )
            loop = asyncio.get_running_loop()
            deadline = loop.time() + FETCH_START_TIMEOUT.total_seconds()
            while loop.time() < deadline:
                if files.fetches() > before:
                    return
                await asyncio.sleep(FLEET_POLL_SECONDS)
            _LOGGER.info("%s didn't fetch the hub's copy of %s: giving it the HTTPS link", satellite.satellite_entity_id, target)
        await self.hass.services.async_call(
            "esphome", satellite.action(INSTALL_ACTION), {"firmware_url": url, "firmware_md5": md5}, blocking=True
        )

    async def async_install_one(self, device_id: str) -> str:
        """The update entity's Install: the approved fleet version on this satellite now (not waiting for the night).
        Raises HomeAssistantError with the reason when it can't."""
        target, manifest = self._target, self._manifest
        if not target or not manifest:
            raise HomeAssistantError(
                "Hey Auri hasn't approved a firmware version for this hub's satellites yet "
                "(run Hey Auri Client: Check for update to ask now)"
            )
        satellite = next((s for s in find_satellites(self.hass) if s.device_id == device_id), None)
        if satellite is None:
            raise HomeAssistantError("This isn't one of Hey Auri's satellites")
        async with self._lock:
            try:
                source = await self._async_fleet_source(manifest, target)
                if source is None:
                    raise HomeAssistantError(f"Couldn't read the manifest of firmware {target}")
                result = await self._async_one_fleet(satellite, target, lambda: False, source, manual=True)
            finally:
                if (files := get_files(self.hass)) is not None:
                    files.release()
                self._notify()
        if result in ("installed", "current"):
            return result
        reasons = {
            "busy": "it's in a conversation or ringing: try again in a moment",
            "offline": "it's offline",
            "no_entity": "it can only be updated by USB",
            "failed_tonight": f"it didn't come back on {target}; the log has the reason",
        }
        raise HomeAssistantError(f"Couldn't install firmware {target}: {reasons.get(result, result)}")

    async def _async_wait_fleet(self, satellite: SatelliteUpdate, target: str) -> bool:
        """Wait for the device to report `target`, giving it its key back the moment it answers without one."""
        entry = self.hass.config_entries.async_get_entry(satellite.config_entry_id) if satellite.config_entry_id else None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + INSTALL_TIMEOUT.total_seconds()
        await asyncio.sleep(FLEET_POLL_SECONDS)  # it's restarting
        while loop.time() < deadline:
            if self._device_version(satellite) == target:
                self._stale_key_notice(satellite, False)
                return True
            if entry is not None and self._is_offline(satellite):
                # keyless: its key; stuck on reconfigure: a reload; an old key: the Repairs notice
                self._stale_key_notice(satellite, await async_resend_key(self.hass, entry) == STALE_KEY)
            await asyncio.sleep(FLEET_POLL_SECONDS)
        return self._device_version(satellite) == target

    async def _async_write_passwords(self, passwords: Callable[[], Awaitable[dict[str, str]]]) -> None:
        """Each fleet satellite's own setup-hotspot password, written once (again only if it changes)."""
        pending = [s for s in find_satellites(self.hass)
                   if s.satellite_id and self._on_fleet(s) and self._device_version(s) is not None]
        if not pending:
            return
        try:
            known = await passwords()
        except Exception as err:  # noqa: BLE001 (tried again the next night)
            _LOGGER.warning("Couldn't get the satellites' setup passwords: %s", err)
            return
        for satellite in pending:
            password = known.get(satellite.satellite_id)
            if not password:
                _LOGGER.warning("Hey Auri has no setup password for %s (is it added on the staff page?)", satellite.device_name)
                continue
            digest = hashlib.sha256(f"{satellite.device_id}:{password}".encode()).hexdigest()[:16]
            if self._passwords_written.get(satellite.device_id) == digest:
                continue
            try:
                await self.hass.services.async_call(
                    "esphome", satellite.action(SET_PASSWORD_ACTION), {"setup_password": password}, blocking=True
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Couldn't write %s's setup password: %s", satellite.device_name, type(err).__name__)
                continue
            self._passwords_written[satellite.device_id] = digest
            await self._async_save()
            _LOGGER.info("Wrote %s's setup password", satellite.device_name)

    async def _async_offline(self, satellite: SatelliteUpdate) -> str:
        if satellite.device_id not in self._offline_since:
            self._offline_since[satellite.device_id] = dt_util.utcnow().isoformat()
            await self._async_save()
        return "offline"

    def _long_offline(self, satellite: SatelliteUpdate) -> bool:
        since = self._offline_since.get(satellite.device_id)
        if since is None or not self._is_offline(satellite):
            return False
        try:
            return dt_util.utcnow() - datetime.fromisoformat(since) >= OFFLINE_REPORTED_AFTER
        except ValueError:
            return False

    def _is_offline(self, satellite: SatelliteUpdate) -> bool:
        entity_id = satellite.update_entity_id if satellite.update_entity_id and not self._on_fleet(satellite) else satellite.satellite_entity_id
        state = self.hass.states.get(entity_id)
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

    async def _async_failed_once(self, satellite: SatelliteUpdate, target: str, why: str) -> str:
        """A manual install that failed: logged, not counted as a failed night."""
        _LOGGER.warning("Couldn't put firmware %s on %s: %s", target, satellite.satellite_entity_id, why)
        return "failed_tonight"

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"asked": self._asked, "target": self._target, "failures": self._failures, "offline_since": self._offline_since,
             "passwords_written": self._passwords_written, "fleet_manifest": self._manifest}
        )
