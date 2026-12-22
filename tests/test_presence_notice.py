"""The Repairs notice for a phone tracked on a person whose login is Not a person (bookings/presence_notice.py, 2026-12-18).

Found on a hub set to Automatic: the owner's phone was tracked on the Admin person, Admin's login was
Not a person (its name looks like a service's), so nobody counted as home and Auri stayed in guest mode.

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import issue_registry as ir  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.hey_auri_client.bookings.automatic_mode import stay_context  # noqa: E402
from custom_components.hey_auri_client.bookings.presence_notice import (  # noqa: E402
    CONF_PRESENCE_NOT_A_PERSON_KEPT,
    TRACKED_NOT_A_PERSON_ISSUE,
    update_presence_issue,
)
from custom_components.hey_auri_client.const import CONF_MEMORY_LOGIN_PEOPLE, DOMAIN  # noqa: E402
from custom_components.hey_auri_client.repairs import TrackedNotAPersonRepairFlow, async_create_fix_flow  # noqa: E402


@pytest.fixture
async def home(hass: HomeAssistant) -> dict[str, str]:
    """Admin (the owner's phone tracked on it, at home), William (an old phone, away), Lillian (away)."""
    admin = await hass.auth.async_create_user("Admin")
    will = await hass.auth.async_create_user("William")
    hass.states.async_set("device_tracker.phone_2", "home", {"friendly_name": "Shen iPhone 2"})
    hass.states.async_set("device_tracker.phone_old", "not_home", {"friendly_name": "Shen iPhone"})
    hass.states.async_set(
        "person.admin", "home", {"friendly_name": "Admin", "user_id": admin.id, "device_trackers": ["device_tracker.phone_2"]}
    )
    hass.states.async_set(
        "person.william", "not_home", {"friendly_name": "William", "user_id": will.id, "device_trackers": ["device_tracker.phone_old"]}
    )
    hass.states.async_set("person.lillian", "not_home", {"friendly_name": "Lillian", "device_trackers": []})
    return {"admin": admin.id, "will": will.id}


def _entry(hass: HomeAssistant, options: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, options=options)
    entry.add_to_hass(hass)
    return entry


def _issue(hass: HomeAssistant, entry: MockConfigEntry):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{TRACKED_NOT_A_PERSON_ISSUE}_{entry.entry_id}")


async def test_an_automatic_home_hears_that_a_phone_is_ignored(hass: HomeAssistant, home) -> None:
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {home["admin"]: "not_a_person"}})
    assert stay_context(hass, entry.options)["household_home"] is False  # the bug the notice is for

    update_presence_issue(hass, entry, "auto")

    issue = _issue(hass, entry)
    assert issue is not None and issue.is_fixable
    assert issue.translation_placeholders == {"persons": "Admin (Shen iPhone 2)"}


@pytest.mark.parametrize(
    ("mode", "options"),
    [
        ("owner", {"login": "not_a_person"}),  # presence only matters for Automatic
        ("guest", {"login": "not_a_person"}),
        (None, {"login": "not_a_person"}),  # the account's mode not heard yet
        ("auto", {"login": "person.william"}),  # the phone counts already
        ("auto", {}),
        ("auto", {"login": "not_a_person", "kept": True}),  # someone said Not a person is right
    ],
)
async def test_no_notice_when_nothing_is_ignored(hass: HomeAssistant, home, mode, options) -> None:
    built: dict = {}
    if "login" in options:
        built[CONF_MEMORY_LOGIN_PEOPLE] = {home["admin"]: options["login"]}
    if options.get("kept"):
        built[CONF_PRESENCE_NOT_A_PERSON_KEPT] = [home["admin"]]
    entry = _entry(hass, built)

    update_presence_issue(hass, entry, mode)

    assert _issue(hass, entry) is None


async def test_no_notice_for_a_service_without_phones(hass: HomeAssistant, home) -> None:
    mqtt = await hass.auth.async_create_user("MQTT-user")
    hass.states.async_set("person.mqtt_user", "unknown", {"friendly_name": "MQTT-user", "user_id": mqtt.id, "device_trackers": []})
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {mqtt.id: "not_a_person", home["admin"]: "person.william"}})

    update_presence_issue(hass, entry, "auto")

    assert _issue(hass, entry) is None


async def _fix(hass: HomeAssistant, entry: MockConfigEntry, answer: str) -> dict:
    flow = await async_create_fix_flow(hass, f"{TRACKED_NOT_A_PERSON_ISSUE}_{entry.entry_id}", {"entry_id": entry.entry_id})
    assert isinstance(flow, TrackedNotAPersonRepairFlow)
    flow.hass = hass
    form = await flow.async_step_init()
    assert form["type"] == "form" and form["step_id"] == "who"
    assert form["description_placeholders"] == {"persons": "Admin (Shen iPhone 2)"}
    (field,) = form["data_schema"].schema
    assert str(field) == "Admin"
    done = await flow.async_step_who({"Admin": answer})
    assert done["type"] == "create_entry"
    return dict(entry.options)


async def test_choosing_who_uses_it_makes_the_phone_count(hass: HomeAssistant, home) -> None:
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {home["admin"]: "not_a_person"}})
    update_presence_issue(hass, entry, "auto")

    options = await _fix(hass, entry, "person.william")

    assert options[CONF_MEMORY_LOGIN_PEOPLE] == {home["admin"]: "person.william"}
    assert stay_context(hass, options)["household_home"] is True
    update_presence_issue(hass, entry, "auto")
    assert _issue(hass, entry) is None


async def test_its_own_person_counts_too(hass: HomeAssistant, home) -> None:
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {home["admin"]: "not_a_person", home["will"]: "shared"}})

    options = await _fix(hass, entry, "own")

    assert options[CONF_MEMORY_LOGIN_PEOPLE] == {home["will"]: "shared"}
    assert stay_context(hass, options)["household_home"] is True


async def test_keeping_not_a_person_stops_the_notice(hass: HomeAssistant, home) -> None:
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {home["admin"]: "not_a_person"}})

    options = await _fix(hass, entry, "keep")

    assert options[CONF_MEMORY_LOGIN_PEOPLE] == {home["admin"]: "not_a_person"}
    assert options[CONF_PRESENCE_NOT_A_PERSON_KEPT] == [home["admin"]]
    update_presence_issue(hass, entry, "auto")
    assert _issue(hass, entry) is None


async def test_answered_elsewhere_closes_the_form(hass: HomeAssistant, home) -> None:
    entry = _entry(hass, {CONF_MEMORY_LOGIN_PEOPLE: {home["admin"]: "person.william"}})
    flow = await async_create_fix_flow(hass, f"{TRACKED_NOT_A_PERSON_ISSUE}_{entry.entry_id}", {"entry_id": entry.entry_id})
    flow.hass = hass

    result = await flow.async_step_init()

    assert result["type"] == "abort" and result["reason"] == "answered"
