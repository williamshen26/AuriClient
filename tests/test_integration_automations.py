"""Automations through Auri: what Auri can read of them, and what it can save.

- add_automation and update_automation send back an action aimed at an entity of another domain, and save nothing
  (the cases themselves are in tests/test_automation_check.py).
- get_automation_metadata_service lists the automations as before; with ids it gives their triggers, conditions and
  actions (plan auri-automation-details.md).

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

pytest.importorskip("pytest_homeassistant_custom_component.common")

from pytest_homeassistant_custom_component.common import async_mock_service  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.hey_auri_client.conversation.custom_services.automation_services import (  # noqa: E402
    AutomationToolService,
    add_automation_from_yaml,
    update_automation_from_yaml,
)

KITCHEN_OFF = {
    "alias": "Turn off kitchen light when unoccupied",
    "description": "Turns off the kitchen light when the kitchen motion sensor no longer detects occupancy.",
    "triggers": [{"trigger": "state", "entity_id": "binary_sensor.kitchen_motion_occupancy", "from": "on", "to": "off"}],
    "actions": [{"action": "light.turn_off", "target": {"entity_id": "switch.kitchen_light"}}],
}
KITCHEN_OFF_FIXED = {**KITCHEN_OFF, "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.kitchen_light"}}]}
PORCH = {
    "id": "1700000000002",
    "alias": "Porch light on motion",
    "description": "Turns on the porch light for 5 minutes when someone moves on the porch in the evening.",
    "mode": "single",
    "triggers": [{"trigger": "state", "entity_id": "binary_sensor.porch_motion", "to": "on"}],
    "conditions": [{"condition": "time", "after": "18:00:00"}],
    "actions": [
        {"action": "light.turn_on", "target": {"entity_id": "light.porch"}},
        {"delay": {"minutes": 5}},
        {"action": "light.turn_off", "target": {"entity_id": "light.porch"}},
    ],
}
KITCHEN_SAVED = {"id": "1700000000003", **KITCHEN_OFF}


@pytest.fixture
async def saved(hass: HomeAssistant, tmp_path: Path) -> None:
    """The porch and kitchen automations in automations.yaml and running, as Home Assistant loads them."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "automations.yaml").write_text(yaml.safe_dump([PORCH, KITCHEN_SAVED]), encoding="utf-8")
    assert await async_setup_component(hass, "automation", {"automation": [PORCH, KITCHEN_SAVED]})
    await hass.async_block_till_done()


async def test_the_list_is_as_before(hass: HomeAssistant, saved: None) -> None:
    result = await AutomationToolService(hass).get_automation_metadata({})

    porch = next(item for item in result["automation_metadata"] if item["name"] == "Porch light on motion")
    assert result["success"] is True
    assert porch == {"entity_id": "automation.porch_light_on_motion", "name": "Porch light on motion",
                     "description": PORCH["description"], "unique_id": "1700000000002", "enabled": True}


async def test_with_ids_its_triggers_conditions_and_actions(hass: HomeAssistant, saved: None) -> None:
    result = await AutomationToolService(hass).get_automation_metadata({"ids": ["1700000000002"]})

    (porch,) = result["automations"]
    assert result["success"] is True and "not_found" not in result
    assert porch["unique_id"] == "1700000000002" and porch["entity_id"] == "automation.porch_light_on_motion"
    assert porch["enabled"] is True and porch["last_triggered"] is None
    assert porch["triggers"] == PORCH["triggers"] and porch["conditions"] == PORCH["conditions"]
    assert porch["actions"] == PORCH["actions"] and porch["mode"] == "single"


async def test_an_entity_id_or_a_number_finds_it_too(hass: HomeAssistant, saved: None) -> None:
    result = await AutomationToolService(hass).get_automation_metadata(
        {"ids": ["automation.turn_off_kitchen_light_when_unoccupied", 1700000000002]}
    )

    assert [item["unique_id"] for item in result["automations"]] == ["1700000000003", "1700000000002"]
    assert result["automations"][0]["actions"] == KITCHEN_OFF["actions"]  # light.turn_off on the switch, as saved


async def test_a_name_isnt_an_id(hass: HomeAssistant, saved: None) -> None:
    result = await AutomationToolService(hass).get_automation_metadata({"ids": ["Porch light on motion"]})

    assert result["automations"] == [] and result["not_found"] == ["Porch light on motion"]
    assert "unique_id" in result["note"]


async def test_at_most_ten_at_once(hass: HomeAssistant, saved: None) -> None:
    ids = ["1700000000002", *(f"x{number}" for number in range(11))]

    result = await AutomationToolService(hass).get_automation_metadata({"ids": ids})

    assert len(result["automations"]) == 1 and len(result["not_found"]) == 9
    assert result["more"].startswith("Only the first 10 ids were read")


async def test_when_it_last_ran_in_local_time(hass: HomeAssistant, saved: None) -> None:
    await hass.config.async_set_time_zone("America/Phoenix")  # UTC-7 all year
    state = hass.states.get("automation.porch_light_on_motion")
    hass.states.async_set(state.entity_id, "on", {**state.attributes, "last_triggered": datetime(2026, 12, 5, 4, 53, 14, tzinfo=UTC)})

    result = await AutomationToolService(hass).get_automation_metadata({"ids": ["1700000000002"]})

    assert result["automations"][0]["last_triggered"] == "2026-12-04T21:53:14-07:00"


@pytest.fixture
async def automations_file(hass: HomeAssistant, tmp_path: Path) -> Path:
    """An empty automations.yaml, and the kitchen's switch and motion sensor."""
    hass.config.config_dir = str(tmp_path)
    async_mock_service(hass, "automation", "reload")
    hass.states.async_set("switch.kitchen_light", "on")
    hass.states.async_set("binary_sensor.kitchen_motion_occupancy", "off")
    return tmp_path / "automations.yaml"


async def test_add_sends_it_back_and_saves_nothing(hass: HomeAssistant, automations_file: Path) -> None:
    result = await add_automation_from_yaml(hass, yaml.safe_dump(KITCHEN_OFF))

    assert result["success"] is False
    assert "light.turn_off does nothing to switch.kitchen_light: use switch.turn_off." in result["retry"]
    assert not automations_file.exists()


async def test_add_saves_the_fixed_one(hass: HomeAssistant, automations_file: Path) -> None:
    assert await add_automation_from_yaml(hass, yaml.safe_dump(KITCHEN_OFF_FIXED)) == {"success": True}

    (saved,) = yaml.safe_load(automations_file.read_text(encoding="utf-8"))
    assert saved["actions"] == KITCHEN_OFF_FIXED["actions"]


async def test_update_sends_it_back_and_keeps_the_old_one(hass: HomeAssistant, automations_file: Path) -> None:
    automations_file.write_text(yaml.safe_dump([{"id": "1", **KITCHEN_OFF_FIXED}]), encoding="utf-8")
    before = automations_file.read_text(encoding="utf-8")

    result = await update_automation_from_yaml(hass, "1", yaml.safe_dump(KITCHEN_OFF))

    assert result["success"] is False
    assert result["retry"].endswith("Then call update_automation again with the fixed automation.")
    assert automations_file.read_text(encoding="utf-8") == before


async def test_add_sends_back_an_entity_the_home_doesnt_have(hass: HomeAssistant, automations_file: Path) -> None:
    made_up = {**KITCHEN_OFF_FIXED, "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.garage_light"}}]}

    result = await add_automation_from_yaml(hass, yaml.safe_dump(made_up))

    assert result["success"] is False
    assert "switch.garage_light isn't an entity in this home" in result["retry"]
    assert not automations_file.exists()


async def test_add_sends_back_a_field_a_template_reads_that_doesnt_exist(
    hass: HomeAssistant, automations_file: Path
) -> None:
    """Found on the user's hub 2026-12-09: the notification's time was empty (start_time; a calendar event has start)."""
    notice = {
        "alias": "Kitchen light notice",
        "description": "Tells the phone when the kitchen light changes.",
        "triggers": [{"trigger": "state", "entity_id": "switch.kitchen_light"}],
        "actions": [{"action": "notify.notify", "data": {"message": "Now {{ trigger.to_state.value }}"}}],
    }

    result = await add_automation_from_yaml(hass, yaml.safe_dump(notice))

    assert result["success"] is False
    assert "trigger.to_state has no value: it has " in result["retry"]
    assert not automations_file.exists()

    notice["actions"][0]["data"]["message"] = "Now {{ trigger.to_state.state }}"
    assert await add_automation_from_yaml(hass, yaml.safe_dump(notice)) == {"success": True}


async def test_update_may_keep_an_entity_that_was_removed(hass: HomeAssistant, automations_file: Path) -> None:
    """As on the user's hub now: the kitchen switch left Home Assistant, and its automation can still be fixed."""
    automations_file.write_text(yaml.safe_dump([{"id": "1", **KITCHEN_OFF}]), encoding="utf-8")
    hass.states.async_remove("switch.kitchen_light")

    assert await update_automation_from_yaml(hass, "1", yaml.safe_dump(KITCHEN_OFF_FIXED)) == {"success": True}


async def test_update_fixes_the_kitchen_one(hass: HomeAssistant, automations_file: Path) -> None:
    """What the user's hub needs: the saved light.turn_off becomes switch.turn_off."""
    automations_file.write_text(yaml.safe_dump([{"id": "1", **KITCHEN_OFF}]), encoding="utf-8")

    assert await update_automation_from_yaml(hass, "1", yaml.safe_dump(KITCHEN_OFF_FIXED)) == {"success": True}

    (saved,) = yaml.safe_load(automations_file.read_text(encoding="utf-8"))
    assert saved["id"] == "1" and saved["actions"] == KITCHEN_OFF_FIXED["actions"]


@pytest.mark.parametrize(
    ("config", "starts"),
    [("alias: [unclosed", "Invalid automation YAML"), ("alias: No triggers\ndescription: x\nactions: []\n", "Invalid automation config")],
)
async def test_update_sends_a_broken_config_back_instead_of_failing_the_turn(
    hass: HomeAssistant, automations_file: Path, config: str, starts: str
) -> None:
    automations_file.write_text(yaml.safe_dump([{"id": "1", **KITCHEN_OFF_FIXED}]), encoding="utf-8")

    result = await update_automation_from_yaml(hass, "1", config)

    assert result["success"] is False and result["retry"].startswith(starts)
