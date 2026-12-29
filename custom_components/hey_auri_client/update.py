"""An "Auri firmware" update entity on each fleet satellite's device page (plan auri-satellite-fleet-firmware).

Satellites on their own builds had ESPHome's own "Auri firmware" entity, fed by a private manifest with
a download token compiled in. The fleet firmware is one file for every satellite with nothing private in
it, so that entity is gone; the client installs the approved version with the satellite's
install_firmware action (satellite_firmware.py). This entity shows the same thing on the device page:
the version the satellite runs, the version Hey Auri approved for this hub (from the nightly check, or
the Check for update action), and an Install button that installs it now instead of at night.

The approved version is never older than what's installed in practice; if it were, Home Assistant
shows no update. Satellites still on their own builds keep their ESPHome entity and get none of these.

The entity joins the satellite's own (ESPHome) device through `device_entry`: since Home Assistant 2026.11
a device belongs to one integration, so a device_info with the satellite's MAC would make a second device.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from .const import DATA_UPDATER, DOMAIN
from .satellite_firmware import INSTALL_ACTION, SatelliteFirmware, SatelliteUpdate, find_satellites

RELEASE_URL = "https://github.com/williamshen26/AuriESPAssets"
UNIQUE_SUFFIX = "_auri_fleet_firmware"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    updater = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(DATA_UPDATER)
    if updater is None:
        return
    firmware: SatelliteFirmware = updater.firmware
    added: set[str] = set()
    _remove_misplaced(hass, entry)

    @callback
    def add_new() -> None:
        """An entity for each fleet satellite that hasn't got one (a satellite added, or just moved to the fleet)."""
        new = []
        for satellite in find_satellites(hass):
            if satellite.device_id in added or not satellite.device_name:
                continue
            if not hass.services.has_service("esphome", satellite.action(INSTALL_ACTION)):
                continue  # still on its own build (its ESPHome entity), or not connected since the restart
            device = dr.async_get(hass).async_get(satellite.device_id)
            if device is None:
                continue
            added.add(satellite.device_id)
            new.append(SatelliteFirmwareEntity(firmware, satellite, device))
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(firmware.async_add_listener(add_new))

    @callback
    def services_changed(event: Event) -> None:
        if event.data.get("domain") == "esphome" and str(event.data.get("service", "")).endswith(INSTALL_ACTION):
            add_new()  # a satellite's actions appear when Home Assistant connects to it

    entry.async_on_unload(hass.bus.async_listen("service_registered", services_changed))


@callback
def _remove_misplaced(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Undo a first test build that gave these entities a device_info with the satellite's MAC: Home Assistant
    made a second device for each (named after this integration). Their entities are removed (they come back
    on the satellite's own device) and so are those devices, once nothing is on them."""
    entities, devices = er.async_get(hass), dr.async_get(hass)
    for item in er.async_entries_for_config_entry(entities, entry.entry_id):
        if item.domain == "update" and str(item.unique_id).endswith(UNIQUE_SUFFIX):
            if item.device_id != str(item.unique_id)[: -len(UNIQUE_SUFFIX)]:
                entities.async_remove(item.entity_id)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        macs = {value for kind, value in device.connections if kind == dr.CONNECTION_NETWORK_MAC}
        if not macs or er.async_entries_for_device(entities, device.id, include_disabled_entities=True):
            continue
        # The same MAC on a device of another integration (the satellite's ESPHome device): ours is a stray copy
        if any(other.id != device.id and macs & {v for k, v in other.connections if k == dr.CONNECTION_NETWORK_MAC}
               for other in devices.devices.values()):
            devices.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


class SatelliteFirmwareEntity(UpdateEntity):
    """The fleet firmware on one satellite: installed, approved, Install."""

    _attr_has_entity_name = True
    _attr_name = "Auri firmware"
    _attr_should_poll = False
    _attr_supported_features = UpdateEntityFeature.INSTALL
    _attr_release_url = RELEASE_URL
    _attr_title = "Auri Voice"

    def __init__(self, firmware: SatelliteFirmware, satellite: SatelliteUpdate, device: dr.DeviceEntry) -> None:
        self.firmware = firmware
        self.satellite = satellite
        self._attr_unique_id = f"{satellite.device_id}{UNIQUE_SUFFIX}"
        # On the satellite's own device page (no device_info: that would make a device of ours)
        self.device_entry = device

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.firmware.async_add_listener(self.async_write_ha_state))
        self.async_on_remove(
            async_track_state_change_event(self.hass, [self.satellite.satellite_entity_id], self._satellite_changed)
        )
        self.async_on_remove(self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device_changed))

    @callback
    def _satellite_changed(self, _event: Event) -> None:
        self.async_write_ha_state()

    @callback
    def _device_changed(self, event: Event) -> None:
        if event.data.get("device_id") == self.satellite.device_id:
            self.async_write_ha_state()  # its version changed (it reconnected after an install)

    @property
    def available(self) -> bool:
        # Shown while it restarts on the new version, so the install's progress stays visible
        return self.in_progress or self.firmware.device_version(self.satellite) is not None

    @property
    def installed_version(self) -> str | None:
        return self.firmware.device_version(self.satellite)

    @property
    def latest_version(self) -> str | None:
        return self.firmware.target or self.installed_version

    @property
    def in_progress(self) -> bool:
        return self.satellite.device_id in self.firmware.installing

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self.firmware.async_install_one(self.satellite.device_id)
