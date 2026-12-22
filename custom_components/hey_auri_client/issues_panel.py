"""The "Home issues" panel's side on the hub (plan auri-home-issues-panel.md, Phase 1, 2026-12-21).

The page itself is www/auri-issues.js (the sidebar panel and the Home dashboard's card), registered by frontend.py
for administrators only. Here:
- websocket commands, every one for administrators only: the items as they change (subscribe), add, change,
  delete, delete an attachment, and start a video's upload; and Fix for me (Phase 2): the contact details used last
  time (repair_defaults), send problems to be fixed (fix), and the owner's cancel, "it's fixed" and reopen
  (repair_update), all through issue_repairs.py;
- IssuePhotoView, POST ISSUES_API/photo?item=<id>: a photo (the page shrinks it first), at most 16 MB;
- IssueVideoView, POST ISSUES_API/video?upload=<id>&offset=<n>&last=0|1: a video in pieces of at most
  issue_items.CHUNK_BYTES, since Home Assistant takes at most 16 MB a request (and Cloudflare 100 MB);
- IssueMediaView, GET issue_items.URL_PREFIX/<key>[/thumb|/poster]: an attachment by its key alone, as Auri's
  pictures are served, so nothing answers 401 (a failed login to Home Assistant); 404 otherwise. The keys only reach
  administrators, through the subscription.
"""
from __future__ import annotations

from http import HTTPStatus
import logging
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_AUTHENTICATED, KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .issue_items import (
    CHUNK_BYTES,
    MAX_PHOTO_BYTES,
    MAX_VIDEO_BYTES,
    URL_PREFIX,
    VIDEO_SECONDS,
    Attachment,
    IssueItems,
    Item,
)
from .issue_repairs import RepairRequestError, shared_details
from .issues import get_issues

_LOGGER = logging.getLogger(__name__)

ISSUES_API = "/api/hey_auri_client/issues"
# The panel's address in the sidebar (frontend.py registers it, for administrators only).
ISSUES_PANEL = "hey-auri-issues"
# What a ValueError from issue_items says, as the HTTP status to answer with.
_STATUS = {
    "no_item": HTTPStatus.NOT_FOUND, "no_upload": HTTPStatus.NOT_FOUND, "too_large": HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
    "too_many": HTTPStatus.CONFLICT, "wrong_offset": HTTPStatus.CONFLICT, "incomplete": HTTPStatus.BAD_REQUEST,
    "not_a_picture": HTTPStatus.BAD_REQUEST, "empty": HTTPStatus.BAD_REQUEST,
}


def attachment_payload(attachment: Attachment) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": attachment.id, "kind": attachment.kind, "state": attachment.state, "source": attachment.source,
        "added_at": attachment.added_at, "seconds": attachment.seconds, "cut": attachment.cut, "error": attachment.error,
        "width": attachment.width, "height": attachment.height,
    }
    if attachment.state == "ready":
        base = f"{URL_PREFIX}/{attachment.key}"
        out["url"] = base
        out["thumb"] = f"{base}/thumb"
    return out


def item_payload(item: Item) -> dict[str, Any]:
    return {
        "id": item.id, "summary": item.summary, "room": item.room, "notes": list(item.notes), "done": item.done,
        "created_at": item.created_at, "updated_at": item.updated_at, "done_at": item.done_at,
        "attachments": [attachment_payload(a) for a in item.attachments],
        # Fix for me (issue_repairs.py): its status, company, booking and changes; None until it's sent. And the
        # notes it would send (the confirm screen shows them): not the ones that say who reported it.
        "repair": item.repair,
        "details": shared_details(item.notes),
    }


def _items(hass: HomeAssistant) -> IssueItems | None:
    issues = get_issues(hass)
    return issues.items if issues is not None else None


def _admin(request: web.Request) -> Any | None:
    """The signed-in administrator making the request, or None (answered 403, never 401)."""
    user = request.get(KEY_HASS_USER)
    if not request.get(KEY_AUTHENTICATED) or user is None or user.system_generated or not user.is_active or not user.is_admin:
        return None
    return user


async def _read_body(request: web.Request, limit: int) -> bytes | None:
    """The request's body, or None when it's over limit."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.content.iter_chunked(64 * 1024):
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _error(view: HomeAssistantView, code: str) -> web.Response:
    return view.json({"error": code}, _STATUS.get(code, HTTPStatus.BAD_REQUEST))


class IssuePhotoView(HomeAssistantView):
    url = f"{ISSUES_API}/photo"
    name = "api:hey_auri_client:issues:photo"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        if _admin(request) is None:
            return web.Response(status=HTTPStatus.FORBIDDEN)
        items = _items(hass)
        if items is None:
            return self.json({"error": "not_ready"}, HTTPStatus.SERVICE_UNAVAILABLE)
        data = await _read_body(request, MAX_PHOTO_BYTES)
        if data is None:
            return _error(self, "too_large")
        if not data:
            return _error(self, "empty")
        try:
            attachment = await items.async_add_photo(request.query.get("item", ""), data)
        except ValueError as err:
            return _error(self, str(err))
        return self.json({"attachment_id": attachment.id})


class IssueVideoView(HomeAssistantView):
    url = f"{ISSUES_API}/video"
    name = "api:hey_auri_client:issues:video"
    requires_auth = False

    async def post(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        user = _admin(request)
        if user is None:
            return web.Response(status=HTTPStatus.FORBIDDEN)
        items = _items(hass)
        if items is None:
            return self.json({"error": "not_ready"}, HTTPStatus.SERVICE_UNAVAILABLE)
        data = await _read_body(request, CHUNK_BYTES)
        if data is None:
            return _error(self, "too_large")
        try:
            offset = int(request.query.get("offset", "0"))
        except ValueError:
            return _error(self, "wrong_offset")
        try:
            answer = await items.async_video_piece(
                request.query.get("upload", ""), user.id, offset, data, request.query.get("last") == "1"
            )
        except ValueError as err:
            return _error(self, str(err))
        return self.json(answer)


class IssueMediaView(HomeAssistantView):
    url = URL_PREFIX + "/{key}"
    extra_urls = [URL_PREFIX + "/{key}/{variant}"]
    name = "api:hey_auri_client:issues:media"
    requires_auth = False

    async def get(self, request: web.Request, key: str, variant: str = "full") -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        items = _items(hass)
        found = items.by_key(key) if items is not None and variant in ("full", "thumb", "poster") else None
        if found is None or found[1].state != "ready":
            return web.Response(status=HTTPStatus.NOT_FOUND)
        path = items.file_path(*found, variant)
        if not await hass.async_add_executor_job(path.is_file):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


# ── websocket commands (administrators only) ──────────────────────────────────


def _ready(connection: websocket_api.ActiveConnection, msg: dict[str, Any], hass: HomeAssistant) -> IssueItems | None:
    items = _items(hass)
    if items is None:
        connection.send_error(msg["id"], "not_ready", "Home issues isn't ready yet: try again in a moment.")
    return items


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/issues/subscribe"})
@websocket_api.require_admin
@callback
def _ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The items now and after each change, with the limits the page needs."""
    items = _ready(connection, msg, hass)
    if items is None:
        return

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], {
            "items": [item_payload(item) for item in items.items()],
            "limits": {"chunk_bytes": CHUNK_BYTES, "video_bytes": MAX_VIDEO_BYTES, "photo_bytes": MAX_PHOTO_BYTES,
                       "video_seconds": VIDEO_SECONDS},
        }))

    connection.subscriptions[msg["id"]] = items.async_add_listener(send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/add",
    vol.Required("summary"): str,
    vol.Optional("room", default=""): str,
    vol.Optional("note", default=""): str,
})
@websocket_api.require_admin
@callback
def _ws_add(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    items = _ready(connection, msg, hass)
    if items is None:
        return
    if not any(char.isalnum() for char in msg["summary"]):
        connection.send_error(msg["id"], "invalid_format", "Say what's wrong, in a few words.")
        return
    notes = ["Added by the household"] + ([msg["note"]] if msg["note"].strip() else [])
    item = items.add(msg["summary"], msg["room"], notes)
    connection.send_result(msg["id"], {"item_id": item.id})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/update",
    vol.Required("item_id"): str,
    vol.Optional("summary"): str,
    vol.Optional("room"): str,
    vol.Optional("note"): str,
    vol.Optional("done"): bool,
})
@websocket_api.require_admin
@callback
def _ws_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    items = _ready(connection, msg, hass)
    if items is None:
        return
    item = items.update(msg["item_id"], summary=msg.get("summary"), room=msg.get("room"), note=msg.get("note"),
                        done=msg.get("done"))
    if item is None:
        connection.send_error(msg["id"], "not_found", "That item isn't on the list.")
        return
    connection.send_result(msg["id"], {"item_id": item.id})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/issues/repair_defaults"})
@websocket_api.require_admin
@callback
def _ws_repair_defaults(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The contact details and address the last Fix for me used, to fill in the confirm screen."""
    issues = get_issues(hass)
    if issues is None:
        connection.send_error(msg["id"], "not_ready", "Home issues isn't ready yet: try again in a moment.")
        return
    connection.send_result(msg["id"], {"contact": issues.repairs.contact, "address": issues.repairs.address})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/fix",
    vol.Required("item_ids"): [str],
    vol.Optional("skip", default=[]): [str],
    vol.Required("contact"): {vol.Required("name"): str, vol.Optional("phone", default=""): str,
                              vol.Optional("email", default=""): str},
    vol.Required("address"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_fix(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Fix for me: send the problems (and the photos and videos not skipped) to Hey Auri. Answers once they're up."""
    issues = get_issues(hass)
    if issues is None:
        connection.send_error(msg["id"], "not_ready", "Home issues isn't ready yet: try again in a moment.")
        return
    contact, address = msg["contact"], msg["address"]
    if not contact["name"].strip() or not (contact["phone"].strip() or contact["email"].strip()) or not address.strip():
        connection.send_error(msg["id"], "invalid_format", "Your name, a phone or email, and the address are needed.")
        return
    try:
        result = await issues.repairs.async_send(msg["item_ids"], skip=msg["skip"], contact=contact, address=address)
    except RepairRequestError as err:
        connection.send_error(msg["id"], "not_sent", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/repair_update",
    vol.Required("item_id"): str,
    vol.Required("action"): vol.In(("cancel", "resolved", "reopen")),
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_repair_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The owner cancels a repair (before it's booked), says it's fixed, or reopens it."""
    issues = get_issues(hass)
    if issues is None:
        connection.send_error(msg["id"], "not_ready", "Home issues isn't ready yet: try again in a moment.")
        return
    try:
        await issues.repairs.async_owner_update(msg["item_id"], msg["action"])
    except RepairRequestError as err:
        connection.send_error(msg["id"], "not_changed", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/issues/delete", vol.Required("item_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    items = _ready(connection, msg, hass)
    if items is None:
        return
    if not await items.async_delete(msg["item_id"]):
        connection.send_error(msg["id"], "not_found", "That item isn't on the list.")
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/delete_attachment",
    vol.Required("item_id"): str,
    vol.Required("attachment_id"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_delete_attachment(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    items = _ready(connection, msg, hass)
    if items is None:
        return
    if not await items.async_delete_attachment(msg["item_id"], msg["attachment_id"]):
        connection.send_error(msg["id"], "not_found", "That photo or video isn't there.")
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/issues/video_start",
    vol.Required("item_id"): str,
    vol.Required("size"): vol.All(int, vol.Range(min=1)),
})
@websocket_api.require_admin
@callback
def _ws_video_start(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A video's upload: its pieces then go to IssueVideoView, in order."""
    items = _ready(connection, msg, hass)
    if items is None:
        return
    try:
        upload_id = items.start_video(msg["item_id"], msg["size"], connection.user.id)
    except ValueError as err:
        connection.send_error(msg["id"], str(err), {
            "no_item": "That item isn't on the list.",
            "too_large": f"That video is over {MAX_VIDEO_BYTES // (1024 * 1024)} MB.",
            "too_many": "That item has as many photos and videos as it can take.",
        }.get(str(err), "That video can't be added."))
        return
    connection.send_result(msg["id"], {"upload_id": upload_id, "chunk_bytes": CHUNK_BYTES})


@callback
def async_register(hass: HomeAssistant) -> None:
    """Once per Home Assistant start (async_setup): the views and the commands outlive config entry reloads."""
    if hass.data.get(f"{DOMAIN}_issues_panel_registered"):
        return
    if hass.http is not None:
        hass.http.register_view(IssuePhotoView())
        hass.http.register_view(IssueVideoView())
        hass.http.register_view(IssueMediaView())
    for command in (_ws_subscribe, _ws_add, _ws_update, _ws_delete, _ws_delete_attachment, _ws_video_start,
                    _ws_repair_defaults, _ws_fix, _ws_repair_update):
        websocket_api.async_register_command(hass, command)
    hass.data[f"{DOMAIN}_issues_panel_registered"] = True
