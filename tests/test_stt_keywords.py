"""The words speech-to-text is told to expect (speech_to_text/keywords.py): the home's people and pets, the guests'
name during a stay, "Auri", the areas and the devices exposed to Auri, in that order, cleaned for OpenAI.

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import area_registry as ar, entity_registry as er  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.hey_auri_client.const import CONF_GUEST_NAME, DATA_MEMORY, DOMAIN  # noqa: E402
from custom_components.hey_auri_client.speech_to_text import keywords  # noqa: E402
from custom_components.hey_auri_client.speech_to_text.keywords import (  # noqa: E402
    MAX_KEYWORDS,
    async_stt_keywords,
    clean_keyword,
    keyword_list,
)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def test_a_keyword_is_one_plain_line():
    # OpenAI refuses the whole session for "<", ">" or a line break in a keyword.
    assert clean_keyword("Kitchen <Light>") == "Kitchen Light"
    assert clean_keyword("Den\r\nLamp\t") == "Den Lamp"
    assert clean_keyword("  晓玲 ") == "晓玲"
    assert clean_keyword("x") == "" and clean_keyword("") == "" and clean_keyword(None) == ""
    assert clean_keyword("a" * 61) == ""


def test_the_list_keeps_the_order_each_word_once_and_a_limit():
    assert keyword_list([["Siobhan", "Mochi"], ["siobhan", "Auri"], ["Den", "DEN", "Den Lamp"]]) == [
        "Siobhan", "Mochi", "Auri", "Den", "Den Lamp"]
    long = keyword_list([["Siobhan"], [f"Device {index}" for index in range(1000)]])
    assert len(long) == MAX_KEYWORDS and long[0] == "Siobhan"  # names first, so a long home keeps them


class Memory:
    """Memory's roster: the household's people (Home Assistant's persons) then pets, each with its other names."""

    def household_roster(self) -> list[dict]:
        return [{"name": "Siobhan", "kind": "person", "aliases": ["希沃恩"]}, {"name": "Xiaoling", "kind": "person"},
                {"name": "Mochi", "kind": "pet", "aliases": ["麻糬"]}]


@pytest.fixture
async def home(hass: HomeAssistant):
    await async_setup_component(hass, "homeassistant", {})
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={CONF_GUEST_NAME: "Thandiwe"})
    entry.add_to_hass(hass)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {DATA_MEMORY: Memory()}
    hass.states.async_set("person.siobhan", "home", {"friendly_name": "Siobhan", "user_id": "u1"})
    hass.states.async_set("person.xiaoling", "not_home", {"friendly_name": "Xiaoling", "user_id": "u2"})
    areas = ar.async_get(hass)
    areas.async_create("Lanai", aliases={"Patio"})
    areas.async_create("Den")
    registry = er.async_get(hass)
    registry.async_get_or_create("light", "test", "nanoleaf", suggested_object_id="nanoleaf")
    # Entity aliases are a list since Home Assistant 2026.x, with a marker for the entity's own name.
    registry.async_update_entity("light.nanoleaf", aliases=[er.COMPUTED_NAME, "Lanai Light"])
    hass.states.async_set("light.nanoleaf", "on", {"friendly_name": "Nanoleaf"})
    hass.states.async_set("light.den_lamp", "off", {"friendly_name": "Den Lamp"})
    hass.states.async_set("switch.hidden_heater", "off", {"friendly_name": "Hidden Heater"})
    for entity_id in ("light.nanoleaf", "light.den_lamp"):
        async_expose_entity(hass, conversation.DOMAIN, entity_id, True)
    async_expose_entity(hass, conversation.DOMAIN, "switch.hidden_heater", False)
    return entry


async def test_the_homes_words_in_order(hass: HomeAssistant, home, monkeypatch) -> None:
    monkeypatch.setattr(keywords, "stay_active", lambda *args: False)

    words = async_stt_keywords(hass, home)

    # People and pets, each followed by its other names (a name said in Chinese needs its Chinese spelling), then Auri.
    assert words[:6] == ["Siobhan", "希沃恩", "Xiaoling", "Mochi", "麻糬", "Auri"]
    assert {"Lanai", "Patio", "Den"} <= set(words)  # areas and their aliases
    assert {"Nanoleaf", "Lanai Light", "Den Lamp"} <= set(words)  # exposed devices and their aliases
    assert words.index("Auri") < words.index("Lanai") < words.index("Nanoleaf")
    assert "Hidden Heater" not in words  # not exposed to Auri
    assert "Thandiwe" not in words  # no stay under way


async def test_the_guests_name_during_a_stay(hass: HomeAssistant, home, monkeypatch) -> None:
    monkeypatch.setattr(keywords, "stay_active", lambda *args: True)

    words = async_stt_keywords(hass, home)

    assert words.index("Thandiwe") < words.index("Auri")


async def test_without_memory_the_people_still_go_with_their_aliases(hass: HomeAssistant, home, monkeypatch) -> None:
    monkeypatch.setattr(keywords, "stay_active", lambda *args: False)
    hass.data[DOMAIN][home.entry_id] = {}
    # Registered (as Home Assistant's person integration does) so it can have aliases: the state goes first, or the
    # registry would pick another id.
    hass.states.async_remove("person.xiaoling")
    registry = er.async_get(hass)
    registry.async_get_or_create("person", "person", "xiaoling", suggested_object_id="xiaoling")
    registry.async_update_entity("person.xiaoling", aliases=[er.COMPUTED_NAME, "晓玲"])
    hass.states.async_set("person.xiaoling", "not_home", {"friendly_name": "Xiaoling", "user_id": "u2"})

    words = async_stt_keywords(hass, home)

    assert words[:4] == ["Siobhan", "Xiaoling", "晓玲", "Auri"]
