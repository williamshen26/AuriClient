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
    unknown_fields,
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


# What Auri saved on the user's hub for "notify me 30 minutes before any calendar event" (found 2026-12-09): the
# notification said "时间：" with nothing after it, as a calendar trigger's event has start, not start_time.
CALENDAR_NOTICE = {
    "alias": "Calendar Event Notification 30 Minutes Before",
    "description": "Send a push notification 30 minutes before any calendar event starts.",
    "mode": "single",
    "triggers": [{"platform": "calendar", "entity_id": "calendar.home_calendar", "event": "start", "offset": "-00:30:00"}],
    "actions": [{
        "action": "notify.notify",
        "data": {
            "title": "日程提醒: {{ trigger.calendar_event.summary }}",
            "message": "事件详情：{{ trigger.calendar_event.description | default('无详细描述', true) }}\n"
                       "时间：{{ trigger.calendar_event.start_time }}\n"
                       "地点：{{ trigger.calendar_event.location | default('无', true) }}",
        },
    }],
}


def test_a_calendar_field_that_does_not_exist_goes_back_with_the_real_ones() -> None:
    fields = unknown_fields(CALENDAR_NOTICE)
    retry = automation_retry("add_automation", [], [], fields)

    assert fields == [
        "trigger.calendar_event has no start_time: it has all_day, description, end, location, recurrence_id, rrule, "
        "start, status, summary, uid."
    ]
    assert "A template reads a field that doesn't exist" in retry
    assert retry.endswith("Then call add_automation again with the fixed automation.")


def test_the_fixed_calendar_notice_passes() -> None:
    message = "时间：{{ as_timestamp(trigger.calendar_event.start) | timestamp_custom('%H:%M') }}"
    fixed = {**CALENDAR_NOTICE, "actions": [{"action": "notify.notify", "data": {"message": message}}]}

    assert unknown_fields(fixed) == []


def test_brackets_and_dict_methods_are_read_too() -> None:
    config = {**CALENDAR_NOTICE, "actions": [{"action": "notify.notify", "data": {"message": (
        "{{ trigger['calendar_event']['begin'] }} {{ trigger.calendar_event.get('start') }}"
    )}}]}

    assert unknown_fields(config) == [
        "trigger.calendar_event has no begin: it has all_day, description, end, location, recurrence_id, rrule, "
        "start, status, summary, uid."
    ]


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        ("{{ trigger.to_state.attribute.brightness }}", "trigger.to_state has no attribute:"),
        ("{{ trigger.new_state.state }}", "trigger has no new_state:"),
        ("{{ trigger.to_state.value }}", "trigger.to_state has no value:"),
        ("{% if trigger.from_state.status == 'on' %}x{% endif %}", "trigger.from_state has no status:"),
    ],
)
def test_state_trigger_fields(template: str, problem: str) -> None:
    config = {
        "triggers": [{"trigger": "state", "entity_id": "binary_sensor.door", "to": "on"}],
        "conditions": [{"condition": "template", "value_template": template}],
        "actions": [{"action": "notify.notify", "data": {"message": "hi"}}],
    }

    [sentence] = unknown_fields(config)
    assert sentence.startswith(problem)


def test_real_state_trigger_fields_pass() -> None:
    config = {
        "triggers": [{"trigger": "state", "entity_id": "sensor.temp"}],
        "actions": [{"action": "notify.notify", "data": {"message": (
            "{{ trigger.to_state.name }} is {{ trigger.to_state.state }} {{ trigger.to_state.attributes.unit_of_measurement }}"
            " (was {{ trigger.from_state.state }}, {{ trigger.to_state.last_changed.isoformat() }}) {{ trigger.id }}"
            " {{ trigger.entity_id }} {{ trigger.for }}"
        )}}],
    }

    assert unknown_fields(config) == []


def test_a_field_is_fine_when_any_trigger_has_it() -> None:
    config = {
        "triggers": [
            {"trigger": "state", "entity_id": "binary_sensor.door"},
            {"trigger": "time", "at": "07:00:00"},
        ],
        "actions": [{"action": "notify.notify", "data": {"message": "{{ trigger.now }} {{ trigger.to_state.state }}"}}],
    }

    assert unknown_fields(config) == []


def test_an_unknown_trigger_platform_is_not_checked() -> None:
    config = {
        "triggers": [{"trigger": "device", "device_id": "abc", "domain": "zha", "type": "remote_button_short_press"}],
        "actions": [{"action": "notify.notify", "data": {"message": "{{ trigger.anything.at_all }}"}}],
    }

    assert unknown_fields(config) == []


def test_data_whose_shape_depends_on_what_came_in_is_not_checked() -> None:
    config = {
        "triggers": [{"trigger": "webhook", "webhook_id": "x"}, {"trigger": "event", "event_type": "my_event"}],
        "actions": [{"action": "notify.notify", "data": {"message": (
            "{{ trigger.json.anything.deep }} {{ trigger.event.data.whatever }} {{ trigger.query.q }}"
        )}}],
    }

    assert unknown_fields(config) == []


def test_device_states_in_templates() -> None:
    config = {
        "triggers": [{"trigger": "time", "at": "07:00:00"}],
        "actions": [{"action": "notify.notify", "data": {"message": (
            "{{ states.sensor.outside.value }} {{ states.sensor.outside.state }} {{ states.sensor.outside.attributes.x }}"
            " {{ states('sensor.outside') }}"
        )}}],
    }

    assert unknown_fields(config) == [
        "states.sensor.outside has no value: it has as_dict, attributes, context, domain, entity_id, last_changed, "
        "last_changed_timestamp, last_reported, last_reported_timestamp, last_updated, last_updated_timestamp, name, "
        "object_id, state, state_with_unit."
    ]


def test_a_template_with_a_syntax_error_is_left_to_home_assistant() -> None:
    config = {**CALENDAR_NOTICE, "actions": [{"action": "notify.notify", "data": {"message": "{{ trigger.calendar_event.start_time"}}]}

    assert unknown_fields(config) == []


def test_all_three_at_once() -> None:
    retry = automation_retry(
        "update_automation",
        [("light.turn_off", "switch.kitchen_light")],
        ["x.y"],
        unknown_fields(CALENDAR_NOTICE),
    )

    assert retry.index("use switch.turn_off") < retry.index("x.y isn't an entity") < retry.index("has no start_time")
    assert retry.endswith("Then call update_automation again with the fixed automation.")
