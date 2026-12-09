"""The household when someone signs in with a login that isn't their own (memory/identity.py, 2026-12-08).

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from homeassistant.core import HomeAssistant  # noqa: E402

from custom_components.hey_auri_client.bookings.automatic_mode import stay_context  # noqa: E402
from custom_components.hey_auri_client.const import CONF_MEMORY_LOGIN_PEOPLE  # noqa: E402
from custom_components.hey_auri_client.memory.identity import async_resolve_speaker, household_persons  # noqa: E402


@pytest.fixture
def home(hass: HomeAssistant) -> None:
    for name, user_id in (("Admin", "a"), ("Will", "w"), ("Mia", None)):
        hass.states.async_set(f"person.{name.lower()}", "not_home", {"friendly_name": name, "user_id": user_id})


@pytest.mark.parametrize(
    ("login_people", "household"),
    [
        (None, {"Admin", "Will", "Mia"}),
        ({"a": "person.will"}, {"Will", "Mia"}),  # Will signs in as admin
        ({"a": "person.mia"}, {"Will", "Mia"}),  # someone without a login of their own
        ({"a": "not_a_person"}, {"Will", "Mia"}),
        ({"a": "shared"}, {"Admin", "Will", "Mia"}),
        ({"a": "person.gone"}, {"Admin", "Will", "Mia"}),  # removed from Home Assistant: the login is its own person's
        ({"a": "person.admin"}, {"Admin", "Will", "Mia"}),
        ({"a": "person.will", "w": "person.admin"}, {"Admin", "Will", "Mia"}),  # swapped: nobody is lost
        ({"a": "person.will", "w": "person.mia"}, {"Will", "Mia"}),
        ({"a": "person.will", "w": "not_a_person"}, {"Admin", "Mia"}),
    ],
)
def test_a_login_someone_else_uses_isnt_one_more_person(hass: HomeAssistant, home, login_people, household) -> None:
    assert {person["name"] for person in household_persons(hass, login_people)} == household


async def test_its_speaker_is_who_uses_it(hass: HomeAssistant, home) -> None:
    user = await hass.auth.async_create_user("Admin")

    speaker = await async_resolve_speaker(
        hass, user_id=user.id, device_id=None, area=None, login_people={user.id: "person.will"}
    )

    assert (speaker.source, speaker.name) == ("ha_user", "Will")


@pytest.mark.parametrize(("used_by", "someone_home"), [("person.will", True), ("not_a_person", False)])
def test_automatic_mode_still_counts_the_phone_tracked_with_that_login(
    hass: HomeAssistant, home, used_by, someone_home
) -> None:
    hass.states.async_set("person.admin", "home", {"friendly_name": "Admin", "user_id": "a"})

    stay = stay_context(hass, {CONF_MEMORY_LOGIN_PEOPLE: {"a": used_by}})

    assert stay["household_home"] is someone_home
