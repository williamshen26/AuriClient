"""Automations that can't work go back to the model (automation_check.py): an action aimed at an entity of another
domain, or an entity the home doesn't have.

Pure: runs anywhere. tests/test_integration_automations.py checks the same through add_automation and update_automation
in Home Assistant.
"""
from __future__ import annotations

import pytest

from custom_components.hey_auri_client.conversation.custom_services.automation_check import (
    automation_retry,
    domain_mismatches,
    unknown_entities,
)

# What Auri saved on the user's hub for "turn off the light when no motion is detected in kitchen" (found 2026-12-04).
KITCHEN_OFF = {
    "alias": "Turn off kitchen light when unoccupied",
    "description": "Turns off the kitchen light when the kitchen motion sensor no longer detects occupancy.",
    "triggers": [{"platform": "state", "entity_id": "binary_sensor.kitchen_motion_occupancy", "from": "on", "to": "off"}],
    "actions": [{"target": {"entity_id": "switch.kitchen_light"}, "action": "light.turn_off"}],
}


def test_a_light_action_on_a_switch_goes_back_with_the_switch_action() -> None:
    mismatches = domain_mismatches(KITCHEN_OFF)
    retry = automation_retry("add_automation", mismatches)

    assert mismatches == [("light.turn_off", "switch.kitchen_light")]
    assert retry.startswith("Not saved. An action only acts on entities of its own domain.")
    assert "light.turn_off does nothing to switch.kitchen_light: use switch.turn_off." in retry
    assert retry.endswith("Then call add_automation again with the fixed automation.")


def test_the_right_action_passes() -> None:
    fixed = {**KITCHEN_OFF, "actions": [{"target": {"entity_id": "switch.kitchen_light"}, "action": "switch.turn_off"}]}

    assert domain_mismatches(fixed) == []


@pytest.mark.parametrize(
    "step",
    [
        {"service": "light.turn_off", "entity_id": "switch.kitchen_light"},  # the older keys
        {"action": "light.turn_off", "data": {"entity_id": ["switch.kitchen_light"]}},
        {"action": "light.turn_off", "target": {"entity_id": "light.kitchen_island, switch.kitchen_light"}},
        {"action": "light.turn_off", "target": {"entity_id": ["light.kitchen_island", "switch.kitchen_light"]}},
    ],
)
def test_every_way_of_naming_the_entity(step: dict) -> None:
    """Under the older top-level "action" key too; only the switch is wrong when a light is named with it."""
    assert domain_mismatches({"action": [step]}) == [("light.turn_off", "switch.kitchen_light")]


def test_actions_nested_in_choose_if_parallel_repeat_and_sequence() -> None:
    def off(entity_id: str) -> dict:
        return {"action": "light.turn_off", "target": {"entity_id": entity_id}}

    config = {"actions": [
        {"choose": [{"conditions": [], "sequence": [off("switch.a")]}], "default": [off("switch.b")]},
        {"if": [{"condition": "state", "entity_id": "switch.c", "state": "on"}], "then": off("switch.d"), "else": [off("switch.e")]},
        {"parallel": [{"sequence": [off("switch.f")]}, off("switch.g")]},
        {"repeat": {"count": 2, "sequence": [off("switch.h")]}},
        {"sequence": [off("switch.i")]},
    ]}

    found = sorted(entity_id for _, entity_id in domain_mismatches(config))

    assert found == ["switch.a", "switch.b", "switch.d", "switch.e", "switch.f", "switch.g", "switch.h", "switch.i"]


@pytest.mark.parametrize(
    "step",
    [
        {"action": "homeassistant.turn_off", "target": {"entity_id": "switch.kitchen_light"}},  # works on any entity
        {"action": "logbook.log", "data": {"name": "Kitchen", "message": "off", "entity_id": "switch.kitchen_light"}},
        {"action": "notify.mobile_app_phone", "data": {"message": "The kitchen light is off"}},
        {"action": "light.turn_off", "target": {"entity_id": "{{ states('input_text.which_light') }}"}},  # a template
        {"action": "light.turn_off", "target": {"area_id": "kitchen"}},
        {"condition": "state", "entity_id": "switch.kitchen_light", "state": "on"},
        {"delay": {"minutes": 5}},
    ],
)
def test_what_is_left_alone(step: dict) -> None:
    assert domain_mismatches({"actions": [step]}) == []


def test_the_same_mistake_twice_is_named_once() -> None:
    step = {"action": "light.turn_off", "target": {"entity_id": "switch.kitchen_light"}}

    assert domain_mismatches({"actions": [step, step]}) == [("light.turn_off", "switch.kitchen_light")]


def test_not_a_config() -> None:
    assert domain_mismatches(None) == [] and domain_mismatches([KITCHEN_OFF]) == [] and domain_mismatches({}) == []


def test_what_to_use_instead() -> None:
    """The same action name when that domain has it (turn_on, turn_off, toggle); otherwise the domain's own actions."""
    retry = automation_retry("update_automation", [("light.turn_off", "cover.living_room_blinds"), ("switch.toggle", "fan.ceiling")])

    assert "light.turn_off does nothing to cover.living_room_blinds: use a cover action." in retry
    assert "switch.toggle does nothing to fan.ceiling: use fan.toggle." in retry
    assert retry.endswith("Then call update_automation again with the fixed automation.")


HOME = {"switch.kitchen_light", "binary_sensor.kitchen_motion_occupancy", "light.kitchen_island", "input_boolean.away"}


def test_an_entity_the_home_doesnt_have_goes_back_too() -> None:
    """The model once "fixed" light.turn_off on a switch by naming light.garage_light, which didn't exist."""
    moved = {**KITCHEN_OFF, "actions": [{"action": "light.turn_off", "target": {"entity_id": "light.kitchen_light"}}]}

    unknown = unknown_entities(moved, HOME.__contains__)
    retry = automation_retry("update_automation", domain_mismatches(moved), unknown)

    assert unknown == ["light.kitchen_light"]
    assert retry == (
        "Not saved. light.kitchen_light isn't an entity in this home: use entity ids from the list of entities. "
        "Then call update_automation again with the fixed automation."
    )


def test_triggers_and_conditions_are_checked_too() -> None:
    config = {
        "triggers": [{"trigger": "state", "entity_id": ["binary_sensor.kitchen_motion", "binary_sensor.kitchen_motion_occupancy"]}],
        "conditions": [{"condition": "or", "conditions": [{"condition": "state", "entity_id": "input_boolean.vacation", "state": "on"}]}],
        "actions": [
            {"if": [{"condition": "state", "entity_id": "input_boolean.away", "state": "off"}],
             "then": [{"action": "switch.turn_on", "target": {"entity_id": "switch.kitchen_light"}}]},
            {"action": "light.turn_on", "target": {"entity_id": "{{ 'light.' ~ room }}"}},  # a template: not checked
            {"action": "light.turn_off", "target": {"entity_id": "all"}},
        ],
    }

    assert unknown_entities(config, HOME.__contains__) == ["binary_sensor.kitchen_motion", "input_boolean.vacation"]


def test_an_update_may_keep_an_entity_that_was_removed() -> None:
    """The kitchen switch left Home Assistant (its firmware, 2026-11-30): its automations can still be changed."""
    home_without_the_switch = HOME - {"switch.kitchen_light"}
    fixed = {**KITCHEN_OFF, "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.kitchen_light"}}]}
    moved = {**fixed, "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.garage_light"}}]}

    assert unknown_entities(fixed, home_without_the_switch.__contains__, previous=KITCHEN_OFF) == []
    assert unknown_entities(fixed, home_without_the_switch.__contains__) == ["switch.kitchen_light"]  # a new automation
    assert unknown_entities(moved, home_without_the_switch.__contains__, previous=KITCHEN_OFF) == ["switch.garage_light"]


def test_both_at_once() -> None:
    retry = automation_retry("add_automation", [("light.turn_off", "switch.kitchen_light")], ["binary_sensor.kitchen_motion", "x.y"])

    assert "light.turn_off does nothing to switch.kitchen_light: use switch.turn_off." in retry
    assert "binary_sensor.kitchen_motion, x.y aren't entities in this home" in retry
    assert retry.endswith("Then call add_automation again with the fixed automation.")
