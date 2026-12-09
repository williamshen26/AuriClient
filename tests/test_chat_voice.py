"""The Hey Auri chat's mic in the phone apps at an http address (chat_voice.py, 2026-12-07): the app's own Assist screen
listens, and what's said on it is answered in the chat's conversation and shown in the chat.

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from PIL import Image  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.core import Context, HomeAssistant  # noqa: E402
from homeassistant.helpers import device_registry as dr, intent  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.hey_auri_client import chat_voice, stickers  # noqa: E402
from custom_components.hey_auri_client.attachments import picture_id, short_link  # noqa: E402
from custom_components.hey_auri_client.chat_voice import START_SECONDS, ChatVoice, async_get_chat_voice  # noqa: E402
from custom_components.hey_auri_client.const import (  # noqa: E402
    CONF_CLIENT_ID,
    CONF_SHARED_SECRET,
    DOMAIN,
    VOICE_AGENT_ERROR_ACCOUNT_NOT_ACTIVE,
)
from custom_components.hey_auri_client.conversation import agent_class  # noqa: E402
from custom_components.hey_auri_client.conversation.agent_class import ThinOpenAIAgent  # noqa: E402
from custom_components.hey_auri_client.conversation.custom_services.picture_services import (  # noqa: E402
    VIDEO_WHERE,
    WHERE,
    _where,
)
from custom_components.hey_auri_client.exceptions import SaaSRequestError  # noqa: E402
from custom_components.hey_auri_client.memory.identity import TurnMeta  # noqa: E402
from custom_components.hey_auri_client.pictures import async_get_pictures, shows_in_chat  # noqa: E402
from custom_components.hey_auri_client.saas_client import SaaSTurnResponse  # noqa: E402

WILL, LILY = "user-will", "user-lily"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def phone(hass: HomeAssistant) -> str:
    return _device(hass, "mobile_app", "will-iphone")


def _device(hass: HomeAssistant, domain: str, name: str) -> str:
    entry = MockConfigEntry(domain=domain)
    entry.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(domain, name)}).id


def _input(text: str, conversation_id: str | None, device_id: str | None, user_id: str | None = WILL):
    return conversation.ConversationInput(
        text=text, context=Context(user_id=user_id), conversation_id=conversation_id, device_id=device_id,
        satellite_id=None, language="en", agent_id="hey_auri_client",
    )


# ── Whose words are for the chat ─────────────────────────────────────────────


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def voice(hass: HomeAssistant, clock: Clock) -> ChatVoice:
    return ChatVoice(hass, clock=clock)


def test_the_next_words_on_their_phone_and_the_rest_on_that_screen_are_for_the_chat(voice, phone) -> None:
    chat = voice.start(WILL, None)

    first = voice.turn(_input("What's the weather?", "assist-1", phone))
    second = voice.turn(_input("And tomorrow?", "assist-1", phone))

    assert (first.conversation_id, first.assist_id, first.said, first.first) == (chat, "assist-1", "What's the weather?", True)
    assert (second.conversation_id, second.assist_id, second.first) == (chat, "assist-1", False)
    # The app's own Assist button, later: a conversation of its own.
    assert voice.turn(_input("Good night", "assist-2", phone)) is None


def test_nobody_elses_words_are_and_nothing_said_elsewhere(hass, voice, phone) -> None:
    chat = voice.start(WILL, None)
    satellite = _device(hass, "esphome", "kitchen")

    assert voice.turn(_input("Hi", "c", phone, LILY)) is None
    assert voice.turn(_input("Hi", "c", satellite, None)) is None  # a satellite has nobody signed in
    assert voice.turn(_input("Hi", "c", satellite)) is None
    assert voice.turn(_input("Hi", "c", "no-such-device")) is None
    assert voice.turn(_input("Hi", "c", None)) is None  # Home Assistant's web chat
    assert voice.turn(_input("Typed in the chat", chat, None)) is None
    assert voice.turn(_input("Hi", "assist-1", phone)) is not None  # still waiting for this


def test_a_tap_waits_two_minutes_for_the_words(voice, phone, clock) -> None:
    voice.start(WILL, None)
    clock.now += START_SECONDS + 1
    assert voice.turn(_input("Hi", "assist-1", phone)) is None

    voice.start(WILL, None)
    clock.now += START_SECONDS - 1
    assert voice.turn(_input("Hi", "assist-1", phone)) is not None
    clock.now += 600  # a screen left open goes on
    assert voice.turn(_input("Still there?", "assist-1", phone)) is not None


def test_the_chat_goes_on_tap_after_tap(voice, phone) -> None:
    chat = voice.start(WILL, None)
    voice.turn(_input("Hi", "assist-1", phone))

    assert voice.start(WILL, chat) == chat
    assert voice.turn(_input("Hi again", "assist-2", phone)).conversation_id == chat
    assert voice.start(WILL, None) != chat  # a new chat


def test_a_typed_chat_goes_on_aloud_only_for_its_own_person(voice) -> None:
    voice.note_conversation("wills", WILL)
    voice.note_conversation("wills", LILY)  # someone else's request in it doesn't make it theirs
    voice.note_conversation("satellite", None)

    assert voice.start(WILL, "wills") == "wills"
    for conversation_id in ("wills", "satellite", "unknown"):
        assert voice.start(LILY, conversation_id) != conversation_id


def test_only_the_latest_conversations_are_remembered(voice) -> None:
    most = chat_voice._MAX_CONVERSATIONS  # noqa: SLF001
    for conversation_id in ("going on", "over", *(f"c{number}" for number in range(most - 2))):
        voice.note_conversation(conversation_id, WILL)
    voice.note_conversation("going on", WILL)  # used again, so it isn't the oldest any more
    voice.note_conversation("one more", WILL)

    assert voice.start(WILL, "going on") == "going on"
    assert voice.start(WILL, "over") != "over"


def test_only_our_own_photo_links_come_along_with_the_first_words(voice, phone) -> None:
    ours = [f"/api/hey_auri_client/a/{letter * 22}" for letter in "abcd"]
    voice.start(WILL, None, ["https://example.com/x.jpg", "/api/hey_auri_client/a/short", *ours])

    first = voice.turn(_input("What are these?", "assist-1", phone))

    assert first.photos == tuple(ours[:3])
    assert first.as_chat(_input("What are these?", "assist-1", phone)).text == "\n".join(
        ["What are these?", *(f"![]({link})" for link in ours[:3])]
    )
    assert voice.turn(_input("And this?", "assist-1", phone)).photos == ()


# ── The chat pages ───────────────────────────────────────────────────────────


async def test_a_persons_chat_pages_get_their_own_words_and_the_replies(
    hass: HomeAssistant, phone, hass_ws_client, hass_admin_user, hass_read_only_access_token, hass_read_only_user
) -> None:
    """Anyone signed in, not only administrators; and never anyone else's."""
    await async_setup_component(hass, "websocket_api", {})
    chat_voice.async_register(hass)
    mine = await hass_ws_client(hass, hass_read_only_access_token)
    theirs = await hass_ws_client(hass)
    for client in (mine, theirs):
        await client.send_json_auto_id({"type": "hey_auri_client/chat_voice/subscribe"})
        assert (await client.receive_json())["success"]
    await mine.send_json_auto_id({"type": "hey_auri_client/chat_voice/start", "conversation_id": None, "photos": []})
    chat = (await mine.receive_json())["result"]["conversation_id"]

    voice = async_get_chat_voice(hass)
    spoken = voice.turn(_input("What time is it?", "assist-1", phone, hass_read_only_user.id))
    voice.publish(spoken, "It's 10:42.")

    event = (await mine.receive_json())["event"]
    assert event.pop("id")
    assert event == {"conversation_id": chat, "said": "What time is it?", "photos": [], "reply": "It's 10:42.",
                     "error": False}
    await theirs.send_json_auto_id({"type": "ping"})
    assert (await theirs.receive_json())["type"] == "pong"  # nothing came before it


async def test_a_page_that_was_away_gets_what_was_said_lately(hass: HomeAssistant, voice, phone, clock) -> None:
    """The app may reload the page while its Assist screen is in front; ids let a page show each turn once."""
    voice.start(WILL, None)
    early = voice.turn(_input("Early", "assist-1", phone))
    voice.publish(early, "one")
    clock.now += chat_voice.KEPT_SECONDS + 1
    voice.publish(voice.turn(_input("Late", "assist-1", phone)), "two")
    got: list[dict[str, Any]] = []

    unsubscribe = voice.subscribe(WILL, got.append)
    voice.publish(voice.turn(_input("Now", "assist-1", phone)), "three")
    unsubscribe()
    voice.publish(voice.turn(_input("Gone", "assist-1", phone)), "four")

    assert [turn["said"] for turn in got] == ["Late", "Now"]
    assert len({turn["id"] for turn in got}) == 2


@pytest.mark.parametrize("message", [{"conversation_id": ""}, {"conversation_id": "x" * 101}, {"photos": "x"}, {"photos": [1]}])
async def test_a_tap_that_makes_no_sense_is_refused(hass: HomeAssistant, hass_ws_client, message) -> None:
    await async_setup_component(hass, "websocket_api", {})
    chat_voice.async_register(hass)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "hey_auri_client/chat_voice/start", **message})

    assert (await client.receive_json())["error"]["code"] == "invalid_format"


def test_the_page_and_the_hub_speak_of_the_same_things() -> None:
    # Checked in headless Chrome with a stand-in for the phone app (2026-12-07); these guard what each side relies on.
    page = (Path(chat_voice.__file__).parent / "www" / "auri-chat.js").read_text(encoding="utf-8")
    for command in (chat_voice._ws_start, chat_voice._ws_subscribe):  # noqa: SLF001
        assert f'type: "{command._ws_command}"' in page  # noqa: SLF001
    # Before the message itself, unless the mic reopened by itself.
    mine = f'type: "{chat_voice._ws_mine._ws_command}"'  # noqa: SLF001
    assert page.index("if (!reopened) {") < page.index(mine) < page.index("await this._hass.callWS(request)")
    # The app's own Assist screen, as Home Assistant's frontend opens it; only when the page can't listen itself.
    assert '{ type: "assist/show", payload: { pipeline_id: pipeline.id, start_listening: true } }' in page
    assert "!auriChatVoiceSupported() && app?.config?.hasAssist" in page
    assert "pipeline.conversation_engine !== this._agentId" in page  # never another assistant's
    # Each turn once, and only the chat's on screen.
    assert "turn.conversation_id !== this._conversationId" in page
    assert "this._messages.some((message) => message.turn === turn.id)" in page


# ── A whole turn ─────────────────────────────────────────────────────────────


class ScriptedClient:
    def __init__(self, *responses: SaaSTurnResponse | Exception) -> None:
        self.responses = list(responses)
        self.payloads: list[dict] = []

    async def send_user_turn(self, payload: dict) -> SaaSTurnResponse:
        self.payloads.append(json.loads(json.dumps(payload)))
        response = self.responses.pop(0) if self.responses else _final("OK")
        if isinstance(response, Exception):
            raise response
        return response

    send_tool_results = send_user_turn


def _final(content: str, **fields: Any) -> SaaSTurnResponse:
    return SaaSTurnResponse(response_type="final", conversation_id="x", content=content, mode="owner", **fields)


def _call(name: str, **arguments: Any) -> SaaSTurnResponse:
    call = {"id": "t1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
    return SaaSTurnResponse(response_type="tool_calls", conversation_id="x", turn_id="r1", tool_calls=[call], mode="owner")


class Chat:
    """Will's chat page and his phone's Assist screen."""

    def __init__(self, hass: HomeAssistant, agent: ThinOpenAIAgent, user_id: str, phone: str) -> None:
        self.agent, self.user_id, self.phone = agent, user_id, phone
        self.voice = async_get_chat_voice(hass)
        self.shown: list[dict[str, Any]] = []
        self.voice.subscribe(user_id, self.shown.append)

    def tap(self, conversation_id: str | None = None, photos: tuple[str, ...] = ()) -> str:
        return self.voice.start(self.user_id, conversation_id, photos)

    async def say(self, text: str, assist_id: str = "assist-1") -> conversation.ConversationResult:
        return await self.agent.async_process(_input(text, assist_id, self.phone, self.user_id))

    async def type(self, text: str, conversation_id: str) -> conversation.ConversationResult:
        return await self.agent.async_process(_input(text, conversation_id, None, self.user_id))


@pytest.fixture
async def chat(hass: HomeAssistant, phone: str, tmp_path: Path) -> Chat:
    hass.config.config_dir = str(tmp_path)
    await async_setup_component(hass, "homeassistant", {})
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "client", CONF_SHARED_SECRET: "secret"})
    entry.add_to_hass(hass)
    user = await hass.auth.async_create_user("Will", group_ids=["system-admin"])
    return Chat(hass, ThinOpenAIAgent(hass, entry), user.id, phone)


def _heard(result: conversation.ConversationResult) -> str:
    return result.response.speech.get("plain", {}).get("speech", "")


async def test_the_reply_is_in_the_chats_conversation_and_in_the_chat(chat: Chat) -> None:
    chat.agent.client = ScriptedClient(_final("Sunny."), _final("Rain."))
    conversation_id = chat.tap()

    result = await chat.say("What's the weather?")
    await chat.type("And tomorrow?", conversation_id)

    # One conversation for Auri; Assist's own for Home Assistant and the app, which goes on with it.
    assert [payload["conversation_id"] for payload in chat.agent.client.payloads] == [conversation_id] * 2
    assert result.conversation_id == "assist-1" and _heard(result) == "Sunny."
    [shown] = chat.shown  # what's typed, the chat shows itself
    assert (shown["conversation_id"], shown["said"], shown["reply"]) == (conversation_id, "What's the weather?", "Sunny.")
    # Spoken, as from the phone's own Assist, so Auri answers in spoken sentences.
    assert chat.agent.client.payloads[0]["context"]["device_id"] == chat.phone


async def test_assist_opened_any_other_way_is_as_it_was(chat: Chat) -> None:
    chat.agent.client = ScriptedClient(_final("Sunny."))

    result = await chat.say("What's the weather?")

    [payload] = chat.agent.client.payloads
    assert payload["conversation_id"] == result.conversation_id == "assist-1"
    assert chat.shown == [] and "stickers" not in payload["context"]  # its replies aren't in the chat


async def test_the_photos_attached_in_the_chat_go_with_the_words(hass: HomeAssistant, chat: Chat) -> None:
    out = io.BytesIO()
    Image.new("RGB", (90, 60), (30, 140, 60)).save(out, "JPEG")
    plant = await (await async_get_pictures(hass)).async_add(out.getvalue(), title="Plant", kind="upload", guest=False)
    chat.agent.client = ScriptedClient(_final("A pothos."))
    chat.tap(photos=(short_link(plant),))

    await chat.say("What plant is this?")

    [payload] = chat.agent.client.payloads
    assert payload["message"]["content"] == f"What plant is this?\n[Photo {picture_id(plant)}]"
    assert [photo["id"] for photo in payload["attachments"]] == [picture_id(plant)]
    assert plant.key not in json.dumps(payload)  # the link never leaves the hub
    assert (chat.shown[0]["said"], chat.shown[0]["photos"]) == ("What plant is this?", [short_link(plant)])


async def test_pictures_go_in_the_chat_and_the_app_only_gets_the_words(chat: Chat) -> None:
    async def find_picture(arguments: dict) -> dict:
        arguments["_turn"].pictures.append("![Whale](/api/hey_auri_client/pictures/whale.jpg?k=1)\n<small>📷 Wikimedia</small>")
        return {"success": True, "where": "in the chat"}

    chat.agent.tool_executor._handlers["find_picture"] = find_picture  # noqa: SLF001
    chat.agent.client = ScriptedClient(_call("find_picture", subject="whale"), _final("A sperm whale: it's in the chat."))
    chat.tap()

    result = await chat.say("Show me a whale")

    assert _heard(result) == "A sperm whale: it's in the chat."
    assert chat.shown[0]["reply"].startswith("A sperm whale: it's in the chat.\n\n![Whale](")


async def test_a_sticker_shows_in_the_chat_and_is_never_read_aloud(hass: HomeAssistant, chat: Chat, monkeypatch) -> None:
    await stickers.async_load(hass)
    monkeypatch.setattr(agent_class, "quick_salute", lambda: True)
    hass.states.async_set("light.kitchen", "off")
    async_mock_service(hass, "light", "turn_on")
    chat.agent.client = ScriptedClient(
        _final("They make up everything.", sticker="laughing"), _call("turn_on_light", entity_id="light.kitchen")
    )
    chat.tap()

    joke = await chat.say("Tell me a joke")
    light = await chat.say("Turn on the kitchen light")
    await hass.async_block_till_done()  # the results go out in the background

    assert chat.agent.client.payloads[0]["context"]["stickers"] is True  # the model is told of them, as in a typed chat
    assert (_heard(joke), _heard(light)) == ("They make up everything.", "OK")
    laughing, salute = (stickers.sticker_markdown(hass, name) for name in ("laughing", "salute"))
    assert [turn["reply"] for turn in chat.shown] == [f"{laughing}\n\nThey make up everything.", f"{salute}\n\nOK"]


def test_the_picture_tools_know_the_chat_is_behind_the_screen(hass: HomeAssistant) -> None:
    aloud = TurnMeta(mode="owner", memory_allowed=False, conversation_id="c", device_id="p", user_id=WILL, chat_voice=True)
    phone_assist = TurnMeta(mode="owner", memory_allowed=False, conversation_id="c", device_id="p", user_id=WILL)

    assert shows_in_chat(hass, aloud) and not shows_in_chat(hass, phone_assist)
    for places in (WHERE, VIDEO_WHERE):
        assert _where(places, "chat", aloud) == places["chat_voice"] and "in the chat" in places["chat_voice"]
        assert _where(places, "sticky_note", aloud) == places["sticky_note"]
        assert _where(places, "chat", phone_assist) == _where(places, "chat", None) == places["chat"]


async def test_a_quick_ok_shows_in_the_chat_too(hass: HomeAssistant, chat: Chat, monkeypatch) -> None:
    monkeypatch.setattr(agent_class, "quick_salute", lambda: False)
    hass.states.async_set("light.kitchen", "off")
    async_mock_service(hass, "light", "turn_on")
    chat.agent.client = ScriptedClient(_call("turn_on_light", entity_id="light.kitchen"))
    chat.tap()

    result = await chat.say("Turn on the kitchen light")
    await hass.async_block_till_done()  # the results go out in the background

    assert _heard(result) == chat.shown[0]["reply"] == "OK"
    assert result.conversation_id == "assist-1"


async def test_what_went_wrong_shows_in_the_chat_too(chat: Chat) -> None:
    chat.agent.client = ScriptedClient(SaaSRequestError("SaaS request failed: 500"))
    chat.tap()

    result = await chat.say("What's the weather?")

    assert result.response.response_type is intent.IntentResponseType.ERROR and result.conversation_id == "assist-1"
    assert chat.shown[0]["error"] is True and chat.shown[0]["reply"] == _heard(result)


async def test_what_wasnt_said_to_auri_doesnt(chat: Chat) -> None:
    chat.agent.client = ScriptedClient(_final("", ignored=True))
    chat.tap()

    result = await chat.say("and then he said the referee was blind")

    assert chat.shown == [] and _heard(result) == "" and result.conversation_id == "assist-1"


async def test_a_tapped_mic_isnt_one_left_open(chat: Chat) -> None:
    """The chat's last reply kept listening: what's said after a tap is still a request, never overheard talk."""
    chat.agent.client = ScriptedClient(_final("Which room?", listen=True), _final("Which lamp?", listen=True), _final("OK."))
    conversation_id = chat.tap()
    await chat.type("Turn on the light", conversation_id)

    await chat.say("The kitchen")
    await chat.say("The small one")  # the app kept listening after Auri's question

    contexts = [payload["context"] for payload in chat.agent.client.payloads]
    assert [bool(context.get("follow_up")) for context in contexts] == [False, False, True]


async def test_a_message_the_person_started_in_the_chat_is_never_overheard_talk(chat: Chat) -> None:
    """Typed, or said after a tap, right after a reply that kept listening; only the mic that reopened by itself may be."""
    chat.agent.client = ScriptedClient(*(_final("Anything else?", listen=True) for _ in range(6)))
    await chat.type("Good morning", "c")
    steps = [("c", chat.user_id, True), ("c", None, False), ("other", chat.user_id, False), ("c", LILY, False)]
    for conversation_id, user_id, _ in steps:
        if user_id:
            chat.voice.note_mine(user_id, conversation_id)
        await chat.type("Anything else? Not right now, I don't need you", "c")
        chat.voice._mine.clear()  # noqa: SLF001

    follow_ups = [bool(payload["context"].get("follow_up")) for payload in chat.agent.client.payloads]
    assert follow_ups == [False, *(not mine for *_, mine in steps)]
    # Auri's own words typed back aren't an echo, and one note is for one message.
    chat.voice.note_mine(chat.user_id, "c")
    assert chat.voice.take_mine(chat.user_id, "c") and not chat.voice.take_mine(chat.user_id, "c")


async def test_the_page_says_so_just_before_the_message(hass: HomeAssistant, hass_ws_client, hass_admin_user) -> None:
    """The page doesn't wait for the answer: the hub has noted it by the time the next message is taken up."""
    await async_setup_component(hass, "websocket_api", {})
    chat_voice.async_register(hass)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "hey_auri_client/chat_voice/mine", "conversation_id": "c"})
    assert (await client.receive_json())["success"]
    assert async_get_chat_voice(hass).take_mine(hass_admin_user.id, "c")
    await client.send_json_auto_id({"type": "hey_auri_client/chat_voice/mine", "conversation_id": ""})
    assert (await client.receive_json())["error"]["code"] == "invalid_format"


async def test_an_account_that_isnt_active_is_told_so_as_before(chat: Chat) -> None:
    chat.agent.client = ScriptedClient()
    chat.tap(photos=(f"/api/hey_auri_client/a/{'a' * 22}",))

    result = await chat.say(VOICE_AGENT_ERROR_ACCOUNT_NOT_ACTIVE)

    assert "issue with your account" in _heard(result) and chat.agent.client.payloads == []


async def test_typed_then_said_then_typed_through_home_assistant(hass: HomeAssistant, chat: Chat) -> None:
    """Through Home Assistant's own conversation code, as the chat page and the app's Assist screen do."""
    assert await async_setup_component(hass, "conversation", {})
    entry = chat.agent.entry
    conversation.async_set_agent(hass, entry, chat.agent)
    chat.agent.client = ScriptedClient(_final("Hello!"), _final("Sunny."), _final("Rain."))

    async def ask(text: str, conversation_id: str | None, device_id: str | None) -> str | None:
        result = await conversation.async_converse(
            hass, text, conversation_id, Context(user_id=chat.user_id), language="en",
            agent_id=entry.entry_id, device_id=device_id,
        )
        return result.conversation_id

    conversation_id = await ask("Hi Auri", None, None)  # a new chat: the agent picks its conversation
    assert chat.tap(conversation_id) == conversation_id
    assert await ask("What's the weather?", "01KBVY6VXNSMN1DNBX8QBWQ3JY", chat.phone) == "01KBVY6VXNSMN1DNBX8QBWQ3JY"
    assert await ask("And tomorrow?", conversation_id, None) == conversation_id

    assert [payload["conversation_id"] for payload in chat.agent.client.payloads] == [conversation_id] * 3
    assert [turn["said"] for turn in chat.shown] == ["What's the weather?"]
