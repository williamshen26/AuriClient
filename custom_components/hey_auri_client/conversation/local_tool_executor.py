"""Local execution orchestrator for tool calls."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from homeassistant.core import HomeAssistant

from ..helpers import to_json_safe
from ..memory.identity import TurnMeta
from ..memory.tools import MemoryToolService
from .custom_services.alarm_services import ALARM_TOOL_NAMES, AlarmToolService
from .custom_services.automation_services import AutomationToolService
from .custom_services.calendar_services import CALENDAR_TOOL_NAMES, CalendarToolService
from .custom_services.climate_services import ClimateToolService
from .custom_services.cover_services import CoverToolService
from .custom_services.entity_services import EntityToolService
from .custom_services.guest_services import GuestToolService
from .custom_services.issue_services import ISSUE_TOOL_NAMES, IssueToolService
from .custom_services.light_services import LightToolService
from .custom_services.media_player_services import MediaPlayerToolService
from .custom_services.picture_services import PictureToolService
from .custom_services.shopping_list_services import SHOPPING_LIST_TOOL_NAMES, ShoppingListToolService
from .custom_services.sticky_note_services import StickyNoteToolService
from .custom_services.timer_services import TIMER_TOOL_NAMES, TimerToolService
from .custom_services.weather_services import WeatherToolService
from ..exceptions import ToolExecutionError

if TYPE_CHECKING:
    from ..memory.runtime import MemoryRuntime
    from ..saas_client import SaaSClient

MEMORY_TOOL_NAMES = frozenset({"recall_memory", "remember_memory", "forget_memory"})
# Pictures: where one shows depends on who asked and from where (the turn), and a guest's are cleared.
PICTURE_TOOL_NAMES = frozenset({"find_picture", "draw_picture", "find_video", "show_camera"})
# Read and change Home Assistant's automations: administrators only, as in Home Assistant itself.
AUTOMATION_TOOL_NAMES = frozenset(
    {"get_automation_metadata_service", "add_automation", "update_automation", "remove_automation"}
)
ADMIN_ONLY_RESULT = {
    "error": (
        "Only an administrator of this Home Assistant can see, add, change or remove its automations, "
        "and the person signed in isn't one. Tell them that, and don't try to do it another way."
    )
}


class LocalToolExecutor:
    """Executes supported tool calls locally in Home Assistant."""

    def __init__(
        self, hass: HomeAssistant, *, memory: MemoryRuntime | None = None, client: SaaSClient | None = None
    ) -> None:
        self.hass = hass
        self.entity = EntityToolService(hass)
        self.light = LightToolService(hass)
        self.cover = CoverToolService(hass)
        self.climate = ClimateToolService(hass)
        self.media_player = MediaPlayerToolService(hass)
        self.weather = WeatherToolService(hass)
        self.guest = GuestToolService(hass)
        self.shopping_list = ShoppingListToolService(hass)
        self.sticky_note = StickyNoteToolService(hass)
        self.automation = AutomationToolService(hass)
        self.timer = TimerToolService(hass)
        self.alarm = AlarmToolService(hass)
        self.calendar = CalendarToolService(hass)
        self.picture = PictureToolService(hass, client)
        self.issue = IssueToolService(hass)
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[Any]]] = {
            # Fallback for hallucinated generic turn_on/turn_off/call_service
            # calls; see EntityToolService._turn_on_off / .call_service for
            # the domain dispatch logic.
            "turn_on": self.entity.turn_on,
            "turn_off": self.entity.turn_off,
            "call_service": self.entity.call_service,
            "set_language": self.entity.set_language,
            "get_automation_metadata_service": self.automation.get_automation_metadata,
            "list_timers": self.timer.list_timers,
            "turn_on_light": self.light.turn_on_light,
            "turn_off_light": self.light.turn_off_light,
            "adjust_light_brightness": self.light.adjust_light_brightness,
            "adjust_light_color": self.light.adjust_light_color,
            "open_cover": self.cover.open_cover,
            "close_cover": self.cover.close_cover,
            "set_cover_position": self.cover.set_cover_position,
            "stop_cover": self.cover.stop_cover,
            "open_cover_tilt": self.cover.open_cover_tilt,
            "close_cover_tilt": self.cover.close_cover_tilt,
            "set_cover_tilt_position": self.cover.set_cover_tilt_position,
            "turn_on_climate": self.climate.turn_on_climate,
            "turn_off_climate": self.climate.turn_off_climate,
            "set_temperature": self.climate.set_temperature,
            "set_humidity": self.climate.set_humidity,
            "set_fan_mode": self.climate.set_fan_mode,
            "set_hvac_mode": self.climate.set_hvac_mode,
            "turn_on_media_player": self.media_player.turn_on_media_player,
            "turn_off_media_player": self.media_player.turn_off_media_player,
            "media_player_play": self.media_player.media_player_play,
            "media_player_pause": self.media_player.media_player_pause,
            "play_next_track": self.media_player.play_next_track,
            "play_previous_track": self.media_player.play_previous_track,
            "set_media_shuffle": self.media_player.set_media_shuffle,
            "adjust_media_volume": self.media_player.adjust_media_volume,
            "select_media_source": self.media_player.select_media_source,
            "search_and_play_music": self.media_player.search_and_play_music,
            "set_media_mute": self.media_player.set_media_mute,
            "transfer_music": self.media_player.transfer_music,
            "get_forecasts": self.weather.get_forecasts,
            "get_guest_data": self.guest.get_guest_data,
            "save_guest_name": self.guest.save_guest_name,
            "house_layout": self.guest.house_layout,
            "check_in_instruction": self.guest.check_in_instruction,
            "check_out_instruction": self.guest.check_out_instruction,
            "wifi_instruction": self.guest.wifi_instruction,
            "parking_instruction": self.guest.parking_instruction,
            "house_rules": self.guest.house_rules,
            "trash_disposal_instruction": self.guest.trash_disposal_instruction,
            "host_contact_instruction": self.guest.host_contact_instruction,
            "send_host_notification": self.guest.send_host_notification,
            "report_issue": self.issue.report_issue,
            "property_knowledge": self.guest.property_knowledge,
            "local_recommendations": self.guest.local_recommendations,
            "get_shopping_list": self.shopping_list.get_shopping_list,
            "add_shopping_list_item": self.shopping_list.add_shopping_list_item,
            "mark_shopping_list_item_complete": self.shopping_list.mark_shopping_list_item_complete,
            "remove_completed_shopping_list_item": self.shopping_list.remove_completed_shopping_list_item,
            "create_sticky_note": self.sticky_note.create_sticky_note,
            "add_automation": self.automation.add_automation,
            "update_automation": self.automation.update_automation,
            "remove_automation": self.automation.remove_automation,
            "start_timer": self.timer.start_timer,
            "cancel_timer": self.timer.cancel_timer,
            "change_timer": self.timer.change_timer,
            "pause_timer": self.timer.pause_timer,
            "resume_timer": self.timer.resume_timer,
            "set_alarm": self.alarm.set_alarm,
            "list_alarms": self.alarm.list_alarms,
            "cancel_alarm": self.alarm.cancel_alarm,
            "change_alarm": self.alarm.change_alarm,
            "snooze_alarm": self.alarm.snooze_alarm,
            "stop_alarm": self.alarm.stop_alarm,
            "get_calendar_events": self.calendar.get_calendar_events,
            "add_calendar_event": self.calendar.add_calendar_event,
            "change_calendar_event": self.calendar.change_calendar_event,
            "remove_calendar_event": self.calendar.remove_calendar_event,
            "find_picture": self.picture.find_picture,
            "draw_picture": self.picture.draw_picture,
            "find_video": self.picture.find_video,
            "show_camera": self.picture.show_camera,
        }
        if memory is not None:
            self.memory = MemoryToolService(memory)
            self._handlers.update(
                {
                    "recall_memory": self.memory.recall_memory,
                    "remember_memory": self.memory.remember_memory,
                    "forget_memory": self.memory.forget_memory,
                }
            )

    async def execute_tool_call(
        self,
        tool_call: dict[str, Any],
        *,
        conversation_id: str | None = None,
        turn: TurnMeta | None = None,
    ) -> dict[str, Any]:
        function_payload = tool_call.get("function") or {}
        function_name = function_payload.get("name")
        if not function_name:
            raise ToolExecutionError(f"Missing function name in tool call: {tool_call}")

        arguments_raw = function_payload.get("arguments") or "{}"
        try:
            arguments = json.loads(arguments_raw)
        except json.JSONDecodeError as err:
            raise ToolExecutionError(
                f"Invalid tool arguments for {function_name}: {arguments_raw}"
            ) from err
        if not isinstance(arguments, dict):
            raise ToolExecutionError(
                f"Tool arguments for {function_name} must be a JSON object"
            )

        # Underscore keys carry what this client knows (conversation, speaker,
        # mode); the model must never be able to supply them.
        arguments = {key: value for key, value in arguments.items() if not str(key).startswith("_")}
        if conversation_id:
            arguments["_conversation_id"] = conversation_id
        if function_name in MEMORY_TOOL_NAMES:
            arguments["_turn"] = turn
            arguments["_memory_embedding"] = function_payload.get("memory_embedding")
        elif function_name in TIMER_TOOL_NAMES:
            # A timer rings on the device that asked; Auri's own timer notifies the asker's phones.
            arguments["_turn"] = turn
        elif function_name in ALARM_TOOL_NAMES:
            # An alarm rings on the satellite that asked; a guest sees only the stay's alarms.
            arguments["_turn"] = turn
        elif function_name in CALENDAR_TOOL_NAMES:
            # The turn's mode picks the calendar: a guest only the Guest Calendar (calendars.py).
            arguments["_turn"] = turn
        elif function_name in SHOPPING_LIST_TOOL_NAMES:
            # The turn's mode picks the list too: a guest only the Guest Shopping List.
            arguments["_turn"] = turn
        elif function_name in ISSUE_TOOL_NAMES:
            # A guest's report says it's the guests'.
            arguments["_turn"] = turn
        elif function_name in PICTURE_TOOL_NAMES:
            # In the chat or on a note, the household's or a guest's (pictures.py).
            arguments["_turn"] = turn

        if function_name in AUTOMATION_TOOL_NAMES and turn is not None and turn.user_is_admin is False:
            # The backend doesn't offer these to a signed-in user who isn't an administrator;
            # refused here too, in case they're called anyway.
            result = dict(ADMIN_ONLY_RESULT)
        elif function_name in self._handlers:
            result = await self._handlers[function_name](arguments)
        else:
            result = {
                "retry": (
                    f"Unsupported tool: {function_name}. Before retrying, check whether this "
                    "exact tool name was returned by a get_skill_data call earlier in this "
                    "conversation, or whether you guessed/invented it. If it was not returned by "
                    "get_skill_data verbatim, call get_skill_data for the relevant skill and use "
                    "one of the exact tool names it returns instead — do not call this name again. "
                    "If it genuinely was returned by get_skill_data, this client does not yet "
                    "support it; tell the user this action isn't available until the client is "
                    "updated, instead of retrying."
                )
            }

        result = to_json_safe(result)

        return {
            "tool_call_id": tool_call.get("id"),
            "name": function_name,
            "result": result,
        }
