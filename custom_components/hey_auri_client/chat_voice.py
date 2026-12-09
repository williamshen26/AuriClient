"""The Hey Auri chat's mic in the phone apps at an http address: the app's own Assist screen listens for it (2026-12-07).

Browsers, the one inside the phone apps included, give a page the microphone only over https, and at home a hub is on
http. The apps' own Assist screen isn't a page: it listens on any address, and a page may ask its app to open it (the
frontend's "assist/show"). So there the chat's mic (www/auri-chat.js) opens that screen, already listening, and what's
said on it belongs to the chat:
- First the page says so (chat_voice/start), with the chat's conversation and the photos attached in it. The answer is
  the conversation to go on with: the chat's own, or a new one.
- The next thing that person says on a phone within START_SECONDS is for the chat, and so is the rest said on that
  Assist screen (ChatVoice.turn). The agent (conversation/agent_class.py) answers it in the chat's conversation, so
  Auri knows what was typed before and sees the photos. Home Assistant and the app keep Assist's own conversation id.
- The words and Auri's reply go to that person's chat pages (chat_voice/subscribe), which show the ones of the
  conversation on screen. The last few are kept for KEPT_SECONDS, for a page the app reloaded while Assist was in front;
  each has an id, so a page shows it once.
- The app's screen shows plain text, so pictures and stickers go to the chat only.

At an https address the page listens itself, and none of that is used.

On any address, the page says when its person started a message: typed it or tapped the mic (chat_voice/mine). Auri then
always answers it, even right after a reply that kept listening; only what a mic that reopened by itself heard may be
taken as not said to Auri (conversation/follow_up.py, 2026-12-08).
"""
from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
import re
import time
from typing import TYPE_CHECKING, Any
import uuid

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .attachments import MAX_PHOTOS, SHORT_PREFIX
from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.components import conversation

# From the tap on the chat's mic to the first words reaching the agent: the app's screen opening, and the speech.
START_SECONDS = 120.0
KEPT_SECONDS = 15 * 60.0
KEPT_TURNS = 20
_MAX_CONVERSATIONS = 200

_DATA = f"{DOMAIN}_chat_voice"
_DATA_REGISTERED = f"{DOMAIN}_chat_voice_registered"
_MOBILE_APP = "mobile_app"
_PHOTO = re.compile(rf"{re.escape(SHORT_PREFIX)}[A-Za-z0-9_-]{{16,64}}")


@dataclass(frozen=True, slots=True)
class SpokenTurn:
    """Something said on the app's Assist screen for the chat."""

    user_id: str
    conversation_id: str  # the chat's
    said: str
    assist_id: str | None  # Assist's own conversation id, which Home Assistant and the app go on with
    photos: tuple[str, ...]  # the links of the photos attached in the chat, with the first words
    first: bool  # the first words since the tap on the chat's mic

    def as_chat(self, user_input: conversation.ConversationInput) -> conversation.ConversationInput:
        """The request as the chat would have sent it (its _send): in its conversation, the photos under the words."""
        text = "\n".join([self.said, *(f"![]({link})" for link in self.photos)])
        return replace(user_input, conversation_id=self.conversation_id, text=text)


@dataclass(slots=True)
class _Tap:
    """A person's last tap on the chat's mic."""

    conversation_id: str
    photos: tuple[str, ...]
    until: float  # the first words are expected until then; 0 once they came
    assist_id: str | None = None  # the conversation on the app's Assist screen, once they came


class ChatVoice:
    """What people say to the chat through their phone app's Assist screen."""

    def __init__(self, hass: HomeAssistant, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.hass = hass
        self._clock = clock
        self._taps: dict[str, _Tap] = {}  # by user id
        self._mine: dict[str, str] = {}  # user id → the conversation whose next message they started themselves
        self._owners: OrderedDict[str, str] = OrderedDict()  # conversation id → user id, most recently used last
        self._pages: dict[str, list[Callable[[dict[str, Any]], None]]] = {}  # by user id
        self._recent: dict[str, deque[tuple[float, dict[str, Any]]]] = {}  # by user id

    @callback
    def note_conversation(self, conversation_id: str, user_id: str | None) -> None:
        """Someone signed in is in this conversation with Auri: it's theirs, from the first of them."""
        if not user_id:
            return
        self._owners.setdefault(conversation_id, user_id)
        self._owners.move_to_end(conversation_id)
        while len(self._owners) > _MAX_CONVERSATIONS:
            self._owners.popitem(last=False)

    @callback
    def start(self, user_id: str, conversation_id: str | None, photos: Iterable[str] = ()) -> str:
        """The chat's mic was tapped: the conversation what's said next belongs to.

        The chat's own, when it's theirs: nobody gets into someone else's. Otherwise, as after a restart, a new one.
        """
        if not conversation_id or self._owners.get(conversation_id) != user_id:
            conversation_id = str(uuid.uuid4())
        self.note_conversation(conversation_id, user_id)
        tap = _Tap(
            conversation_id=conversation_id,
            photos=tuple(link for link in photos if _PHOTO.fullmatch(link))[:MAX_PHOTOS],
            until=self._clock() + START_SECONDS,
        )
        self._taps[user_id] = tap
        return conversation_id

    @callback
    def note_mine(self, user_id: str, conversation_id: str) -> None:
        """Their next message in this conversation was typed or said after a tap: never overheard talk."""
        self._mine[user_id] = conversation_id

    @callback
    def take_mine(self, user_id: str | None, conversation_id: str) -> bool:
        """Whether this message is that one (once)."""
        if not user_id or self._mine.get(user_id) != conversation_id:
            return False
        del self._mine[user_id]
        return True

    @callback
    def turn(self, user_input: conversation.ConversationInput) -> SpokenTurn | None:
        """This request, if it was said on a phone for the chat."""
        user_id, device_id = user_input.context.user_id, user_input.device_id
        tap = self._taps.get(user_id) if user_id else None
        if tap is None or not device_id:  # typed in the chat: no device
            return None
        first = False
        if tap.assist_id is None or user_input.conversation_id != tap.assist_id:
            if self._clock() > tap.until or not self._is_phone(device_id):
                return None
            first = True
            tap.until = 0.0
            tap.assist_id = user_input.conversation_id
        photos, tap.photos = tap.photos, ()
        return SpokenTurn(
            user_id=user_id,
            conversation_id=tap.conversation_id,
            said=user_input.text,
            assist_id=user_input.conversation_id,
            photos=photos,
            first=first,
        )

    @callback
    def publish(self, spoken: SpokenTurn, reply: str, *, error: bool = False) -> None:
        """The words and Auri's reply, to the person's chat pages."""
        turn = {
            "id": uuid.uuid4().hex,
            "conversation_id": spoken.conversation_id,
            "said": spoken.said,
            "photos": list(spoken.photos),
            "reply": reply,
            "error": error,
        }
        self._lately(spoken.user_id).append((self._clock(), turn))
        for send in list(self._pages.get(spoken.user_id, ())):
            send(turn)

    @callback
    def subscribe(self, user_id: str, send: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """A chat page of theirs, until it's called off: what was said lately, then each turn as it comes."""
        pages = self._pages.setdefault(user_id, [])
        pages.append(send)
        for _, turn in self._lately(user_id):
            send(turn)

        @callback
        def unsubscribe() -> None:
            if send in pages:
                pages.remove(send)

        return unsubscribe

    def _lately(self, user_id: str) -> deque[tuple[float, dict[str, Any]]]:
        """The last KEPT_SECONDS of what they said, oldest first: the rest is dropped."""
        recent = self._recent.setdefault(user_id, deque(maxlen=KEPT_TURNS))
        while recent and recent[0][0] < self._clock() - KEPT_SECONDS:
            recent.popleft()
        return recent

    def _is_phone(self, device_id: str) -> bool:
        """A device of the Home Assistant app (a phone, a tablet; its watch and car screen say it's the phone)."""
        device = dr.async_get(self.hass).async_get(device_id)
        return device is not None and any(identifier[0] == _MOBILE_APP for identifier in device.identifiers)


@callback
def async_get_chat_voice(hass: HomeAssistant) -> ChatVoice:
    if _DATA not in hass.data:
        hass.data[_DATA] = ChatVoice(hass)
    return hass.data[_DATA]


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/chat_voice/start",
        vol.Optional("conversation_id"): vol.Any(None, vol.All(str, vol.Length(min=1, max=100))),
        vol.Optional("photos", default=list): [str],
    }
)
@callback
def _ws_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The chat's mic was tapped, for the signed-in person's own next words (any signed-in person may)."""
    conversation_id = async_get_chat_voice(hass).start(connection.user.id, msg.get("conversation_id"), msg["photos"])
    connection.send_result(msg["id"], {"conversation_id": conversation_id})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/chat_voice/mine",
        vol.Required("conversation_id"): vol.All(str, vol.Length(min=1, max=100)),
    }
)
@callback
def _ws_mine(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The signed-in person started the message the page sends right after this."""
    async_get_chat_voice(hass).note_mine(connection.user.id, msg["conversation_id"])
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/chat_voice/subscribe"})
@callback
def _ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """What the signed-in person says to the chat through their phone app, and Auri's replies (never anyone else's)."""

    @callback
    def send(turn: dict[str, Any]) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], turn))

    connection.send_result(msg["id"])
    connection.subscriptions[msg["id"]] = async_get_chat_voice(hass).subscribe(connection.user.id, send)


@callback
def async_register(hass: HomeAssistant) -> None:
    """Once per Home Assistant start (async_setup): the commands outlive config entry reloads."""
    if hass.data.get(_DATA_REGISTERED):
        return
    websocket_api.async_register_command(hass, _ws_start)
    websocket_api.async_register_command(hass, _ws_mine)
    websocket_api.async_register_command(hass, _ws_subscribe)
    hass.data[_DATA_REGISTERED] = True
