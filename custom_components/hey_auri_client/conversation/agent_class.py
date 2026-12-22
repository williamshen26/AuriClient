from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import dataclasses
from datetime import UTC, datetime
import logging
from time import monotonic
import uuid

from typing import TYPE_CHECKING, Literal

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import intent

from ..const import (
    API_ENDPOINT,
    CONF_CLIENT_ID,
    CONF_MEMORY_LOGIN_PEOPLE,
    CONF_SHARED_SECRET,
    CONF_TTS_STREAM_ENDPOINT,
    DATA_FRONTEND_CLIENT,
    DEFAULT_TTS_STREAM_ENDPOINT,
    DOMAIN,
    EVENT_AURI_WAKE_WORD,
    EVENT_CONVERSATION_FINISHED,
    FAST_PATH_ACK_PHRASES,
    MEMORY_EXAM_CONVERSATION_PREFIX,
    VOICE_AGENT_ERROR_ACCOUNT_NOT_ACTIVE,
)
from .. import timeline
from ..attachments import ConversationPhotos, async_photos_in_text
from ..bookings.automatic_mode import stay_context
from ..bookings.guest_name import async_mark_asked
from ..issues import get_issues
from ..cache import reset_processed_entities
from ..chat_voice import SpokenTurn, async_get_chat_voice
from ..exceptions import SaaSRequestError, ToolExecutionError
from .follow_up import FollowUpTracker
from .helpers import build_context_snapshot, get_response_language
from ..helpers import get_timeout_seconds
from .local_tool_executor import MEMORY_TOOL_NAMES, LocalToolExecutor
from .skill_guess import SkillGuesses
from ..memory.identity import Speaker, TurnMeta, async_resolve_speaker
from ..metric_service import RequestLatencyMetricService
from ..pictures import shows_in_chat, without_pictures
from ..saas_client import SaaSClient, SaaSTurnResponse
from ..stickers import SALUTE, quick_salute, sticker_markdown

if TYPE_CHECKING:
    from ..memory.runtime import MemoryRuntime

_LOGGER = logging.getLogger(__name__)

# Simple device-action tools whose result is fully self-contained (no follow-up
# info the model might still want to add). When every tool call in a batch is
# one of these AND every result came back cleanly successful, we skip waiting
# for AuriService to turn that into a spoken confirmation and just say "Done"
# immediately -- the tool_results are still sent, just not awaited before
# replying. Read-only queries and the turn_on/turn_off/call_service
# hallucination fallbacks are deliberately excluded: the former have no fixed
# "success" shape to check, and the latter always carry a retry nudge the
# model needs to see.
_DEVICE_ACTION_TOOL_NAMES = frozenset(
    {
        "turn_on_light",
        "turn_off_light",
        "adjust_light_brightness",
        "adjust_light_color",
        "open_cover",
        "close_cover",
        "set_cover_position",
        "stop_cover",
        "open_cover_tilt",
        "close_cover_tilt",
        "set_cover_tilt_position",
        "turn_on_climate",
        "turn_off_climate",
        "set_temperature",
        "set_humidity",
        "set_fan_mode",
        "set_hvac_mode",
        "turn_on_media_player",
        "turn_off_media_player",
        "media_player_play",
        "media_player_pause",
        "play_next_track",
        "play_previous_track",
        "set_media_shuffle",
        "adjust_media_volume",
        "select_media_source",
        "search_and_play_music",
        "set_media_mute",
        "transfer_music",
    }
)
# Actions answered with the fixed acknowledgement, without a second model call (about 650 ms):
# device commands, and list and note actions whose reply would only confirm them.
_FAST_PATH_ACTION_TOOL_NAMES = _DEVICE_ACTION_TOOL_NAMES | {
    "add_shopping_list_item",
    "mark_shopping_list_item_complete",
    "remove_completed_shopping_list_item",
    "create_sticky_note",
}
_DEVICE_TOOL_NAMES = _DEVICE_ACTION_TOOL_NAMES | {"turn_on", "turn_off", "call_service"}
# What a reply that asks something ends with (as Home Assistant's own agents check).
_QUESTION_MARKS = ("?", ";", "？")


def _turn_kind(user_input: conversation.ConversationInput, tool_names: list[str]) -> str:
    """How the memory archive classifies a turn (the nightly job skips some kinds)."""
    if user_input.context.user_id is None and user_input.device_id is None:
        # No person and no satellite: an automation or script talking to Auri.
        return "automatic"
    if any(name in MEMORY_TOOL_NAMES for name in tool_names):
        return "memory_command"
    if tool_names and all(name in _DEVICE_TOOL_NAMES for name in tool_names):
        return "device_control"
    return "chat"


def _without_announcement(response: SaaSTurnResponse) -> str | None:
    """The reply without the message from Hey Auri at its end, for the memory archive."""
    content, announcement = response.content, response.announcement
    if not content or not announcement:
        return content
    trimmed = content.rstrip()
    if trimmed.endswith(announcement.strip()):
        return trimmed[: -len(announcement.strip())].rstrip()
    return content


def _with_pictures(reply: str, turn: TurnMeta) -> str:
    """The reply as the screen shows it: with the pictures the turn's tools showed under it (pictures.py)."""
    if not turn.pictures:
        return reply
    return "\n\n".join([reply.rstrip(), *turn.pictures]).strip()


def _asks_something(reply: str) -> bool:
    """Whether a reply asks a question: a question mark in any of the usual scripts (Latin, CJK full-width, Arabic)."""
    return any(mark in reply for mark in ("?", "？", "؟"))


def _on_screen(hass: HomeAssistant, reply: str, turn: TurnMeta, sticker: str | None) -> str:
    """The reply as the screen shows it: its sticker above it (stickers.py), the turn's pictures under it.

    A reply with a picture or a video has no sticker: one picture is enough (the model put the salute on most of them,
    prompt_bench S-stickers-2, 2026-12-06).
    """
    shown = _with_pictures(reply, turn)
    line = None if turn.pictures else sticker_markdown(hass, sticker)
    return f"{line}\n\n{shown}".strip() if line else shown


def _is_fast_path_eligible(
    tool_calls: list[dict] | None,
    tool_results: list[dict],
) -> bool:
    """Return True when every tool call this round is a whitelisted action that succeeded cleanly."""
    if not tool_calls:
        return False

    for tool_call in tool_calls:
        function_name = (tool_call.get("function") or {}).get("name")
        if function_name not in _FAST_PATH_ACTION_TOOL_NAMES:
            return False

    for tool_result in tool_results:
        result = tool_result.get("result")
        if not isinstance(result, dict):
            return False
        if result.get("success") is not True:
            return False
        if "retry" in result or "error" in result:
            return False

    return True


class ThinOpenAIAgent(conversation.AbstractConversationAgent):
    """Thin Home Assistant frontend for the SaaS conversation backend."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        timeout = get_timeout_seconds(entry.options)
        self.request_latency_metrics = RequestLatencyMetricService.from_options(
            hass,
            entry,
        )
        self.client = SaaSClient(
            hass,
            endpoint=API_ENDPOINT,
            timeout=timeout,
            client_id=str(entry.data[CONF_CLIENT_ID]).strip(),
            shared_secret=str(entry.data[CONF_SHARED_SECRET]),
            metrics_service=self.request_latency_metrics,
        )
        self.memory: MemoryRuntime | None = None
        # A voice turn's words, guessed as speech ends: the skills its first model call needs.
        self.skill_guesses = SkillGuesses(hass, self.client)
        self.tool_executor = LocalToolExecutor(hass, client=self.client)
        # Turns heard from a mic left open after a reply, and how many in a row.
        self.follow_ups = FollowUpTracker()
        # Photos attached in the Hey Auri chat page, which each conversation's requests carry (attachments.py).
        self.photos = ConversationPhotos(hass)
        entry.async_on_unload(hass.bus.async_listen(EVENT_AURI_WAKE_WORD, self._async_note_wake))

    @callback
    def _async_note_wake(self, event: Event) -> None:
        """A satellite's firmware started a request for the user (the wake word or the button)."""
        device_id = event.data.get("device_id")
        if isinstance(device_id, str) and device_id:
            self.follow_ups.note_wake(device_id)

    def _silent_result(self, conversation_id: str) -> conversation.ConversationResult:
        """No answer: Home Assistant skips text-to-speech for empty speech, and the satellite goes idle."""
        intent_response = intent.IntentResponse(language=get_response_language(self.hass))
        intent_response.async_set_speech("")
        return conversation.ConversationResult(response=intent_response, conversation_id=conversation_id)

    def attach_memory(self, memory: MemoryRuntime) -> None:
        """Use the entry's memory runtime (created after this agent's client, which it calls)."""
        self.memory = memory
        self.tool_executor = LocalToolExecutor(self.hass, memory=memory, client=self.client)

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return supported languages."""
        return MATCH_ALL

    async def async_prepare(self, language: str | None = None) -> None:
        """Home Assistant calls this when a voice turn starts listening.

        Gets Auri's cloud ready in the background, while the person speaks (SaaSClient.async_warm_up):
        this hub's connection, and after a quiet spell the conversation and speech functions.
        """
        del language
        tts_endpoint = str(self.entry.options.get(CONF_TTS_STREAM_ENDPOINT, DEFAULT_TTS_STREAM_ENDPOINT)).strip()
        self.hass.async_create_background_task(
            self.client.async_warm_up(tts_endpoint), "hey_auri_client connection warm-up"
        )

    async def _timed(self, request: Awaitable[SaaSTurnResponse]) -> SaaSTurnResponse:
        """A request to Auri's cloud that the turn waits for, timed for the turn timeline."""
        started = monotonic()
        try:
            return await request
        finally:
            timeline.cloud_request(self.hass, monotonic() - started)

    def _note_response(self, response: SaaSTurnResponse, turn: TurnMeta) -> None:
        """Track what the backend decided about mode and memory for this account."""
        turn.mode = response.mode
        turn.memory_allowed = bool(response.memory_allowed)
        if self.memory is not None:
            self.memory.note_mode(response.mode, bool(response.memory_allowed))

    def _log_turn(
        self,
        user_input: conversation.ConversationInput,
        turn: TurnMeta,
        *,
        reply: str | None,
        tool_names: list[str],
        kind: str | None = None,
    ) -> None:
        """Archive the exchange for the nightly memory job, in the memory of the turn's mode.

        Owner turns go to the household's memory; guest turns to the guests'
        (only when guest memory is on). Needs memory allowed for the account.
        """
        memory = self.memory
        if (
            memory is None
            or turn.mode not in ("owner", "guest")
            or not turn.memory_allowed
            or not turn.conversation_id
            or turn.conversation_id.startswith(MEMORY_EXAM_CONVERSATION_PREFIX)
        ):
            return
        memory.log_turn(
            mode=turn.mode,
            conversation_id=turn.conversation_id,
            speaker=turn.speaker or Speaker(),
            user_text=user_input.text,
            reply=reply,
            kind=kind or _turn_kind(user_input, tool_names),
            tool_names=tool_names,
            language=user_input.language,
            # Voice turns go into the nightly job's mishearing windows (memory/mishearings.py), with the words they
            # went out as when those were a saved mishearing's.
            meta=({"voice": True} | ({"taken_as": turn.taken_as} if turn.taken_as else {})) if turn.voice else None,
        )

    async def _send_tool_results_fire_and_forget(self, payload: dict) -> None:
        """Best-effort background dispatch of tool results after a fast-path reply.

        The user already heard "Done"; there is no user-facing response left to
        attach an error to, so failures are logged only. This does mean
        AuriService's conversation history can end up missing this round if the
        request fails -- acceptable since it only ever fires after every tool
        call in the batch already reported success locally.
        """
        try:
            await self.client.send_tool_results(payload)
        except (SaaSRequestError, HomeAssistantError) as err:
            _LOGGER.error(
                "Fast-path tool_results dispatch failed (conversation history may be out of sync): %s",
                err,
                exc_info=err,
            )

    async def async_process(
        self, user_input: conversation.ConversationInput
    ) -> conversation.ConversationResult:
        """Process one conversation turn via the SaaS backend."""
        timeline.mark(self.hass, "agent_start")
        try:
            spoken = async_get_chat_voice(self.hass).turn(user_input)
            if spoken is not None and user_input.text != VOICE_AGENT_ERROR_ACCOUNT_NOT_ACTIVE:
                return await self._async_process_spoken(user_input, spoken)
            return await self._async_process_turn(user_input)
        finally:
            timeline.mark(self.hass, "agent_done")

    async def _async_process_spoken(
        self, user_input: conversation.ConversationInput, spoken: SpokenTurn
    ) -> conversation.ConversationResult:
        """Said to the Hey Auri chat through the phone app's Assist screen (chat_voice.py): answered in the chat's
        conversation and shown there. The app gets the words, in the conversation it started."""
        if spoken.first and user_input.device_id:
            # They tapped the mic for this: not heard from one left open by the chat's last reply.
            self.follow_ups.note_wake(user_input.device_id)
        result = await self._async_process_turn(spoken.as_chat(user_input), chat_voice=True)
        response = result.response
        reply = response.speech.get("plain", {}).get("speech") or ""
        if reply:  # no reply: it wasn't said to Auri
            async_get_chat_voice(self.hass).publish(
                spoken, reply, error=response.response_type is intent.IntentResponseType.ERROR
            )
            words = without_pictures(reply)
            if words != reply:
                response.async_set_speech(words)
        result.conversation_id = spoken.assist_id
        return result

    async def _async_process_turn(
        self, user_input: conversation.ConversationInput, *, chat_voice: bool = False
    ) -> conversation.ConversationResult:
        if user_input.text == VOICE_AGENT_ERROR_ACCOUNT_NOT_ACTIVE:
            intent_response = intent.IntentResponse(language=user_input.language)
            intent_response.async_set_speech(
                "There is an issue with your account, please log in to resolve it"
            )
            return conversation.ConversationResult(
                response=intent_response,
                conversation_id=user_input.conversation_id,
            )

        conversation_id = user_input.conversation_id or str(uuid.uuid4())
        # Whose it is, for the chat's mic to go on in it (chat_voice.py).
        async_get_chat_voice(self.hass).note_conversation(conversation_id, user_input.context.user_id)
        reset_processed_entities(conversation_id)
        # Photos attached in the Hey Auri chat page: their links become markers ("[Photo <id>]") before the words go
        # anywhere (the cloud, memory, the turn log), and the conversation's photos go with every request.
        with_markers, attached = await async_photos_in_text(self.hass, user_input.text)
        if attached:
            user_input = dataclasses.replace(user_input, text=with_markers)
            await self.photos.async_add(conversation_id, attached)
        if async_get_chat_voice(self.hass).take_mine(user_input.context.user_id, conversation_id):
            # Typed in the Hey Auri chat, or said after a tap on its mic: always answered.
            self.follow_ups.start_over(conversation_id)
        heard = self.follow_ups.begin_turn(conversation_id, user_input.device_id, user_input.text)
        if heard.echo:
            # The satellite heard its own reply (ESPHome before 2026.11 can open the mic too early).
            _LOGGER.debug("No answer to Auri's own reply heard back")
            self.follow_ups.finish_turn(conversation_id, listen=False)
            return self._silent_result(conversation_id)
        context = await build_context_snapshot(self.hass, user_input)
        if heard.open_mic:
            # Heard without the wake word: Auri may stay silent if it wasn't said to it.
            context["follow_up"] = True
        # For the dashboard's Automatic mode (the backend decides the mode from
        # this), and for asking the guests their name.
        stay = stay_context(self.hass, self.entry.options)
        # Guests' reports of problems for the Home Issues list, and the check-out question (issues.py).
        issues = get_issues(self.hass)
        if issues is not None:
            stay.update(issues.stay_flags(self.entry.options))
        if user_input.context.user_id is None and user_input.device_id is None:
            # An automation talking to Auri: nobody would answer.
            stay["ask_name"] = False
            stay["ask_issues"] = False
        if stay.get("ask_issues"):
            stay["ask_name"] = False  # on the last evening, the check-out question instead
        context["stay"] = stay
        speaker = await async_resolve_speaker(
            self.hass,
            user_id=user_input.context.user_id,
            device_id=user_input.device_id,
            area=context.get("request_area"),
            login_people=self.entry.options.get(CONF_MEMORY_LOGIN_PEOPLE),
        )
        # Filled in from each backend response: it alone decides mode and memory.
        turn = TurnMeta(
            mode=None,
            memory_allowed=False,
            conversation_id=conversation_id,
            speaker=speaker,
            user_is_admin=context.get("user_is_admin"),
            device_id=user_input.device_id,
            user_id=user_input.context.user_id,
            language=user_input.language,
            chat_voice=chat_voice,
        )
        # A reply shown on a screen that draws pictures may have a sticker above it (stickers.py). Only then is the
        # model told about stickers: a satellite's prompt stays as it was.
        on_screen = shows_in_chat(self.hass, turn)
        if on_screen:
            context["stickers"] = True
        # The skill guess started as speech ended: waited for alongside memory's recall (voice turns only).
        hints = asyncio.ensure_future(self.skill_guesses.async_hints(user_input.text))
        if self.memory is not None:
            context["memory"] = await self.memory.async_turn_context(user_input.text, speaker, conversation_id)
        skill_hints, guessed, waited = await hints
        timeline.skill_guess(self.hass, guessed, waited)
        # Any outcome but "" means speech-to-text sent these words as speech ended: a voice turn.
        turn.voice = bool(guessed)
        # Speech-to-text wrote these very words before when the household meant others (memory/mishearings.py):
        # a voice turn goes out as the meant words; a typed one as typed.
        text = user_input.text
        memory_block = context.get("memory") if isinstance(context.get("memory"), dict) else {}
        heard_as = memory_block.pop("heard_as", None)
        if heard_as and turn.voice:
            text = turn.taken_as = heard_as["meant"]
            memory_block["heard_as"] = {"heard": heard_as["heard"], "id": heard_as["id"]}
            self.memory.note_mishearing_used(conversation_id, heard_as["id"])
        timeline.mark(self.hass, "context_ready")
        tool_names: list[str] = []
        payload = {
            "type": "user_turn",
            "conversation_id": conversation_id,
            "message": {
                "role": "user",
                "content": text,
                "ts": datetime.now(UTC).isoformat(),
            },
            "context": context,
        }
        if skill_hints:
            payload["skill_hints"] = skill_hints
        if photos := self.photos.payload(conversation_id):
            payload["attachments"] = photos

        try:
            response = await self._timed(self.client.send_user_turn(payload))
            self._note_response(response, turn)
            while response.response_type == "tool_calls":
                tool_results = []
                for tool_call in response.tool_calls or []:
                    tool_names.append(str((tool_call.get("function") or {}).get("name") or ""))
                    tool_results.append(
                        await self.tool_executor.execute_tool_call(
                            tool_call,
                            conversation_id=conversation_id,
                            turn=turn,
                        )
                    )

                tool_results_payload = {
                    "type": "tool_results",
                    "conversation_id": conversation_id,
                    "turn_id": response.turn_id,
                    "context": context,
                    "tool_results": tool_results,
                }

                # Unless the reply after these tools passes on a message from Hey Auri.
                if response.fast_path is not False and _is_fast_path_eligible(response.tool_calls, tool_results):
                    self.hass.async_create_task(
                        self._send_tool_results_fire_and_forget(
                            {**tool_results_payload, "skip_ai_response": True}
                        ),
                        name="hey_auri_client_fast_path_tool_results",
                    )
                    response_language = get_response_language(self.hass)
                    ack_phrase = FAST_PATH_ACK_PHRASES.get(
                        response_language, FAST_PATH_ACK_PHRASES["en"]
                    )
                    intent_response = intent.IntentResponse(language=response_language)
                    # A picture found in an earlier round of this turn still shows under the reply. On a screen, now
                    # and then the salute above it: this "OK" never goes back to the model (stickers.py).
                    salute = SALUTE if on_screen and quick_salute() else None
                    intent_response.async_set_speech(_on_screen(self.hass, ack_phrase, turn, salute))
                    # Device commands as before; a list or note action is classified as it is
                    # without the fast path (the nightly job drops short device commands).
                    device_only = all(name in _DEVICE_TOOL_NAMES for name in tool_names)
                    self._log_turn(
                        user_input, turn, reply=ack_phrase, tool_names=tool_names,
                        kind="device_control" if device_only else None,
                    )
                    # A command isn't a back-and-forth: the mic closes.
                    self.follow_ups.finish_turn(conversation_id, listen=False, reply=ack_phrase)
                    self.hass.bus.async_fire(
                        EVENT_CONVERSATION_FINISHED,
                        {
                            "conversation_id": conversation_id,
                            "client_id": self.entry.entry_id,
                            "response": ack_phrase,
                            "user_input": user_input.text,
                        },
                    )
                    return conversation.ConversationResult(
                        response=intent_response,
                        conversation_id=conversation_id,
                    )

                # The model is called again: the conversation's photos go too (not on the fast path above).
                photos = self.photos.payload(conversation_id)
                response = await self._timed(self.client.send_tool_results(
                    {**tool_results_payload, "attachments": photos} if photos else tool_results_payload
                ))
                self._note_response(response, turn)
        except (SaaSRequestError, ToolExecutionError, HomeAssistantError) as err:
            _LOGGER.error("Thin frontend request failed: %s", err, exc_info=err)
            self.follow_ups.finish_turn(conversation_id, listen=False)
            intent_response = intent.IntentResponse(language=user_input.language)
            if isinstance(err, SaaSRequestError) and (
                err.status_code == 429 or "SaaS request failed: 429" in str(err)
            ):
                intent_response.async_set_speech(
                    "There is a limit reached, please try again in a bit."
                )
                return conversation.ConversationResult(
                    response=intent_response,
                    conversation_id=conversation_id,
                )
            intent_response.async_set_error(
                intent.IntentResponseErrorCode.UNKNOWN,
                f"Something went wrong: {err}",
            )
            return conversation.ConversationResult(
                response=intent_response,
                conversation_id=conversation_id,
            )

        if response.ignored:
            # Heard from an open mic and not said to Auri: no answer, nothing for memory.
            self.follow_ups.finish_turn(conversation_id, listen=False)
            return self._silent_result(conversation_id)

        intent_response = intent.IntentResponse(language=get_response_language(self.hass))
        # The sticker and picture lines go to the screen only: memory, the event and follow-ups keep Auri's words.
        intent_response.async_set_speech(
            _on_screen(self.hass, response.content or "", turn, response.sticker if on_screen else None)
        )
        # Without a message from Hey Auri it passed on: that isn't about the household.
        self._log_turn(user_input, turn, reply=_without_announcement(response), tool_names=tool_names)
        # This reply was to ask the guests their name: that's once for the stay. Only when it did ask something:
        # after a device command the model sometimes just confirms ("Office light is on.", 2026-12-21), and the
        # question then waits for the next reply instead of being lost for the stay.
        asked = _asks_something(response.content or "")
        if stay["ask_name"] and turn.mode == "guest" and asked:
            async_mark_asked(self.hass, self.entry)
        # And this one to ask whether anything was broken: once for the stay too.
        if stay.get("ask_issues") and turn.mode == "guest" and issues is not None and asked:
            issues.mark_asked()

        self.hass.bus.async_fire(
            EVENT_CONVERSATION_FINISHED,
            {
                "conversation_id": conversation_id,
                "client_id": self.entry.entry_id,
                "response": response.content,
                "user_input": user_input.text,
            },
        )

        # Auri expects an answer right away ([listen], or a question): the satellite, the phone
        # app or the web UI keeps listening without the wake word, and Home Assistant sends the
        # answer straight back to Auri in this conversation. An older backend sends no flag.
        listen = response.listen
        if listen is None:
            listen = (response.content or "").strip().endswith(_QUESTION_MARKS)
        return conversation.ConversationResult(
            response=intent_response,
            conversation_id=conversation_id,
            continue_conversation=self.follow_ups.finish_turn(
                conversation_id, listen=listen, reply=response.content or ""
            ),
        )
