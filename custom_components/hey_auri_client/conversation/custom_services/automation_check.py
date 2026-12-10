"""Automations Home Assistant saves but that can't work: an action aimed at an entity of another domain, such as
light.turn_off on switch.kitchen_light, or an entity the home doesn't have.

Home Assistant saves both without complaint, and then the automation does nothing when it runs. Auri wrote the first
for "turn off the light when no motion is detected in kitchen" (found 2026-12-04): the kitchen light is a Kasa switch,
switch.kitchen_light. Asked to fix one like it, the model once moved it to light.garage_light, which didn't exist (prompt
bench, plan auri-automation-details.md). add_automation and update_automation send these back to the model to fix
before anything is saved.

It also reads the automation's templates for fields that don't exist, such as trigger.calendar_event.start_time
(found 2026-12-09: Auri's "notify me 30 minutes before any calendar event" sent "时间：" with nothing after it, as a
calendar trigger's event has start, not start_time). Jinja renders a missing field as empty text, so Home Assistant
can't tell either. The fields come from Home Assistant's own triggers (TRIGGER_FIELDS); a trigger platform not listed
there, and anything below a field whose shape depends on the data (attributes, json, event data), isn't checked.

This module is pure (no Home Assistant imports), so AuriServiceTest's prompt bench can load it to answer the same way.
"""
from __future__ import annotations

from typing import Any, Callable, Iterator

try:  # Home Assistant always has Jinja; anywhere without it the field check is skipped.
    from jinja2 import Environment, nodes
    from jinja2.exceptions import TemplateSyntaxError
except ImportError:  # pragma: no cover
    Environment = None  # type: ignore[assignment,misc]

# Domains whose actions act only on that domain's own entities. Every other domain is left alone: homeassistant.*
# works on any entity, and notify, tts, logbook and integrations' own actions take entities of other domains.
ENTITY_DOMAINS = frozenset({
    "alarm_control_panel", "automation", "button", "calendar", "camera", "climate", "counter", "cover", "fan",
    "humidifier", "input_boolean", "input_button", "input_datetime", "input_number", "input_select", "input_text",
    "lawn_mower", "light", "lock", "media_player", "number", "remote", "scene", "script", "select", "siren", "switch",
    "text", "timer", "todo", "update", "vacuum", "valve", "water_heater",
})

# Domains that have turn_on, turn_off and toggle, so light.turn_off on switch.x can say "use switch.turn_off".
_ON_OFF_DOMAINS = frozenset({
    "automation", "climate", "fan", "humidifier", "input_boolean", "light", "media_player", "remote", "script",
    "siren", "switch",
})
_ON_OFF_SERVICES = frozenset({"turn_on", "turn_off", "toggle"})

# Keys that hold more actions inside an action (choose and repeat are handled on their own).
_NESTED_ACTION_KEYS = ("sequence", "then", "else", "default", "parallel")

# A state object (trigger.to_state, trigger.from_state, states.light.x). What's below a field isn't checked.
STATE_FIELDS = frozenset({
    "entity_id", "domain", "object_id", "name", "state", "attributes", "last_changed", "last_updated",
    "last_reported", "last_changed_timestamp", "last_updated_timestamp", "last_reported_timestamp", "context",
    "state_with_unit", "as_dict",
})
# An event object (trigger.event of event, homeassistant and tag triggers).
EVENT_FIELDS = frozenset({"event_type", "data", "origin", "time_fired", "time_fired_timestamp", "context", "as_dict"})
# A calendar trigger's event (CalendarEvent.as_dict in Home Assistant's calendar/entity.py).
CALENDAR_EVENT_FIELDS = frozenset({
    "summary", "start", "end", "description", "location", "all_day", "uid", "recurrence_id", "rrule", "status",
})
# Methods of a dict, which every field holding a dict (calendar_event, json) has too.
_DICT_METHODS = frozenset({"get", "items", "keys", "values"})

# Every trigger's own fields (trigger.id and the rest in _ANY_TRIGGER come with all of them), from each trigger's code
# in Home Assistant. The value says what's inside a field: a set of fields, or None when it isn't checked (a string, a
# number, or data whose shape depends on what came in).
_ANY_TRIGGER: dict[str, frozenset[str] | None] = {
    "id": None, "idx": None, "alias": None, "platform": None, "description": None,
}
TRIGGER_FIELDS: dict[str, dict[str, frozenset[str] | None]] = {
    "state": {"entity_id": None, "from_state": STATE_FIELDS, "to_state": STATE_FIELDS, "for": None, "attribute": None},
    "numeric_state": {
        "entity_id": None, "from_state": STATE_FIELDS, "to_state": STATE_FIELDS, "for": None, "attribute": None,
        "above": None, "below": None,
    },
    "template": {"entity_id": None, "from_state": STATE_FIELDS, "to_state": STATE_FIELDS, "for": None},
    "zone": {"entity_id": None, "from_state": STATE_FIELDS, "to_state": STATE_FIELDS, "zone": STATE_FIELDS, "event": None},
    "geo_location": {
        "entity_id": None, "from_state": STATE_FIELDS, "to_state": STATE_FIELDS, "zone": STATE_FIELDS, "event": None,
        "source": None,
    },
    "time": {"now": None, "entity_id": None},
    "time_pattern": {"now": None},
    "sun": {"event": None, "offset": None},
    "event": {"event": EVENT_FIELDS},
    "homeassistant": {"event": None},
    "tag": {"event": EVENT_FIELDS},
    "calendar": {"event": None, "offset": None, "entity_id": None, "calendar_event": CALENDAR_EVENT_FIELDS},
    "webhook": {"webhook_id": None, "json": None, "data": None, "query": None},
    "mqtt": {"topic": None, "payload": None, "payload_json": None, "qos": None},
    "conversation": {
        "sentence": None, "slots": None, "details": None, "device_id": None, "satellite_id": None, "user_input": None,
    },
    "persistent_notification": {"notification": None, "update_type": None},
}


def domain_mismatches(config: Any) -> list[tuple[str, str]]:
    """(action, entity_id) for each action in an automation config aimed at an entity of another domain."""
    if not isinstance(config, dict):
        return []
    found: list[tuple[str, str]] = []
    # The actions are under "actions" (Home Assistant 2024.10 on) or the older "action".
    for step in _action_steps(config.get("actions", config.get("action"))):
        service = _service(step)
        if service is None:
            continue
        domain = service.split(".", 1)[0]
        if domain not in ENTITY_DOMAINS:
            continue
        for entity_id in _entity_ids(step):
            entity_domain = entity_id.split(".", 1)[0]
            if entity_domain != domain and entity_domain in ENTITY_DOMAINS and (service, entity_id) not in found:
                found.append((service, entity_id))
    return found


def unknown_entities(config: Any, exists: Callable[[str], bool], previous: Any = None) -> list[str]:
    """Entity ids the automation names (in triggers, conditions or actions) that the home doesn't have.

    previous: the automation as saved, for an update. Entities it already named aren't checked again, so an
    automation whose device was removed can still be changed.
    """
    before = set(_all_entity_ids(previous)) if isinstance(previous, dict) else set()
    found: list[str] = []
    for entity_id in _all_entity_ids(config):
        if entity_id not in before and entity_id not in found and not exists(entity_id):
            found.append(entity_id)
    return found


def unknown_fields(config: Any) -> list[str]:
    """One sentence for each field the automation's templates read that doesn't exist, with the fields that do:
    "trigger.calendar_event has no start_time: it has all_day, description, ...".

    trigger.<field> is checked only when Home Assistant's fields for every trigger of the automation are known (a field
    is fine when any of its triggers has it); states.<domain>.<object>.<field> always.
    """
    if Environment is None or not isinstance(config, dict):
        return []
    trigger_fields = _trigger_fields(config.get("triggers", config.get("trigger")))
    environment = Environment()
    found: list[str] = []
    for text in _template_strings(config):
        try:
            tree = environment.parse(text)
        except TemplateSyntaxError:
            continue  # Home Assistant's own validation reports those
        for path in _attribute_paths(tree):
            sentence = _field_problem(path, trigger_fields)
            if sentence and sentence not in found:
                found.append(sentence)
    return found


def _trigger_fields(triggers: Any) -> dict[str, frozenset[str] | None] | None:
    """Every field trigger.<field> can have, merged over the automation's triggers; None when any trigger's platform
    isn't known (then trigger.<field> isn't checked)."""
    items = triggers if isinstance(triggers, list) else [triggers]
    merged: dict[str, frozenset[str] | None] = dict(_ANY_TRIGGER)
    for item in items:
        if not isinstance(item, dict):
            return None
        own = TRIGGER_FIELDS.get(str(item.get("trigger", item.get("platform", ""))))
        if own is None:
            return None
        for field, inside in own.items():
            if field in merged and merged[field] != inside:
                # The same name holds different things in different triggers (event is a string or an event): either.
                merged[field] = None if merged[field] is None or inside is None else merged[field] | inside
            else:
                merged[field] = inside
    return merged


def _template_strings(value: Any) -> Iterator[str]:
    """Every string in the automation that holds a template."""
    if isinstance(value, str):
        if "{{" in value or "{%" in value:
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _template_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _template_strings(item)


def _attribute_paths(tree: Any) -> Iterator[list[str]]:
    """Each chain of fields read from trigger or states, as names: trigger.calendar_event.start_time is
    ["trigger", "calendar_event", "start_time"], and so is trigger['calendar_event']['start_time']."""
    for node in tree.find_all((nodes.Getattr, nodes.Getitem)):
        path: list[str] = []
        current = node
        while True:
            if isinstance(current, nodes.Getattr):
                path.append(current.attr)
                current = current.node
            elif isinstance(current, nodes.Getitem) and isinstance(current.arg, nodes.Const) \
                    and isinstance(current.arg.value, str):
                path.append(current.arg.value)
                current = current.node
            else:
                break
        if isinstance(current, nodes.Name) and current.name in ("trigger", "states"):
            yield [current.name, *reversed(path)]


def _field_problem(path: list[str], trigger_fields: dict[str, frozenset[str] | None] | None) -> str | None:
    """The sentence for the first field in path that doesn't exist, or None."""
    if path[0] == "states":
        # states.<domain>.<object_id>.<field>
        if len(path) < 4 or path[3] in STATE_FIELDS:
            return None
        return _no_such_field(".".join(path[:3]), path[3], STATE_FIELDS)
    if trigger_fields is None or len(path) < 2:
        return None
    field = path[1]
    if field not in trigger_fields:
        return _no_such_field("trigger", field, frozenset(trigger_fields))
    inside = trigger_fields[field]
    if inside is None or len(path) < 3 or path[2] in inside or path[2] in _DICT_METHODS:
        return None
    return _no_such_field(f"trigger.{field}", path[2], inside)


def _no_such_field(holder: str, field: str, fields: frozenset[str]) -> str:
    return f"{holder} has no {field}: it has {', '.join(sorted(fields))}."


def automation_retry(
    tool_name: str,
    mismatches: list[tuple[str, str]],
    unknown: list[str] | None = None,
    fields: list[str] | None = None,
) -> str:
    """What the model reads back: which action can't act on which entity and what to use instead, which entities
    the home doesn't have, and which fields its templates read that don't exist."""
    sentences = ["Not saved."]
    if mismatches:
        sentences.append("An action only acts on entities of its own domain.")
        for service, entity_id in mismatches:
            entity_domain = entity_id.split(".", 1)[0]
            service_name = service.split(".", 1)[1]
            if entity_domain in _ON_OFF_DOMAINS and service_name in _ON_OFF_SERVICES:
                instead = f"use {entity_domain}.{service_name}"
            else:
                instead = f"use a {entity_domain} action"
            sentences.append(f"{service} does nothing to {entity_id}: {instead}.")
        sentences.append("Give each of those entities an action of its own domain (a separate action if needed).")
    if unknown:
        verb = "isn't an entity" if len(unknown) == 1 else "aren't entities"
        sentences.append(f"{', '.join(unknown)} {verb} in this home: use entity ids from the list of entities.")
    if fields:
        sentences.append("A template reads a field that doesn't exist, which shows as nothing when the automation runs.")
        sentences += fields
        sentences.append("Use the field that holds what was meant in its place (keep what the user asked to see).")
    sentences.append(f"Then call {tool_name} again with the fixed automation.")
    return " ".join(sentences)


def _action_steps(value: Any) -> Iterator[dict[str, Any]]:
    """Every action in an action list, the ones nested in choose, if, parallel, repeat and sequence included."""
    if isinstance(value, list):
        for item in value:
            yield from _action_steps(item)
        return
    if not isinstance(value, dict):
        return
    yield value
    for key in _NESTED_ACTION_KEYS:
        if key in value:
            yield from _action_steps(value[key])
    choose = value.get("choose")
    for option in choose if isinstance(choose, list) else [choose]:
        if isinstance(option, dict):
            yield from _action_steps(option.get("sequence"))
    repeat = value.get("repeat")
    if isinstance(repeat, dict):
        yield from _action_steps(repeat.get("sequence"))


def _service(step: dict[str, Any]) -> str | None:
    """The action a step calls ("action", or the older "service"), unless it's missing or a template."""
    name = step.get("action", step.get("service"))
    if isinstance(name, str) and name.count(".") == 1 and "{" not in name:
        return name.strip()
    return None


def _all_entity_ids(value: Any) -> Iterator[str]:
    """Every entity id under an entity_id key, anywhere in the automation; templates, "all" and "none" are skipped."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key != "entity_id":
                yield from _all_entity_ids(item)
                continue
            items = item.split(",") if isinstance(item, str) else item if isinstance(item, list) else []
            for entity_id in items:
                if isinstance(entity_id, str) and entity_id.strip().count(".") == 1 and "{" not in entity_id:
                    yield entity_id.strip()
    elif isinstance(value, list):
        for item in value:
            yield from _all_entity_ids(item)


def _entity_ids(step: dict[str, Any]) -> list[str]:
    """The entities a step names in target, at its top level, or in data; templates are skipped."""
    found: list[str] = []
    for holder in (step.get("target"), step, step.get("data")):
        if not isinstance(holder, dict):
            continue
        value = holder.get("entity_id")
        items = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
        found += [item.strip() for item in items if isinstance(item, str)]
    return [item for item in found if item.count(".") == 1 and "{" not in item]
