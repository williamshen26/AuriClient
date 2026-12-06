"""Auri's stickers above replies shown on a screen (stickers.py, 2026-12-06)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("homeassistant")

from custom_components.hey_auri_client import stickers  # noqa: E402
from custom_components.hey_auri_client.pictures import without_pictures  # noqa: E402
from custom_components.hey_auri_client.saas_client import normalize_turn_response  # noqa: E402

# The stickers AuriService offers the model (AuriService/apis/conversation/stickers.py).
NAMES = {
    "hello", "happy", "laughing", "love", "hug", "party", "proud", "cool",
    "thumbs_up", "salute", "thinking", "surprised", "oops", "sad", "sleepy", "wink",
}
SVG = "{http://www.w3.org/2000/svg}"


def test_the_client_has_a_picture_for_every_sticker_the_service_offers():
    files = list(stickers.STICKERS_DIR.iterdir())
    assert {path.stem for path in files} == NAMES
    assert all(path.suffix == ".svg" for path in files)
    assert set(stickers.read_versions()) == NAMES


@pytest.mark.parametrize("name", sorted(NAMES))
def test_each_sticker_is_a_small_picture_that_runs_and_loads_nothing(name):
    # Served from the hub to every page that shows a reply: drawn only, never scripted, never fetching anything.
    source = (stickers.STICKERS_DIR / f"{name}.svg").read_text(encoding="utf-8")
    root = ET.fromstring(source)
    assert root.tag == f"{SVG}svg" and root.get("width") == root.get("height") == "112"
    assert root.find(f"{SVG}title") is not None  # what it is, for screen readers
    assert len(source.encode()) < 4096
    for element in root.iter():
        assert element.tag.removeprefix(SVG) not in {"script", "foreignObject", "image", "a", "use", "style"}
        assert not any(attribute.lower().startswith("on") or "href" in attribute for attribute in element.attrib)
    assert all(target.startswith("#") for target in re.findall(r"url\(([^)]*)\)", source))


async def test_a_sticker_is_a_picture_line_the_voice_leaves_out(hass):
    await stickers.async_load(hass)

    line = stickers.sticker_markdown(hass, "laughing")

    assert re.fullmatch(r"!\[laughing\]\(/hey_auri_client/stickers/laughing\.svg\?v=[0-9a-f]{12}\)", line)
    assert without_pictures(f"{line}\n\nWhy did the tomato blush?") == "Why did the tomato blush?"
    assert stickers.sticker_markdown(hass, "heart") is None  # a name this client hasn't got: no sticker
    assert stickers.sticker_markdown(hass, None) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("salute", "salute"),
        ("thumbs_up", "thumbs_up"),
        ("heart", "heart"),  # a simple name: shown if this client has the picture
        ("../secret", None),
        ("Salute", None),
        ("salute.svg", None),
        (3, None),
        (None, None),  # an older backend
    ],
)
def test_the_backends_sticker_is_read_only_as_a_simple_name(value, expected):
    fields = {} if value is None else {"sticker": value}

    response = normalize_turn_response({"type": "final", "conversation_id": "c1", "content": "Hi", **fields})

    assert response.sticker == expected


def test_a_quick_ok_gets_the_salute_now_and_then(monkeypatch):
    rolls = iter([0.1, 0.5, 0.9, 0.2])
    monkeypatch.setattr(stickers.random, "random", lambda: next(rolls))

    assert [stickers.quick_salute() for _ in range(4)] == [True, False, False, True]
    assert stickers.QUICK_SALUTE_CHANCE == pytest.approx(1 / 3)


def test_the_chat_page_draws_the_sticker_above_the_reply():
    # Checked in headless Chrome (2026-12-06); these guard the parts the hub's reply relies on.
    source = (stickers.STICKERS_DIR.parent / "auri-chat.js").read_text(encoding="utf-8")
    pattern = source[source.index("const AURI_CHAT_STICKER =") :].split("\n", 2)[1].strip()
    assert pattern.startswith("/^!\\[([a-z_]{1,40})\\]\\(") and "\\/hey_auri_client\\/stickers\\/" in pattern
    assert "const { sticker, rest } = auriChatSticker(words);" in source
    # The reply's words are spoken without their picture lines.
    assert ".replace(/!\\[[^\\]\\n]*\\]\\([^)\\s]*\\)/g, \" \")" in source


async def test_home_assistant_serves_the_stickers_folder(hass, hass_client_no_auth, monkeypatch):
    from homeassistant.setup import async_setup_component  # pylint: disable=import-outside-toplevel

    from custom_components.hey_auri_client import frontend  # pylint: disable=import-outside-toplevel

    assert await async_setup_component(hass, "http", {})
    monkeypatch.setattr(frontend, "add_extra_js_url", lambda hass, url: None)
    monkeypatch.setattr(frontend, "async_register_built_in_panel", lambda hass, **kwargs: None)
    await frontend.async_register_frontend_resources(hass)
    client = await hass_client_no_auth()

    url = re.fullmatch(r"!\[salute\]\((.+)\)", stickers.sticker_markdown(hass, "salute")).group(1)
    response = await client.get(url)

    assert response.status == 200
    assert response.headers["Content-Type"].startswith("image/svg+xml")
    assert await response.read() == (stickers.STICKERS_DIR / "salute.svg").read_bytes()
    assert (await client.get("/hey_auri_client/stickers/nothing.svg")).status == 404


async def test_a_reply_that_shows_a_picture_has_no_sticker(hass):
    # One picture is enough: the model put the salute on most of them (prompt_bench S-stickers-2, 2026-12-06).
    from custom_components.hey_auri_client.conversation.agent_class import _on_screen  # pylint: disable=import-outside-toplevel
    from custom_components.hey_auri_client.memory.identity import TurnMeta  # pylint: disable=import-outside-toplevel

    await stickers.async_load(hass)
    turn = TurnMeta(mode="owner", memory_allowed=False, conversation_id="c1", user_id="u1")
    assert _on_screen(hass, "Done!", turn, "salute") == f"{stickers.sticker_markdown(hass, 'salute')}\n\nDone!"

    turn.pictures.append("![Narwhal](/api/hey_auri_client/pictures/narwhal.jpg?k=1)\n<small>📷 Wikimedia Commons</small>")

    assert _on_screen(hass, "Here's a narwhal.", turn, "salute") == f"Here's a narwhal.\n\n{turn.pictures[0]}"
