"""Auri's stickers (www/stickers/<name>.svg, 2026-12-06): now and then, one above a reply shown on a screen.

The agent tells AuriService when a reply will be shown on a screen that draws pictures (pictures.shows_in_chat: Home
Assistant's web Assist dialog and the Hey Auri chat page, also when that chat is talked to through the phone app's
Assist screen); only then is the model told about stickers, so a satellite's prompt stays as it was. The model may end
its reply with [sticker:<name>]; AuriService takes the tag out and sends the name as "sticker", and the agent puts the
sticker's picture above the reply. The voice leaves picture lines out (pictures.without_pictures for Hey Auri's own
voice and for the phone app's Assist screen, auriChatSpeakable in the chat page), so it's never read.

A quick "OK" after a command (the agent's fast path) never goes back to the model: the salute goes on about one in
three of those here (the user's choice: now and then, not on every command).

The pictures are drawn in the Hey Auri look (the chat bubble from the logo, brand coral) with no words on them, so
they suit every language. Each URL carries the file's short content hash, so a changed picture is fetched anew.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import random
import re

from homeassistant.core import HomeAssistant

from .const import DOMAIN

STICKERS_DIR = Path(__file__).parent / "www" / "stickers"
STICKERS_URL = f"/{DOMAIN}/stickers"
SALUTE = "salute"
QUICK_SALUTE_CHANCE = 1 / 3
_NAME = re.compile(r"[a-z_]{1,40}")
_DATA_VERSIONS = f"{DOMAIN}_sticker_versions"


def is_sticker_name(value: object) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def read_versions() -> dict[str, str]:
    """Each sticker's short content hash, by name (in the executor)."""
    return {
        path.stem: hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        for path in sorted(STICKERS_DIR.glob("*.svg"))
        if is_sticker_name(path.stem)
    }


async def async_load(hass: HomeAssistant) -> None:
    """Note the stickers this client has (frontend.py, at start, as it serves the folder)."""
    hass.data[_DATA_VERSIONS] = await hass.async_add_executor_job(read_versions)


def sticker_markdown(hass: HomeAssistant, name: str | None) -> str | None:
    """The sticker as a line of the reply (a markdown picture), or None for a name this client hasn't got."""
    versions: dict[str, str] = hass.data.get(_DATA_VERSIONS) or {}
    if not name or name not in versions:
        return None
    return f"![{name}]({STICKERS_URL}/{name}.svg?v={versions[name]})"


def quick_salute() -> bool:
    """Whether this quick "OK" gets the salute: now and then."""
    return random.random() < QUICK_SALUTE_CHANCE
