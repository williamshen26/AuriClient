"""Photos attached in the Hey Auri chat page (plan auri-chat-attachments.md, 2026-12-05).

- The page (www/auri-chat.js) shrinks a photo in the browser and sends it here (AuriUploadView). It's kept with
  Auri's pictures (pictures.py) as kind "upload": a JPEG at most UPLOAD_SIDE across (re-encoded, so no EXIF and no
  location), its thumbnail, the Media panel, 30 days unless a sticky note shows it, in backups.
- The answer is the photo's short link, /api/hey_auri_client/a/<key> (AuriShortLinkView). The page sends it in the
  message as markdown, ![](<link>), and shows the photo itself.
- The agent (conversation/agent_class.py) swaps each of our links in the user's text for a marker, "[Photo <id>]",
  before the words go anywhere (photos_in_text): a picture's key never leaves the hub. ConversationPhotos keeps a
  smaller copy of each photo (MODEL_SIDE) for its conversation, at most MAX_PHOTOS, for KEEP_FOR (the server's
  5-minute history window), and every request of the conversation carries them (AuriService
  apis/conversation/attachments.py, which never stores them).
- Neither view ever answers 401, which Home Assistant counts as a failed login (pictures.py): an upload without a
  signed-in user is a 403, a link to nothing a 404.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from http import HTTPStatus
import io
import logging
from pathlib import PurePath
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_AUTHENTICATED, KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .pictures import UPLOAD_SIDE, async_get_pictures

if TYPE_CHECKING:
    from .pictures import Picture

_LOGGER = logging.getLogger(__name__)

UPLOAD_URL = "/api/hey_auri_client/attachments"
SHORT_PREFIX = "/api/hey_auri_client/a/"
# Home Assistant's own cap on a request body; the page shrinks a photo well under it first.
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_PHOTOS = 3  # a conversation's photos the model sees (AuriService takes no more)
MODEL_SIDE = 1536
KEEP_FOR = 5 * 60 + 30  # seconds: the server keeps a conversation's messages 5 minutes
_MODEL_MAX_BYTES = 1_400_000  # under AuriService's 1.5 MB a photo

_KEY = r"[A-Za-z0-9_-]{16,64}"
_FILE = r"(?:guest/)?[0-9]{8}-[0-9]{6}-[a-z0-9-]{1,48}\.jpg"
# One of our picture links, with or without the hub's address, bare or as a markdown image.
_LINK = re.compile(
    rf"(?:!\[[^\]\n]*\]\(\s*)?(?:https?://[^\s()<>]+?)?/api/hey_auri_client/"
    rf"(?:a/(?P<short>{_KEY})|pictures/(?P<file>{_FILE})\?k=(?P<key>{_KEY}))(?:\s*\))?"
)


def picture_id(picture: Picture) -> str:
    """The id in a marker: the picture's file name without .jpg (never its key)."""
    return picture.file.removesuffix(".jpg")


def short_link(picture: Picture) -> str:
    return f"{SHORT_PREFIX}{picture.key}"


async def async_photos_in_text(hass: HomeAssistant, text: str) -> tuple[str, list[Picture]]:
    """The text with each of our picture links swapped for its marker, and those pictures (in order, once each).

    A link that names no kept picture, or with the wrong key, stays as it was.
    """
    if "/api/hey_auri_client/" not in (text or ""):
        return text, []
    pictures = await async_get_pictures(hass)
    found: list[Picture] = []

    def swap(match: re.Match[str]) -> str:
        if match.group("short"):
            picture = pictures.by_key(match.group("short"))
        else:
            picture = pictures.get(match.group("file"))
            if picture is not None and pictures.by_key(match.group("key")) is not picture:
                picture = None
        if picture is None:
            return match.group(0)
        if picture not in found:
            found.append(picture)
        return f"[Photo {picture_id(picture)}]"

    return _LINK.sub(swap, text), found


@dataclass
class _Kept:
    picture_id: str
    data: str  # base64 JPEG, at most MODEL_SIDE across
    until: float  # time.monotonic()


class ConversationPhotos:
    """The photos each conversation's requests carry for the model, while the server still has their messages."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._kept: dict[str, list[_Kept]] = {}

    async def async_add(self, conversation_id: str, attached: list[Picture]) -> None:
        """This turn's photos, newest last; a photo attached again is kept again from now."""
        self._expire()
        pictures = await async_get_pictures(self.hass)
        ids = {picture_id(picture) for picture in attached}
        kept = [item for item in self._kept.get(conversation_id, []) if item.picture_id not in ids]
        for picture in attached:
            path = pictures.file_path(picture.path)
            data = await self.hass.async_add_executor_job(_model_copy, path) if path is not None else None
            if data is None:
                _LOGGER.warning("Couldn't read the attached photo %s for Auri", picture.file)
                continue
            kept.append(_Kept(picture_id(picture), data, time.monotonic() + KEEP_FOR))
        if kept:
            self._kept[conversation_id] = kept[-MAX_PHOTOS:]

    def payload(self, conversation_id: str) -> list[dict[str, str]]:
        """The request's "attachments": the conversation's photos still in the server's history window."""
        self._expire()
        return [
            {"id": item.picture_id, "mime_type": "image/jpeg", "data": item.data}
            for item in self._kept.get(conversation_id, [])
        ]

    def _expire(self) -> None:
        now = time.monotonic()
        for conversation_id in list(self._kept):
            kept = [item for item in self._kept[conversation_id] if item.until > now]
            if kept:
                self._kept[conversation_id] = kept
            else:
                del self._kept[conversation_id]


def _model_copy(path: Any) -> str | None:
    """The photo as the model gets it: a JPEG at most MODEL_SIDE across, base64. None if it can't be read."""
    from PIL import Image  # noqa: PLC0415 (Home Assistant has Pillow)

    try:
        with Image.open(path) as opened:
            image = opened.convert("RGB")
        image.thumbnail((MODEL_SIDE, MODEL_SIDE))
        for quality in (85, 75, 60):
            out = io.BytesIO()
            image.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() <= _MODEL_MAX_BYTES:
                return base64.b64encode(out.getvalue()).decode("ascii")
    except (OSError, ValueError) as err:
        _LOGGER.debug("Photo %s unreadable: %s", path, err)
    return None


def _title(name: str) -> str:
    """The photo's name in the Media panel: its file name, unless that says nothing."""
    stem = PurePath(unquote(name or "").replace("\\", "/")).stem
    stem = " ".join(stem.split())[:80]
    return stem if stem and stem.lower() not in {"image", "blob", "photo", "file"} else "Photo"


async def _read_body(request: web.Request) -> bytes | None:
    """The request's body, or None when it's over MAX_UPLOAD_BYTES."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.content.iter_chunked(64 * 1024):
        size += len(chunk)
        if size > MAX_UPLOAD_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


class AuriUploadView(HomeAssistantView):
    """POST /api/hey_auri_client/attachments?name=<file name>: a photo from the chat page, as the request's body.

    Any signed-in, active person may attach (not only administrators): it's their chat with Auri. requires_auth is
    off so that a refusal is a 403, never a 401; Home Assistant still checks the login and says so here.
    """

    url = UPLOAD_URL
    name = "api:hey_auri_client:attachments"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        user = request.get(KEY_HASS_USER)
        if not request.get(KEY_AUTHENTICATED) or user is None or user.system_generated or not user.is_active:
            return web.Response(status=HTTPStatus.FORBIDDEN)
        data = await _read_body(request)
        if data is None:
            return self.json({"error": "too_large", "max_bytes": MAX_UPLOAD_BYTES}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if not data:
            return self.json({"error": "empty"}, HTTPStatus.BAD_REQUEST)
        pictures = await async_get_pictures(hass)
        try:
            picture = await pictures.async_add(
                data, title=_title(request.query.get("name", "")), kind="upload", guest=False,
                max_side=UPLOAD_SIDE, author=str(user.name or ""),
            )
        except ValueError:
            return self.json({"error": "not_a_picture"}, HTTPStatus.BAD_REQUEST)
        return self.json(
            {"id": picture_id(picture), "link": short_link(picture), "thumb": picture.thumb_url_path,
             "title": picture.title}
        )


class AuriShortLinkView(HomeAssistantView):
    """GET /api/hey_auri_client/a/<key>: an attached photo (any kept picture) by its key alone; 404 otherwise."""

    url = SHORT_PREFIX + "{key}"
    name = "api:hey_auri_client:short_link"
    requires_auth = False

    async def get(self, request: web.Request, key: str) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        pictures = await async_get_pictures(hass)
        picture = pictures.by_key(key)
        target = pictures.file_path(picture.path) if picture is not None else None
        if target is None or not await hass.async_add_executor_job(target.is_file):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(target, headers={"Cache-Control": "private, max-age=86400"})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/chat_agents"})
@callback
def _ws_chat_agents(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The chat page's agents: Hey Auri's conversation agent is its config entry (any signed-in user may ask)."""
    agents = [
        {"agent_id": entry.entry_id, "title": entry.title}
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    connection.send_result(msg["id"], {"agents": agents})


@callback
def async_register(hass: HomeAssistant) -> None:
    """Once per Home Assistant start (async_setup): the views and the command outlive config entry reloads."""
    if hass.data.get(f"{DOMAIN}_attachments_registered"):
        return
    if hass.http is not None:
        hass.http.register_view(AuriUploadView())
        hass.http.register_view(AuriShortLinkView())
    websocket_api.async_register_command(hass, _ws_chat_agents)
    hass.data[f"{DOMAIN}_attachments_registered"] = True
