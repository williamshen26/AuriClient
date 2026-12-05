"""Automations Home Assistant saves but that can't work: an action aimed at an entity of another domain, such as
light.turn_off on switch.kitchen_light, or an entity the home doesn't have.

Home Assistant saves both without complaint, and then the automation does nothing when it runs. Auri wrote the first
for "turn off the light when no motion is detected in kitchen" (found 2026-12-04): the kitchen light is a Kasa switch,
switch.kitchen_light. Asked to fix one like it, the model once moved it to light.garage_light, which didn't exist (prompt
bench, plan auri-automation-details.md). add_automation and update_automation send these back to the model to fix
before anything is saved.

This module is pure (no Home Assistant imports), so AuriServiceTest's prompt bench can load it to answer the same way.
"""
from __future__ import annotations

from typing import Any, Callable, Iterator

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


def automation_retry(tool_name: str, mismatches: list[tuple[str, str]], unknown: list[str] | None = None) -> str:
    """What the model reads back: which action can't act on which entity and what to use instead, and which
    entities the home doesn't have."""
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
