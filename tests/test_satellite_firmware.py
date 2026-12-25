"""Satellite firmware on hubs Auri set up: the approved version, at night, one satellite at a time.

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service  # noqa: E402

from homeassistant.core import HomeAssistant, ServiceCall  # noqa: E402
from homeassistant.helpers import device_registry as dr, entity_registry as er  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.hey_auri_client import satellite_firmware  # noqa: E402
from custom_components.hey_auri_client.const import CONF_CLIENT_ID, CONF_SHARED_SECRET, DOMAIN  # noqa: E402
from custom_components.hey_auri_client.satellite_firmware import (  # noqa: E402
    FAILED_NIGHTS_BEFORE_GIVING_UP,
    SatelliteFirmware,
    find_satellites,
)
from custom_components.hey_auri_client.updates import AutoUpdater  # noqa: E402


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(satellite_firmware, "CHECK_TIMEOUT", timedelta(milliseconds=200))
    monkeypatch.setattr(satellite_firmware, "INSTALL_TIMEOUT", timedelta(milliseconds=300))


class Satellite:
    """An ESPHome voice satellite with an Assist satellite entity and, unless it's USB-only, "Auri firmware"."""

    def __init__(
        self, fleet: Fleet, name: str, installed: str, *, updates_itself: bool = True, device_name: str | None = None
    ) -> None:
        self.hass = fleet.hass
        # Each satellite has its own ESPHome entry; the staff page names it auri-voice-<id>.
        entry = MockConfigEntry(domain="esphome", data={"device_name": device_name or f"auri-voice-{name}"})
        entry.add_to_hass(self.hass)
        devices = dr.async_get(self.hass)
        self.device_id = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("esphome", name)}, name=name
        ).id
        registry = er.async_get(self.hass)
        self.satellite = registry.async_get_or_create(
            "assist_satellite", "esphome", f"{name}-satellite", device_id=self.device_id, config_entry=entry,
            suggested_object_id=name,
        ).entity_id
        self.hass.states.async_set(self.satellite, "idle")
        self.ring = registry.async_get_or_create(
            "switch", "esphome", f"{name}-switch-timer_ringing", device_id=self.device_id, config_entry=entry,
            original_name="Timer Ringing", suggested_object_id=f"{name}_timer_ringing",
        ).entity_id
        self.hass.states.async_set(self.ring, "off")
        self.update: str | None = None
        self.installed = installed
        self.offered = installed  # what its manifest says, once it checks
        self.comes_back = True
        if updates_itself:
            self.update = registry.async_get_or_create(
                "update", "esphome", f"{name}-update-auri_firmware", device_id=self.device_id, config_entry=entry,
                original_name="Auri firmware", suggested_object_id=f"{name}_auri_firmware",
            ).entity_id
            self.show(latest=installed)

    def show(self, *, latest: str | None = None, state: str | None = None) -> None:
        latest = latest if latest is not None else self.offered
        self.hass.states.async_set(
            self.update,
            state or ("on" if latest != self.installed else "off"),
            {"installed_version": self.installed, "latest_version": latest, "title": "Auri Voice"},
        )


class Fleet:
    """The hub's satellites, and what ESPHome's update entity does when asked to check or install."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.satellites: dict[str, Satellite] = {}
        self.checks: list[str] = []
        self.installs: list[str] = []

        async def update_entity(call: ServiceCall) -> None:
            for entity_id in _ids(call):
                self.checks.append(entity_id)
                if (satellite := self._by_update(entity_id)) is not None:
                    satellite.show()

        async def install(call: ServiceCall) -> None:
            assert "version" not in call.data  # ESPHome's device update installs what it offers
            for entity_id in _ids(call):
                self.installs.append(entity_id)
                satellite = self._by_update(entity_id)
                assert satellite is not None
                # The command returns at once; the satellite downloads, restarts and comes back.
                hass.async_create_task(self._restart(satellite))

        hass.services.async_register("homeassistant", "update_entity", update_entity)
        hass.services.async_register("update", "install", install)

    async def _restart(self, satellite: Satellite) -> None:
        await asyncio.sleep(0.01)
        satellite.show(state="unavailable")
        await asyncio.sleep(0.01)
        if satellite.comes_back:
            satellite.installed = satellite.offered
        satellite.show()

    def _by_update(self, entity_id: str) -> Satellite | None:
        return next((s for s in self.satellites.values() if s.update == entity_id), None)

    def add(self, name: str, installed: str = "1.0.0", **kwargs: Any) -> Satellite:
        self.satellites[name] = Satellite(self, name, installed, **kwargs)
        return self.satellites[name]

    def publish(self, version: str, *names: str) -> None:
        """The build script published `version` for these satellites (all of them by default)."""
        for name in names or self.satellites:
            self.satellites[name].offered = version


def _ids(call: ServiceCall) -> list[str]:
    ids = call.data["entity_id"]
    return [ids] if isinstance(ids, str) else list(ids)


@pytest.fixture
async def fleet(hass: HomeAssistant) -> Fleet:
    return Fleet(hass)


@pytest.fixture
async def firmware(hass: HomeAssistant) -> SatelliteFirmware:
    keeper = SatelliteFirmware(hass)
    await keeper.async_start()
    return keeper


def never_busy() -> bool:
    return False


async def test_each_satellite_gets_the_approved_firmware_in_turn(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")
    fleet.add("kitchen")
    fleet.publish("1.1.0")

    result = await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    assert result["result"] == "done" and result["version"] == "1.1.0"
    assert result["satellites"] == {"assist_satellite.den": "installed", "assist_satellite.kitchen": "installed"}
    assert fleet.installs == ["update.den_auri_firmware", "update.kitchen_auri_firmware"]  # one at a time
    assert firmware.summary() == {"firmware_status": "current", "firmware_target": "1.1.0", "satellites": 2, "satellites_current": 2, "satellites_offline": 0}

    # The next night there's nothing to do
    again = await firmware.async_run("1.1.0", never_busy)
    assert set(again["satellites"].values()) == {"current"} and len(fleet.installs) == 2


async def test_a_satellite_that_doesnt_offer_the_version_is_asked_to_check_then_counted(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")  # nothing published for it

    results = [(await firmware.async_run("1.1.0", never_busy))["satellites"]["assist_satellite.den"]
               for _ in range(FAILED_NIGHTS_BEFORE_GIVING_UP + 1)]

    assert results == ["failed_tonight"] * FAILED_NIGHTS_BEFORE_GIVING_UP + ["failed"]
    assert fleet.checks.count("update.den_auri_firmware") == FAILED_NIGHTS_BEFORE_GIVING_UP and fleet.installs == []
    assert firmware.summary()["firmware_status"] == "failed"

    # A new approved version gets its own tries
    fleet.publish("1.2.0")
    assert (await firmware.async_run("1.2.0", never_busy))["satellites"]["assist_satellite.den"] == "installed"
    await hass.async_block_till_done()
    assert firmware.summary()["firmware_status"] == "current"


async def test_a_satellite_in_a_conversation_or_ringing_is_left_for_another_night(hass: HomeAssistant, fleet, firmware) -> None:
    den = fleet.add("den")
    kitchen = fleet.add("kitchen")
    fleet.publish("1.1.0")
    hass.states.async_set(den.satellite, "responding")
    hass.states.async_set(kitchen.ring, "on")

    result = await firmware.async_run("1.1.0", never_busy)

    assert result["satellites"] == {"assist_satellite.den": "busy", "assist_satellite.kitchen": "busy"}
    assert fleet.installs == []
    assert firmware.summary()["firmware_status"] == "pending"  # busy isn't a failed night


async def test_nothing_is_installed_while_the_household_needs_the_hub(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")
    fleet.publish("1.1.0")

    result = await firmware.async_run("1.1.0", lambda: True)  # an alarm rings within 15 minutes

    assert result["satellites"]["assist_satellite.den"] == "busy" and fleet.installs == []


async def test_a_satellite_that_doesnt_come_back_on_the_version_counts_as_a_failed_night(hass: HomeAssistant, fleet, firmware) -> None:
    den = fleet.add("den")
    fleet.publish("1.1.0")
    den.comes_back = False  # it refused the firmware (not signed by Hey Auri) or didn't restart

    result = await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    assert result["satellites"]["assist_satellite.den"] == "failed_tonight"
    assert firmware.summary() == {"firmware_status": "pending", "firmware_target": "1.1.0", "satellites": 1, "satellites_current": 0, "satellites_offline": 0}


async def test_a_satellite_that_only_updates_by_usb_is_reported(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")
    fleet.add("office", updates_itself=False)  # flashed before it could update itself
    fleet.publish("1.1.0", "den")

    result = await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    assert result["satellites"] == {"assist_satellite.den": "installed", "assist_satellite.office": "no_entity"}
    assert firmware.summary() == {"firmware_status": "no_entity", "firmware_target": "1.1.0", "satellites": 2, "satellites_current": 1, "satellites_offline": 0}
    assert [s.update_entity_id is None for s in find_satellites(hass)] == [False, True]


async def test_only_satellites_hey_auri_set_up_count(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")  # on Hey Auri's firmware
    fleet.add("office", updates_itself=False)  # flashed from the staff page, USB-only so far
    fleet.add("box", updates_itself=False, device_name="esp32-s3-box-3-d874b4")  # the household's own build
    fleet.add("kitchen", device_name="home-assistant-voice-0a1fc3")  # an older name, but on Hey Auri's firmware
    fleet.publish("1.1.0")

    result = await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    assert result["satellites"] == {
        "assist_satellite.den": "installed",
        "assist_satellite.kitchen": "installed",
        "assist_satellite.office": "no_entity",
    }
    assert firmware.summary() == {"firmware_status": "no_entity", "firmware_target": "1.1.0", "satellites": 3, "satellites_current": 2, "satellites_offline": 0}
    assert "assist_satellite.box" not in {s.satellite_entity_id for s in find_satellites(hass)}


async def test_a_hub_without_hey_auris_satellites_is_current(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("box", updates_itself=False, device_name="esp32-s3-box-3-d874b4")

    result = await firmware.async_run("1.1.0", never_busy)

    assert result == {"result": "done", "version": "1.1.0", "satellites": {}}
    assert firmware.summary() == {"firmware_status": "current", "firmware_target": "1.1.0", "satellites": 0, "satellites_current": 0, "satellites_offline": 0}
    assert fleet.checks == [] and fleet.installs == []


async def test_an_unplugged_satellite_is_tried_every_night_until_it_is_back(hass: HomeAssistant, fleet, firmware) -> None:
    den = fleet.add("den")
    fleet.publish("1.1.0")
    den.show(state="unavailable")  # unplugged

    for _ in range(FAILED_NIGHTS_BEFORE_GIVING_UP + 2):
        result = await firmware.async_run("1.1.0", never_busy)
        assert result["satellites"] == {"assist_satellite.den": "offline"}
    assert fleet.checks == [] and fleet.installs == []  # nothing asked of a satellite that isn't there
    assert firmware.summary()["satellites_offline"] == 0  # not a week yet

    den.show(latest="1.0.0")  # plugged back in
    result = await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    assert result["satellites"] == {"assist_satellite.den": "installed"}
    assert firmware.summary() == {"firmware_status": "current", "firmware_target": "1.1.0", "satellites": 1, "satellites_current": 1, "satellites_offline": 0}


async def test_a_satellite_offline_for_a_week_is_reported(hass: HomeAssistant, fleet, firmware) -> None:
    den = fleet.add("den")
    fleet.add("office")
    fleet.publish("1.1.0")
    den.show(state="unavailable")
    await firmware.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()

    week_ago = (dt_util.utcnow() - satellite_firmware.OFFLINE_REPORTED_AFTER - timedelta(minutes=1)).isoformat()
    firmware._offline_since[den.device_id] = week_ago
    assert firmware.summary() == {"firmware_status": "pending", "firmware_target": "1.1.0", "satellites": 2, "satellites_current": 1, "satellites_offline": 1}

    # Remembered across restarts, and cleared once it's back.
    await firmware._async_save()
    restarted = SatelliteFirmware(hass)
    await restarted.async_start()
    assert restarted.summary()["satellites_offline"] == 1
    den.show(latest="1.0.0")
    await restarted.async_run("1.1.0", never_busy)
    await hass.async_block_till_done()
    assert restarted.summary()["satellites_offline"] == 0


async def test_no_approved_firmware_means_off(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")
    assert firmware.summary()["firmware_status"] is None  # never asked yet

    assert await firmware.async_run(None, never_busy) == {"result": "off"}
    assert firmware.summary() == {"firmware_status": "off", "firmware_target": None, "satellites": 1, "satellites_current": 0, "satellites_offline": 0}
    assert fleet.checks == [] and fleet.installs == []


async def test_failed_nights_are_remembered_across_restarts(hass: HomeAssistant, fleet, firmware) -> None:
    fleet.add("den")
    for _ in range(FAILED_NIGHTS_BEFORE_GIVING_UP):
        await firmware.async_run("1.1.0", never_busy)

    again = SatelliteFirmware(hass)
    await again.async_start()

    assert again.summary()["firmware_status"] == "failed"


# -- from the nightly update check ----------------------------------------------------------------


class Backend:
    def __init__(self, firmware: str | None) -> None:
        self.firmware = firmware

    async def post_json(self, path: str, payload: dict, **_: Any) -> dict:
        return {"ring": "general", "version": None, "satellite_firmware": {"version": self.firmware}}


async def test_the_nightly_check_puts_the_approved_firmware_on_the_satellites(hass: HomeAssistant, fleet) -> None:
    fleet.add("den")
    fleet.publish("1.1.0")
    async_mock_service(hass, "homeassistant", "restart")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "c", CONF_SHARED_SECRET: "s"})
    entry.add_to_hass(hass)
    updater = AutoUpdater(hass, entry, Backend("1.1.0"))
    await updater.async_start()

    result = await updater.async_check()
    await hass.async_block_till_done()
    updater.async_stop()

    assert result["result"] == "off"  # no client version approved for this hub
    assert result["firmware"]["satellites"] == {"assist_satellite.den": "installed"}
    summary = updater.summary()
    assert summary["firmware_status"] == "current" and summary["firmware_target"] == "1.1.0"
    assert summary["update_status"] == "off"
