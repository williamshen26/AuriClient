"""Tool handlers for shopping list (todo) actions.

The turn's mode picks the list, as for the calendars (calendars.py): the household's is Home
Assistant's Shopping list, the guests' the Guest Shopping List. A guest turn only ever reaches the
guests' list; the household reaches theirs, or the guests' or the Home Issues list (issues.py) when
they name it (`list`). The model's entity_id is ignored.
"""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ...calendars import GUEST, HOME, ISSUES, LIST
from ...exceptions import ToolExecutionError
from ...issues import get_issues
from .calendar_services import get_calendars

# Home issues' key in get_shopping_list's answer (an entity id's place for the lists that are to-dos).
ISSUES_KEY = "home_issues"
SHOPPING_LIST_TOOL_NAMES = frozenset({
    "get_shopping_list",
    "add_shopping_list_item",
    "mark_shopping_list_item_complete",
    "remove_completed_shopping_list_item",
})

_LOGGER = logging.getLogger(__package__)


class ShoppingListToolService:
    """Handle todo/shopping-list-oriented tool calls."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get_shopping_list(self, arguments: dict[str, Any]) -> dict[str, Any]:
        chosen = await self._list(arguments)
        if isinstance(chosen, dict):
            return chosen
        role, entity_id = chosen
        raw_status = arguments.get("status")

        if not isinstance(raw_status, list) or not raw_status:
            return {"retry": "status is required and must be a non-empty list"}

        status = [str(item).strip() for item in raw_status if str(item).strip()]
        if not status:
            return {"retry": "status is required and must include at least one value"}
        if role == ISSUES:
            return {"success": True, "list": role, ISSUES_KEY: {"items": self._issue_rows(status)}}

        try:
            result = await self.hass.services.async_call(
                domain="todo",
                service="get_items",
                service_data={"status": status},
                target={"entity_id": entity_id},
                blocking=True,
                return_response=True,
            )

            for item in self._iter_todo_items(result):
                uid = item.get("uid")
                if isinstance(uid, str):
                    item["uid"] = uid[:8]

            _LOGGER.info("get_items result: %s", result)
            if isinstance(result, dict):
                return {"success": True, "list": role, **result}
            return {"success": True, "list": role, "result": result}
        except HomeAssistantError as err:
            raise ToolExecutionError(str(err)) from err

    async def add_shopping_list_item(self, arguments: dict[str, Any]) -> dict[str, Any]:
        chosen = await self._list(arguments)
        if isinstance(chosen, dict):
            return chosen
        role, entity_id = chosen
        item = str(arguments.get("item", "")).strip()
        if not item:
            return {"retry": "item is required"}
        if role == ISSUES:
            issues = get_issues(self.hass)
            if issues is None or issues.add_by_household(item) is None:
                return {"retry": "item is required: what's wrong, in a few words"}
            return {"success": True, "list": role}

        async def add() -> None:
            await self.hass.services.async_call(
                domain="todo",
                service="add_item",
                service_data={"item": item},
                target={"entity_id": entity_id},
                blocking=True,
            )

        turn_mode = getattr(arguments.get("_turn"), "mode", None)
        calendars = get_calendars(self.hass)
        try:
            if role == GUEST and calendars is not None:
                # Between stays, what Auri adds for whoever is here goes at the next guests' check-in.
                await calendars.async_add_between_stays(turn_mode, LIST, add)
            else:
                await add()
        except HomeAssistantError as err:
            raise ToolExecutionError(str(err)) from err
        result: dict[str, Any] = {"success": True, "list": role}
        if role == GUEST and calendars is not None and (note := calendars.between_stays_note(turn_mode)):
            result["removed_at_check_in"] = note
        return result

    async def mark_shopping_list_item_complete(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        chosen = await self._list(arguments)
        if isinstance(chosen, dict):
            return chosen
        role, entity_id = chosen

        uid = arguments.get("uid")
        if not uid:
            return {"retry": "uid is required for mark_shopping_list_item_complete"}
        if role == ISSUES:
            issues = get_issues(self.hass)
            found = issues.items.by_prefix(str(uid)) if issues is not None else None
            if found is None:
                return {"retry": f"Item with uid starting with '{uid}' not found"}
            issues.items.update(found.id, done=True)
            return {"success": True, "list": role}

        try:
            full_uid = await self._get_full_shopping_list_item_id(str(uid), entity_id)
        except ToolExecutionError as err:
            return {"retry": str(err)}

        try:
            await self.hass.services.async_call(
                domain="todo",
                service="update_item",
                service_data={"item": full_uid, "status": "completed"},
                target={"entity_id": entity_id},
                blocking=True,
            )
            return {"success": True, "list": role}
        except HomeAssistantError as err:
            raise ToolExecutionError(str(err)) from err

    async def remove_completed_shopping_list_item(
        self,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        chosen = await self._list(arguments)
        if isinstance(chosen, dict):
            return chosen
        role, entity_id = chosen
        if role == ISSUES:
            issues = get_issues(self.hass)
            removed = await issues.items.async_delete_done() if issues is not None else 0
            return {"success": True, "list": role, "removed": removed}

        try:
            await self.hass.services.async_call(
                domain="todo",
                service="remove_completed_items",
                target={"entity_id": entity_id},
                blocking=True,
            )
            return {"success": True, "list": role}
        except HomeAssistantError as err:
            raise ToolExecutionError(str(err)) from err

    async def _list(self, arguments: dict[str, Any]) -> tuple[str, str] | dict[str, Any]:
        """(home or guest, the list's entity id) for this turn, or an error to return."""
        turn = arguments.get("_turn")
        turn_mode = getattr(turn, "mode", None)
        calendars = get_calendars(self.hass)
        if calendars is None:
            if turn_mode == "guest":
                return {"success": False, "error": "The guests' shopping list isn't ready yet: try again in a moment."}
            return HOME, "todo.shopping_list"
        role = calendars.list_role_for_turn(turn_mode, arguments.get("list"))
        if role == ISSUES:
            # Home issues (issues.py): the household's only, never a guest turn's. Kept by the client, not a to-do.
            if get_issues(self.hass) is None:
                return {"success": False, "error": "Home issues isn't ready yet: try again in a moment."}
            return role, ""
        entity_id = calendars.list_for(HOME) if role == HOME else await calendars.async_ensure_list()
        if not entity_id:
            return {"success": False, "error": "The guests' shopping list isn't set up: Hey Auri Client couldn't add it to Home Assistant."}
        return role, entity_id

    async def _get_full_shopping_list_item_id(self, uid: str, entity_id: str) -> str:
        try:
            get_items_result = await self.hass.services.async_call(
                domain="todo",
                service="get_items",
                service_data={"status": "needs_action"},
                target={"entity_id": entity_id},
                blocking=True,
                return_response=True,
            )
            for item in self._iter_todo_items(get_items_result):
                item_uid = item.get("uid")
                if isinstance(item_uid, str) and item_uid.startswith(uid):
                    return item_uid
            raise ToolExecutionError(f"Item with uid starting with '{uid}' not found")
        except HomeAssistantError as err:
            raise ToolExecutionError(str(err)) from err

    def _issue_rows(self, status: list[str]) -> list[dict[str, Any]]:
        """Home issues as a to-do list's items: summary, the id's first 8 characters, status and description."""
        issues = get_issues(self.hass)
        rows = []
        for item in issues.items.items() if issues is not None else []:
            row_status = "completed" if item.done else "needs_action"
            if row_status in status:
                rows.append({"summary": item.summary, "uid": item.id[:8], "status": row_status,
                             "description": item.description})
        return rows

    @staticmethod
    def _iter_todo_items(response: Any) -> list[dict[str, Any]]:
        """Flatten todo service response payloads into item dicts."""
        if not isinstance(response, dict):
            return []

        items: list[dict[str, Any]] = []
        for payload in response.values():
            if not isinstance(payload, dict):
                continue
            payload_items = payload.get("items")
            if not isinstance(payload_items, list):
                continue
            items.extend(item for item in payload_items if isinstance(item, dict))
        return items
