"""The words speech-to-text is told to expect: OpenAI's `keywords` hints, sent with every listening session.

Names are what speech-to-text writes wrong most. AuriServiceTest/stt_check/keywords_check.py (2026-12-05,
gpt-live-transcribe, made-up names in English and Chinese) got them right 38 times of 40 with a home's list and 17
without; "Auri" 4 of 4 against 0 ("Ari", "Owry"). No keyword turned up in 20 commands that didn't say one, and the
transcript came no later.

The list, in this order so a long one keeps the names: the household's people (Home Assistant's persons) and pets
(memory), each followed by its other names (a person's aliases in Home Assistant, memory's spellings), the guests'
name during a stay, "Auri", the areas (names and aliases), then the devices exposed to Auri (names and aliases).
A name said in another language needs its spelling there: told only "Vivian", gpt-live-transcribe wrote 薇薇安 right
5 times of 12 in Chinese sentences (维维安, 威威安), 10 of 12 told "薇薇安" too (stt_check/alias_check.py). OpenAI refuses the whole session for a keyword with "<", ">" or a line break, so those become
spaces here. It took 1,000 keywords and a 200-character one; this sends at most MAX_KEYWORDS of MAX_KEYWORD_CHARS.
"""
from __future__ import annotations

from collections.abc import Iterable
import logging
import re
from typing import Any

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.util import dt as dt_util

from ..bookings.guest_name import guest_name
from ..bookings.schedule import stay_active
from ..const import CONF_MEMORY_LOGIN_PEOPLE, DATA_MEMORY, DOMAIN
from ..memory.guest import CHECK_OUT_GRACE
from ..memory.identity import household_persons

_LOGGER = logging.getLogger(__name__)

ASSISTANT_NAME = "Auri"
MAX_KEYWORDS = 300
MAX_KEYWORD_CHARS = 60
# OpenAI refuses these in a keyword (with the session); tabs and other breaks go too, as spaces.
_REFUSED = re.compile(r"[<>\r\n\t\v\f  ]")


def clean_keyword(value: Any) -> str:
    """One keyword as OpenAI takes it, or "" when it's too short or too long to be a name."""
    text = " ".join(_REFUSED.sub(" ", str(value or "")).split())
    return text if 2 <= len(text) <= MAX_KEYWORD_CHARS else ""


def keyword_list(groups: Iterable[Iterable[Any]], limit: int = MAX_KEYWORDS) -> list[str]:
    """The groups' words in order, cleaned, each once (whatever its case), at most limit of them."""
    seen: set[str] = set()
    words: list[str] = []
    for group in groups:
        for value in group:
            word = clean_keyword(value)
            folded = word.casefold()
            if word and folded not in seen:
                seen.add(folded)
                words.append(word)
                if len(words) >= limit:
                    return words
    return words


@callback
def async_stt_keywords(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """This home's words for the next listening session (registries and memory's roster: nothing is fetched)."""
    options = entry.options
    registry = er.async_get(hass)
    # The household's people then pets, each followed by its other names: a person's Home Assistant aliases (where a
    # household writes "莉莉安" for Lillian) and memory's spellings. Without the Chinese spelling, a name said in
    # Chinese comes out in whichever characters speech-to-text guesses (AuriServiceTest/stt_check/alias_check.py).
    members: list[str] = []
    memory = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(DATA_MEMORY)
    if memory is not None:
        try:
            for member in memory.household_roster():
                members += [member["name"], *member.get("aliases", ())]
        except Exception as err:  # noqa: BLE001 (Home Assistant's persons still go)
            _LOGGER.debug("No household roster for speech-to-text's keywords: %s", err)
            members = []
    if not members:
        for person in household_persons(hass, options.get(CONF_MEMORY_LOGIN_PEOPLE)):
            entity = registry.async_get(person["entity_id"])
            members += [person["name"], *(alias for alias in (entity.aliases if entity else ()) if isinstance(alias, str))]
    guests: list[str] = []
    if stay_active(options, dt_util.now(), dt_util.get_default_time_zone(), CHECK_OUT_GRACE):
        guests = [guest_name(options)]
    areas: list[str] = []
    for area in ar.async_get(hass).async_list_areas():
        areas.append(area.name)
        areas.extend(alias for alias in area.aliases if isinstance(alias, str))
    devices: list[str] = []
    for state in hass.states.async_all():
        if not async_should_expose(hass, conversation.DOMAIN, state.entity_id):
            continue
        devices.append(state.name)
        entity = registry.async_get(state.entity_id)
        if entity is not None and entity.aliases:
            devices.extend(alias for alias in entity.aliases if isinstance(alias, str))
    return keyword_list([members, guests, [ASSISTANT_NAME], areas, devices])
