"""Fleet firmware on the hub: one signed file for every satellite (plan auri-satellite-fleet-firmware).

The install through the old "Auri firmware" entity or the install_firmware action, the key given back
when a satellite comes back without one, each satellite's own setup password, and satellite_keys.py.

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import sys
import types
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.core import HomeAssistant, ServiceCall  # noqa: E402
from homeassistant.helpers import device_registry as dr, entity_registry as er  # noqa: E402

from custom_components.hey_auri_client import satellite_firmware, satellite_keys  # noqa: E402
from custom_components.hey_auri_client.const import CONF_CLIENT_ID, CONF_SHARED_SECRET, DOMAIN  # noqa: E402
from custom_components.hey_auri_client.satellite_firmware import SatelliteFirmware  # noqa: E402
from custom_components.hey_auri_client.updates import AutoUpdater  # noqa: E402

MANIFEST = "https://firmware.hey-auri.com/fleet/1.1.0/manifest.json"
FILE = "https://firmware.hey-auri.com/fleet/1.1.0/firmware.ota.bin"
MD5 = "0123456789abcdef0123456789abcdef"
FLEET_ANSWER = {"version": "1.1.0", "fleet": True, "manifest": MANIFEST}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(satellite_firmware, "CHECK_TIMEOUT", timedelta(milliseconds=200))
    monkeypatch.setattr(satellite_firmware, "INSTALL_TIMEOUT", timedelta(seconds=1))
    monkeypatch.setattr(satellite_firmware, "FLEET_POLL_SECONDS", 0.01)


@pytest.fixture
def manifest(aioclient_mock):
    aioclient_mock.get(MANIFEST, json={"version": "1.1.0", "builds": [{"ota": {"path": FILE, "md5": MD5}}]})
    return aioclient_mock


class FleetSatellite:
    """A Hey Auri satellite: on its own build (with "Auri firmware") or on the fleet firmware (its actions)."""

    def __init__(self, hass: HomeAssistant, satellite_id: str, installed: str, *, on_fleet: bool) -> None:
        self.hass = hass
        self.name = f"auri-voice-{satellite_id}"
        self.entry = MockConfigEntry(domain="esphome", title=self.name,
                                     data={"device_name": self.name, "host": "192.168.1.72", "noise_psk": "k" * 43 + "="})
        self.entry.add_to_hass(hass)
        self.device_id = dr.async_get(hass).async_get_or_create(
            config_entry_id=self.entry.entry_id, identifiers={("esphome", satellite_id)}, name=self.name,
            sw_version=f"{installed} (ESPHome 2026.12.2)",
        ).id
        registry = er.async_get(hass)
        self.satellite = registry.async_get_or_create(
            "assist_satellite", "esphome", f"{satellite_id}-satellite", device_id=self.device_id, config_entry=self.entry,
            suggested_object_id=satellite_id,
        ).entity_id
        hass.states.async_set(self.satellite, "idle")
        self.installed = installed
        self.keyless = False
        self.installs: list[dict[str, Any]] = []
        self.passwords: list[str] = []
        self.update: str | None = None
        if on_fleet:
            self.register_actions()
        else:
            self.update = registry.async_get_or_create(
                "update", "esphome", f"{satellite_id}-update-auri_firmware", device_id=self.device_id,
                config_entry=self.entry, original_name="Auri firmware", suggested_object_id=f"{satellite_id}_auri_firmware",
            ).entity_id
            self.show_update(latest=installed)

    def show_update(self, latest: str, state: str | None = None) -> None:
        self.hass.states.async_set(self.update, state or ("on" if latest != self.installed else "off"),
                                   {"installed_version": self.installed, "latest_version": latest})

    def register_actions(self) -> None:
        slug = self.name.replace("-", "_")

        async def install(call: ServiceCall) -> None:
            self.installs.append(dict(call.data))
            self.hass.async_create_task(self.restart(str(self.installs[-1]["firmware_url"]).split("/")[-2]))

        async def set_password(call: ServiceCall) -> None:
            self.passwords.append(call.data["setup_password"])

        self.hass.services.async_register("esphome", f"{slug}_install_firmware", install)
        self.hass.services.async_register("esphome", f"{slug}_set_setup_password", set_password)

    async def restart(self, version: str, *, keyless: bool = False) -> None:
        await asyncio.sleep(0.01)
        self.hass.states.async_set(self.satellite, "unavailable")
        if self.update:
            self.show_update(self.installed, state="unavailable")
        await asyncio.sleep(0.01)
        self.installed = version
        self.keyless = keyless
        if not keyless:
            self.back()

    def back(self) -> None:
        """Home Assistant connected again (with its key)."""
        dr.async_get(self.hass).async_update_device(self.device_id, sw_version=f"{self.installed} (ESPHome 2026.12.2)")
        self.hass.states.async_set(self.satellite, "idle")
        if self.update is None or self.installed >= "1.1.0":
            if not self.hass.services.has_service("esphome", f"{self.name.replace('-', '_')}_install_firmware"):
                self.register_actions()


class Keys:
    """satellite_keys.async_resend_key, faked: a keyless satellite takes the key and comes back."""

    def __init__(self, satellites: dict[str, FleetSatellite]) -> None:
        self.satellites = satellites
        self.calls: list[str] = []

    async def __call__(self, hass, entry) -> str:
        self.calls.append(entry.data["device_name"])
        satellite = next(s for s in self.satellites.values() if s.entry.entry_id == entry.entry_id)
        if satellite.keyless:
            satellite.keyless = False
            satellite.back()
            return satellite_keys.KEY_SET
        return satellite_keys.HAS_KEY


@pytest.fixture
def world(hass: HomeAssistant, monkeypatch):
    satellites: dict[str, FleetSatellite] = {}
    keys = Keys(satellites)
    monkeypatch.setattr(satellite_firmware, "async_resend_key", keys)

    async def update_entity(call: ServiceCall) -> None:
        for satellite in satellites.values():
            if satellite.update == call.data["entity_id"] or satellite.update in (call.data["entity_id"] or []):
                satellite.show_update(latest="1.1.0")  # Hey Auri pointed its manifest at the fleet file

    async def install(call: ServiceCall) -> None:
        for satellite in satellites.values():
            if satellite.update in ([call.data["entity_id"]] if isinstance(call.data["entity_id"], str) else call.data["entity_id"]):
                # its first fleet firmware: it comes back without a key
                hass.async_create_task(satellite.restart("1.1.0", keyless=True))

    hass.services.async_register("homeassistant", "update_entity", update_entity)
    hass.services.async_register("update", "install", install)

    def add(satellite_id: str, installed: str = "1.0.3", *, on_fleet: bool = False) -> FleetSatellite:
        satellites[satellite_id] = FleetSatellite(hass, satellite_id, installed, on_fleet=on_fleet)
        return satellites[satellite_id]

    return types.SimpleNamespace(add=add, keys=keys, satellites=satellites)


@pytest.fixture
async def firmware(hass: HomeAssistant) -> SatelliteFirmware:
    keeper = SatelliteFirmware(hass)
    await keeper.async_start()
    yield keeper
    keeper.async_stop()


def never_busy() -> bool:
    return False


async def test_a_satellite_on_its_own_build_moves_to_the_fleet_and_gets_its_key_back(hass, world, firmware, manifest) -> None:
    den = world.add("631aba")

    result = await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER)
    await hass.async_block_till_done()

    assert result["satellites"] == {den.satellite: "installed"}
    assert den.installed == "1.1.0" and not den.keyless
    assert "auri-voice-631aba" in world.keys.calls  # it came back without a key, and got Home Assistant's
    assert firmware.summary()["firmware_status"] == "current"


async def test_a_fleet_satellite_installs_through_its_action_with_the_manifests_link_and_md5(hass, world, firmware, manifest) -> None:
    kitchen = world.add("0a1fc3", "1.0.9", on_fleet=True)

    result = await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER)
    await hass.async_block_till_done()

    assert result["satellites"] == {kitchen.satellite: "installed"}
    assert kitchen.installs == [{"firmware_url": FILE, "firmware_md5": MD5}]
    again = await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER)
    assert again["satellites"] == {kitchen.satellite: "current"} and len(kitchen.installs) == 1


async def test_a_manifest_that_doesnt_match_installs_nothing(hass, world, firmware, aioclient_mock) -> None:
    kitchen = world.add("0a1fc3", "1.0.9", on_fleet=True)
    aioclient_mock.get(MANIFEST, json={"version": "1.2.0", "builds": [{"ota": {"path": FILE, "md5": MD5}}]})

    result = await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER)

    assert result["result"] == "no_manifest" and kitchen.installs == []
    bad = dict(FLEET_ANSWER, manifest="http://elsewhere.example/fleet/1.1.0/manifest.json")
    assert (await firmware.async_run("1.1.0", never_busy, fleet=bad))["result"] == "no_manifest"


async def test_each_fleet_satellite_gets_its_own_setup_password_once(hass, world, firmware, manifest) -> None:
    den = world.add("631aba", "1.1.0", on_fleet=True)
    kitchen = world.add("0a1fc3", "1.1.0", on_fleet=True)
    asked: list[int] = []
    known = {"631aba": "aaaa-bbbb-cccc-dddd", "0a1fc3": "eeee-ffff-gggg-hhhh"}

    async def passwords() -> dict[str, str]:
        asked.append(1)
        return dict(known)

    await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER, passwords=passwords)
    assert den.passwords == ["aaaa-bbbb-cccc-dddd"] and kitchen.passwords == ["eeee-ffff-gggg-hhhh"]

    await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER, passwords=passwords)
    assert len(den.passwords) == 1  # written once

    known["631aba"] = "jjjj-kkkk-mmmm-nnnn"  # staff replaced it
    await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER, passwords=passwords)
    assert den.passwords[-1] == "jjjj-kkkk-mmmm-nnnn" and len(kitchen.passwords) == 1


async def test_a_satellite_hey_auri_has_no_password_for_is_skipped(hass, world, firmware, manifest) -> None:
    den = world.add("631aba", "1.1.0", on_fleet=True)

    async def passwords() -> dict[str, str]:
        return {}

    await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER, passwords=passwords)
    assert den.passwords == []


async def test_fleet_satellites_dont_count_as_usb_only(hass, world, firmware, manifest) -> None:
    world.add("0a1fc3", "1.1.0", on_fleet=True)

    await firmware.async_run("1.1.0", never_busy, fleet=FLEET_ANSWER)

    assert firmware.summary()["firmware_status"] == "current"


async def test_the_key_check_gives_an_offline_satellite_its_key_back(hass, world, firmware) -> None:
    den = world.add("631aba", "1.1.0", on_fleet=True)
    kitchen = world.add("0a1fc3", "1.1.0", on_fleet=True)
    hass.states.async_set(den.satellite, "unavailable")  # after a factory reset
    den.keyless = True

    await firmware._async_key_check()

    assert world.keys.calls == ["auri-voice-631aba"] and not den.keyless
    assert hass.states.get(den.satellite).state == "idle"
    assert hass.states.get(kitchen.satellite).state == "idle"


class Backend:
    def __init__(self) -> None:
        self.paths: list[str] = []

    async def post_json(self, path: str, payload: dict, **_: Any) -> dict:
        self.paths.append(path)
        if path == "/hub/satellite-setup":
            return {"satellites": {"0a1fc3": "eeee-ffff-gggg-hhhh"}}
        return {"ring": "early", "version": None, "satellite_firmware": FLEET_ANSWER}


async def test_the_nightly_check_installs_the_fleet_version_and_writes_the_password(hass, world, manifest) -> None:
    kitchen = world.add("0a1fc3", "1.0.9", on_fleet=True)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "c", CONF_SHARED_SECRET: "s"})
    entry.add_to_hass(hass)
    backend = Backend()
    updater = AutoUpdater(hass, entry, backend)
    await updater.async_start()

    result = await updater.async_check()
    await hass.async_block_till_done()
    updater.async_stop()
    updater.firmware.async_stop()

    assert result["firmware"]["satellites"] == {kitchen.satellite: "installed"}
    assert kitchen.passwords == ["eeee-ffff-gggg-hhhh"]
    assert backend.paths == ["/hub/update", "/hub/satellite-setup"]


# ── satellite_keys.py ────────────────────────────────────────────────────────


class FakeApi:
    """aioesphomeapi's APIClient: refuses the all-zeros key when the satellite has one."""

    has_key = False
    accepted: list[bytes] = []
    InvalidKey = type("InvalidEncryptionKeyAPIError", (Exception,), {})

    def __init__(self, host, port, password, noise_psk=None, client_info=None) -> None:
        assert noise_psk == "ZERO"

    async def connect(self, login=True) -> None:
        if FakeApi.has_key:
            raise FakeApi.InvalidKey()

    async def noise_encryption_set_key(self, key: bytes) -> bool:
        FakeApi.accepted.append(key)
        return True

    async def disconnect(self) -> None:
        pass


@pytest.fixture
def api(monkeypatch):
    module = types.ModuleType("aioesphomeapi")
    module.APIClient = FakeApi
    module.InvalidEncryptionKeyAPIError = FakeApi.InvalidKey
    module.ZERO_NOISE_PSK = "ZERO"
    monkeypatch.setitem(sys.modules, "aioesphomeapi", module)
    FakeApi.has_key, FakeApi.accepted = False, []
    return FakeApi


async def test_a_keyless_satellite_gets_the_entrys_key_and_the_entry_reloads(hass, api, monkeypatch) -> None:
    entry = MockConfigEntry(domain="esphome", data={"device_name": "auri-voice-631aba", "host": "h", "noise_psk": "abc="})
    entry.add_to_hass(hass)
    reloads: list[str] = []
    monkeypatch.setattr(hass.config_entries, "async_reload", lambda entry_id: _record(reloads, entry_id))

    assert await satellite_keys.async_resend_key(hass, entry) == satellite_keys.KEY_SET
    assert api.accepted == [b"abc="] and reloads == [entry.entry_id]


async def test_a_satellite_with_a_key_is_left_alone(hass, api, monkeypatch) -> None:
    entry = MockConfigEntry(domain="esphome", data={"device_name": "auri-voice-631aba", "host": "h", "noise_psk": "abc="})
    entry.add_to_hass(hass)
    reloads: list[str] = []
    monkeypatch.setattr(hass.config_entries, "async_reload", lambda entry_id: _record(reloads, entry_id))
    api.has_key = True

    assert await satellite_keys.async_resend_key(hass, entry) == satellite_keys.HAS_KEY
    assert api.accepted == [] and reloads == []  # no reconfigure flow open: nothing to do


async def test_an_entry_without_a_key_sends_nothing(hass, api) -> None:
    entry = MockConfigEntry(domain="esphome", data={"device_name": "auri-voice-631aba", "host": "h"})
    entry.add_to_hass(hass)

    assert await satellite_keys.async_resend_key(hass, entry) == satellite_keys.NO_KEY_IN_ENTRY


async def _record(calls: list[str], entry_id: str) -> bool:
    calls.append(entry_id)
    return True
