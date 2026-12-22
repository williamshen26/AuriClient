"""A Repairs notice for a phone tracked on a person whose login is marked Not a person.

Automatic mode is owner only while someone from the household is home
(automatic_mode.py), and a person whose login is marked Not a person under
Who uses each login doesn't count. When that person has phones tracked on it,
their being home is ignored, so the home can stay in guest mode with the
owner sitting in it. That happens when the owner's phone app signs in with a
login that was set to Not a person (an "Admin" login is, by its name).

The notice asks, for each such login, who uses it: a household member (it
then counts as them for presence and stays one person for memory), its own
person, or that Not a person is right (then it isn't asked again). Only for
an account set to Automatic, the one mode presence changes.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir, selector

from ..const import DOMAIN
from ..memory.config import CONF_MEMORY_LOGIN_PEOPLE
from ..memory.identity import LOGIN_NOT_A_PERSON, household_persons
from ..memory.logins import Login, names_text

TRACKED_NOT_A_PERSON_ISSUE = "tracked_not_a_person"
# Logins someone said are rightly Not a person although phones are tracked on their person.
CONF_PRESENCE_NOT_A_PERSON_KEPT = "presence_not_a_person_kept"
# The form's choices besides the household's persons.
KEEP = "keep"
OWN = "own"


def tracked_not_a_person(hass: HomeAssistant, options: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Persons with phones tracked whose login is marked Not a person (and not kept so), with the phones' names."""
    marked = {
        user_id
        for user_id, used_by in (options.get(CONF_MEMORY_LOGIN_PEOPLE) or {}).items()
        if used_by == LOGIN_NOT_A_PERSON
    }
    kept = set(options.get(CONF_PRESENCE_NOT_A_PERSON_KEPT) or ())
    found = []
    for state in hass.states.async_all("person"):
        user_id = state.attributes.get("user_id")
        trackers = [t for t in state.attributes.get("device_trackers") or () if isinstance(t, str)]
        if not user_id or user_id not in marked or user_id in kept or not trackers:
            continue
        phones = []
        for tracker in trackers:
            tracked = hass.states.get(tracker)
            phones.append(str(tracked.name) if tracked is not None else tracker)
        found.append(
            {
                "entity_id": state.entity_id,
                "name": str(state.attributes.get("friendly_name") or state.name),
                "user_id": user_id,
                "phones": phones,
            }
        )
    return found


def _issue_id(entry_id: str) -> str:
    return f"{TRACKED_NOT_A_PERSON_ISSUE}_{entry_id}"


def _describe(found: Sequence[Mapping[str, Any]]) -> str:
    """'Admin (Shen iPhone 2 and Shen iPhone 2 Apple Watch)'."""
    return names_text([f"{p['name']} ({names_text(p['phones'])})" for p in found])


@callback
def update_presence_issue(hass: HomeAssistant, entry: ConfigEntry, account_mode: str | None) -> None:
    """Raise the notice when an Automatic home ignores someone's tracked phone, or remove it."""
    found = tracked_not_a_person(hass, entry.options) if account_mode == "auto" else []
    if not found:
        async_delete_presence_issue(hass, entry.entry_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry.entry_id),
        data={"entry_id": entry.entry_id},
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=TRACKED_NOT_A_PERSON_ISSUE,
        translation_placeholders={"persons": _describe(found)},
    )


@callback
def async_delete_presence_issue(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the notice (deleting one that isn't there is fine)."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry_id))


def presence_form(
    hass: HomeAssistant, logins: Sequence[Login], options: Mapping[str, Any]
) -> tuple[vol.Schema, str, list[Login]]:
    """One question per login in the notice: who uses it. Also the notice's text and the logins asked about."""
    found = tracked_not_a_person(hass, options)
    by_user = {p["user_id"]: p for p in found}
    asked = [login for login in logins if login.user_id in by_user]
    people = household_persons(hass, options.get(CONF_MEMORY_LOGIN_PEOPLE))  # without Not a person logins
    fields: dict[Any, Any] = {}
    for login in asked:
        person = by_user[login.user_id]
        choices = [
            *(
                selector.SelectOptionDict(value=p["entity_id"], label=f"{p['name']}: their phone app signs in with it")
                for p in people
                if p["entity_id"] != person["entity_id"]
            ),
            selector.SelectOptionDict(value=OWN, label=f"{person['name']}: a household member of their own"),
            selector.SelectOptionDict(value=KEEP, label="Not a person: leave it, it isn't anyone's phone"),
        ]
        fields[vol.Required(login.label, default=choices[0]["value"])] = selector.SelectSelector(
            selector.SelectSelectorConfig(options=choices, mode=selector.SelectSelectorMode.DROPDOWN)
        )
    return vol.Schema(fields), _describe([by_user[login.user_id] for login in asked]), asked


def presence_answers(asked: Sequence[Login], user_input: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
    """The options with the answers: a household member uses the login, it's its own person's, or Not a person stays."""
    login_people = dict(options.get(CONF_MEMORY_LOGIN_PEOPLE) or {})
    kept = list(options.get(CONF_PRESENCE_NOT_A_PERSON_KEPT) or ())
    for login in asked:
        answer = str(user_input.get(login.label) or "")
        if answer == KEEP:
            if login.user_id not in kept:
                kept.append(login.user_id)
        elif answer == OWN:
            login_people.pop(login.user_id, None)
        elif answer.startswith("person."):
            login_people[login.user_id] = answer
    updated = {**options, CONF_MEMORY_LOGIN_PEOPLE: login_people}
    if kept:
        updated[CONF_PRESENCE_NOT_A_PERSON_KEPT] = sorted(kept)
    return updated
