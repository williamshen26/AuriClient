"""Photos attached in the Hey Auri chat page (attachments.py): uploaded by a signed-in person (403, never 401), kept
with Auri's pictures, linked by key, swapped for markers before anything leaves the hub, sent with the conversation's
requests, and put on sticky notes (plan auri-chat-attachments.md).

Uses pytest-homeassistant-custom-component (Linux only).
"""
from __future__ import annotations

import base64
from datetime import timedelta
import io
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from PIL import Image  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.core import Context, HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.hey_auri_client import attachments  # noqa: E402
from custom_components.hey_auri_client.attachments import (  # noqa: E402
    MAX_PHOTOS,
    MODEL_SIDE,
    ConversationPhotos,
    async_photos_in_text,
    picture_id,
    short_link,
)
from custom_components.hey_auri_client.const import CONF_CLIENT_ID, CONF_SHARED_SECRET, DOMAIN  # noqa: E402
from custom_components.hey_auri_client.conversation.agent_class import ThinOpenAIAgent  # noqa: E402
from custom_components.hey_auri_client.conversation.custom_services import sticky_note_services  # noqa: E402
from custom_components.hey_auri_client.conversation.custom_services.sticky_note_services import (  # noqa: E402
    StickyNoteToolService,
)
from custom_components.hey_auri_client.conversation.local_tool_executor import LocalToolExecutor  # noqa: E402
from custom_components.hey_auri_client.pictures import async_get_pictures, async_register_view  # noqa: E402
from custom_components.hey_auri_client.saas_client import SaaSTurnResponse  # noqa: E402


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _photo(size: tuple[int, int] = (3000, 2000), *, fmt: str = "JPEG", exif: bool = False) -> bytes:
    image = Image.new("RGB", size, (30, 140, 60))
    out = io.BytesIO()
    if exif:
        data = Image.Exif()
        data[0x010F] = "PhoneMaker"  # Make
        data[0x0112] = 6  # Orientation: turned a quarter, so the kept photo is upright and taller than wide
        image.save(out, fmt, exif=data.tobytes())
    else:
        image.save(out, fmt)
    return out.getvalue()


class Notes:
    def __init__(self) -> None:
        self.notes: dict[str, dict[str, str]] = {}

    async def create(self, hass, markdown: str, title: str | None = None, note_id: str | None = None) -> dict:
        note_id = f"n{len(self.notes) + 1}"
        self.notes[note_id] = {"title": title or "", "markdown": markdown}
        return {"note_id": note_id, "entity_id": f"sensor.note_{note_id}", "title": title or "",
                "markdown_length": len(markdown)}


@pytest.fixture
async def setup(hass: HomeAssistant, tmp_path: Path, monkeypatch) -> Notes:
    hass.config.config_dir = str(tmp_path)
    await async_setup_component(hass, "homeassistant", {})
    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "websocket_api", {})
    async_register_view(hass)
    attachments.async_register(hass)
    notes = Notes()
    monkeypatch.setattr(sticky_note_services, "create_auri_sticky_note_native", notes.create)
    return notes


async def _upload(client, data: bytes, name: str = "IMG_1234.JPG"):
    return await client.post(f"/api/hey_auri_client/attachments?name={name}", data=data,
                             headers={"Content-Type": "image/jpeg"})


# ── Uploading ────────────────────────────────────────────────────────────────


async def test_a_signed_in_person_attaches_a_photo(hass: HomeAssistant, setup, hass_client, hass_admin_user) -> None:
    response = await _upload(await hass_client(), _photo(exif=True))

    assert response.status == 200
    answer = await response.json()
    pictures = await async_get_pictures(hass)
    picture = pictures.by_id(answer["id"])
    assert picture is not None and picture.kind == "upload" and not picture.guest
    assert answer["link"] == f"/api/hey_auri_client/a/{picture.key}" == short_link(picture)
    assert answer["title"] == "IMG_1234" and picture.author == hass_admin_user.name
    with Image.open(pictures.file_path(picture.path)) as kept:
        # At most 2,048 px, turned upright, and with no EXIF left (nothing about the phone or the place).
        assert kept.format == "JPEG" and kept.size == (1365, 2048)
        assert not kept.getexif()
    assert pictures.note_markdown(picture).endswith(f"<small>📎 {hass_admin_user.name}</small>")


async def test_someone_who_isnt_an_administrator_can_attach_too(
    hass: HomeAssistant, setup, hass_client, hass_read_only_access_token
) -> None:
    response = await _upload(await hass_client(hass_read_only_access_token), _photo((800, 600)))
    assert response.status == 200


async def test_without_a_login_its_403_never_401(hass: HomeAssistant, setup, hass_client_no_auth) -> None:
    # Home Assistant counts every 401 as a failed login and bans the address (pictures.py).
    anonymous = await hass_client_no_auth()
    assert (await _upload(anonymous, _photo((300, 200)))).status == 403
    bad_token = await anonymous.post("/api/hey_auri_client/attachments", data=_photo((300, 200)),
                                     headers={"Authorization": "Bearer nope"})
    assert bad_token.status == 403
    assert (await async_get_pictures(hass)).pictures(guest=False) == []


async def test_what_isnt_a_photo_isnt_kept(hass: HomeAssistant, setup, hass_client, monkeypatch) -> None:
    client = await hass_client()
    not_a_photo = await _upload(client, b"<svg onload=alert(1)></svg>", "x.svg")
    assert not_a_photo.status == 400 and (await not_a_photo.json())["error"] == "not_a_picture"
    assert (await _upload(client, b"")).status == 400
    monkeypatch.setattr(attachments, "MAX_UPLOAD_BYTES", 1000)
    too_large = await _upload(client, _photo((800, 600)))
    assert too_large.status == 413 and (await too_large.json())["error"] == "too_large"
    assert (await async_get_pictures(hass)).pictures(guest=False) == []


@pytest.mark.parametrize(("name", "title"), [("IMG_1234.JPG", "IMG_1234"), ("image.png", "Photo"), ("", "Photo"),
                                             ("..%2F..%2Fsecrets.yaml", "secrets"), ("blob", "Photo")])
def test_the_title_comes_from_the_file_name_when_it_says_something(name: str, title: str) -> None:
    assert attachments._title(name) == title  # noqa: SLF001


# ── The short link ───────────────────────────────────────────────────────────


async def test_the_short_link_shows_the_photo_to_anyone_with_it_and_nothing_else(
    hass: HomeAssistant, setup, hass_client, hass_client_no_auth
) -> None:
    answer = await (await _upload(await hass_client(), _photo((800, 600)))).json()
    anonymous = await hass_client_no_auth()

    response = await anonymous.get(answer["link"])
    assert response.status == 200 and response.headers["Content-Type"] == "image/jpeg"
    assert (await anonymous.get(answer["thumb"])).status == 200
    for url in ("/api/hey_auri_client/a/wrong-key-wrong-key-12", "/api/hey_auri_client/a/x",
                "/api/hey_auri_client/a/", "/api/hey_auri_client/a/..%2Fsecrets.yaml"):
        # Never 401 (HA's own security filter answers 400 to the path trick).
        assert (await anonymous.get(url)).status in (400, 404), url


# ── Links become markers ─────────────────────────────────────────────────────


async def test_our_links_become_markers_and_nothing_else_changes(hass: HomeAssistant, setup) -> None:
    pictures = await async_get_pictures(hass)
    plant = await pictures.async_add(_photo((600, 400)), title="Plant", kind="upload", guest=False)
    whale = await pictures.async_add(_photo((600, 400)), title="Sperm whale", kind="photo", guest=False)
    text = (
        "Which is healthier?\n"
        f"![]({short_link(plant)})\n"
        f"![Sperm whale]({whale.url_path}) and https://h-abc.hey-auri.com{short_link(plant)}\n"
        f"![]({whale.url_path.split('?k=')[0]}?k=wrongwrongwrongwrongxx) "
        "![](/api/hey_auri_client/a/AAAAAAAAAAAAAAAAAAAAAA) https://example.com/a.jpg"
    )

    cleaned, found = await async_photos_in_text(hass, text)

    assert found == [plant, whale]
    assert cleaned.splitlines()[:3] == [
        "Which is healthier?",
        f"[Photo {picture_id(plant)}]",
        f"[Photo {picture_id(whale)}] and [Photo {picture_id(plant)}]",
    ]
    # A wrong key or a link to nothing stays as it was; the right keys are gone.
    assert "wrongwrong" in cleaned and "AAAAAAAAAAAAAAAAAAAAAA" in cleaned and "example.com" in cleaned
    assert plant.key not in cleaned and whale.key not in cleaned


async def test_text_without_our_links_is_left_alone(hass: HomeAssistant, setup) -> None:
    assert await async_photos_in_text(hass, "Turn on the kitchen light") == ("Turn on the kitchen light", [])


# ── The conversation's photos ────────────────────────────────────────────────


async def test_each_conversation_carries_its_last_three_photos_for_five_minutes(
    hass: HomeAssistant, setup, monkeypatch
) -> None:
    pictures = await async_get_pictures(hass)
    added = [await pictures.async_add(_photo((2048, 1024)), title=f"p{i}", kind="upload", guest=False,
                                      max_side=2048) for i in range(4)]
    now = [1000.0]
    monkeypatch.setattr(attachments.time, "monotonic", lambda: now[0])
    photos = ConversationPhotos(hass)

    await photos.async_add("c1", added[:2])
    await photos.async_add("c1", added[2:])
    payload = photos.payload("c1")

    assert [item["id"] for item in payload] == [picture_id(p) for p in added[1:]] and len(payload) == MAX_PHOTOS
    with Image.open(io.BytesIO(base64.b64decode(payload[0]["data"]))) as sent:
        assert sent.format == "JPEG" and max(sent.size) == MODEL_SIDE
    assert all(item["mime_type"] == "image/jpeg" for item in payload)
    assert photos.payload("c2") == []
    now[0] += attachments.KEEP_FOR + 1
    assert photos.payload("c1") == []


# ── A whole turn ─────────────────────────────────────────────────────────────


class ScriptedClient:
    def __init__(self, *responses: SaaSTurnResponse) -> None:
        self.responses = list(responses)
        self.payloads: list[dict] = []

    async def send_user_turn(self, payload: dict) -> SaaSTurnResponse:
        self.payloads.append(json.loads(json.dumps(payload)))
        if not self.responses:
            return SaaSTurnResponse(response_type="final", conversation_id="c1", content="A pothos.", mode="owner")
        return self.responses.pop(0)

    send_tool_results = send_user_turn


@pytest.fixture
async def agent(hass: HomeAssistant, setup) -> ThinOpenAIAgent:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "client", CONF_SHARED_SECRET: "secret"})
    entry.add_to_hass(hass)
    agent = ThinOpenAIAgent(hass, entry)
    agent.tool_executor = LocalToolExecutor(hass, client=ScriptedClient())
    return agent


async def _chat(hass: HomeAssistant, agent: ThinOpenAIAgent, text: str):
    users = [user for user in await hass.auth.async_get_users() if user.name == "Will"]
    user = users[0] if users else await hass.auth.async_create_user("Will", group_ids=["system-users"])
    return await agent.async_process(conversation.ConversationInput(
        text=text, context=Context(user_id=user.id), conversation_id="c1", device_id=None,
        satellite_id=None, language="en", agent_id="hey_auri_client",
    ))


async def test_the_photo_goes_with_the_turn_and_its_key_never_leaves_the_hub(
    hass: HomeAssistant, agent: ThinOpenAIAgent
) -> None:
    plant = await (await async_get_pictures(hass)).async_add(_photo((900, 600)), title="Plant", kind="upload",
                                                             guest=False)
    # Any tool round that isn't the fast path (an unknown tool comes back as a retry, and the model is asked again).
    lookup = {"id": "call-1", "function": {"name": "look_closer", "arguments": "{}"}}
    agent.client = ScriptedClient(
        SaaSTurnResponse(response_type="tool_calls", conversation_id="c1", turn_id="r1", tool_calls=[lookup],
                         mode="owner"),
        SaaSTurnResponse(response_type="final", conversation_id="c1", content="A pothos.", mode="owner"),
    )

    result = await _chat(hass, agent, f"What plant is this?\n![]({short_link(plant)})")

    assert result.response.speech["plain"]["speech"] == "A pothos."
    first, second = agent.client.payloads
    assert first["message"]["content"] == f"What plant is this?\n[Photo {picture_id(plant)}]"
    for payload in (first, second):  # the user's turn, and the tool results after it
        [photo] = payload["attachments"]
        assert photo["id"] == picture_id(plant) and photo["mime_type"] == "image/jpeg" and photo["data"]
    sent = json.dumps(agent.client.payloads)
    assert plant.key not in sent and "/api/hey_auri_client" not in sent

    # A follow-up in the same conversation still carries it, with no link in its words.
    agent.client = ScriptedClient()
    await _chat(hass, agent, "Is it healthy?")
    [follow_up] = agent.client.payloads
    assert follow_up["message"]["content"] == "Is it healthy?"
    assert [photo["id"] for photo in follow_up["attachments"]] == [picture_id(plant)]


async def test_a_turn_without_photos_sends_none(hass: HomeAssistant, agent: ThinOpenAIAgent) -> None:
    agent.client = ScriptedClient()
    await _chat(hass, agent, "Hello")
    assert "attachments" not in agent.client.payloads[0]


# ── Sticky notes ─────────────────────────────────────────────────────────────


async def test_a_note_shows_the_photos_asked_for(hass: HomeAssistant, setup) -> None:
    pictures = await async_get_pictures(hass)
    plant = await pictures.async_add(_photo((900, 600)), title="Plant", kind="upload", guest=False, author="Will")
    service = StickyNoteToolService(hass)

    result = await service.create_sticky_note({"title": "Our plant", "markdown": "Water on Sundays",
                                               "pictures": [picture_id(plant)]})

    assert result["success"] and result["pictures"] == 1
    note = setup.notes[result["note_id"]]
    assert note["markdown"] == f"Water on Sundays\n\n{pictures.note_markdown(plant)}"
    assert plant.url_path in note["markdown"] and "📎 Will" in note["markdown"]
    # Only the photo, no words: fine too.
    only = await service.create_sticky_note({"title": "Plant", "markdown": "", "pictures": [picture_id(plant)]})
    assert setup.notes[only["note_id"]]["markdown"] == pictures.note_markdown(plant)


async def test_a_photo_that_isnt_there_asks_again(hass: HomeAssistant, setup) -> None:
    service = StickyNoteToolService(hass)
    assert "retry" in await service.create_sticky_note({"title": "x", "markdown": "y", "pictures": ["20261205-000000-no"]})
    assert "retry" in await service.create_sticky_note({"title": "x", "markdown": "y", "pictures": "nope"})
    assert "retry" in await service.create_sticky_note({"title": "x", "markdown": ""})
    assert setup.notes == {}


async def test_a_photo_on_a_note_is_kept_past_30_days(hass: HomeAssistant, setup, freezer) -> None:
    pictures = await async_get_pictures(hass)
    noted = await pictures.async_add(_photo((600, 400)), title="Noted", kind="upload", guest=False)
    loose = await pictures.async_add(_photo((600, 400)), title="Loose", kind="upload", guest=False)
    result = await StickyNoteToolService(hass).create_sticky_note(
        {"title": "x", "markdown": "", "pictures": [picture_id(noted)]})
    freezer.move_to(dt_util.utcnow() + timedelta(days=31))

    await pictures.async_expire({result["note_id"]: setup.notes[result["note_id"]]["markdown"]})

    assert [p.title for p in pictures.pictures(guest=False)] == ["Noted"]
    assert loose not in pictures.pictures(guest=False)


# ── The chat page's agents ───────────────────────────────────────────────────


async def test_anyone_signed_in_can_ask_for_the_chats_agent(
    hass: HomeAssistant, setup, hass_ws_client, hass_read_only_access_token
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Hey Auri", data={CONF_CLIENT_ID: "c", CONF_SHARED_SECRET: "s"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    await client.send_json({"id": 1, "type": "hey_auri_client/chat_agents"})
    answer = await client.receive_json()

    assert answer["success"] and answer["result"] == {"agents": [{"agent_id": entry.entry_id, "title": "Hey Auri"}]}
