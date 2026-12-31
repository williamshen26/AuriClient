"""The Home issues panel's Checks tab, on the hub (plan auri-home-checks.md, Phase 3, 2026-12-30).

The tab is part of www/auri-issues.js; the work is checks.py. Here:
- websocket commands, every one for administrators only: the checks as they change (subscribe, which also syncs
  with Hey Auri unless that just happened), refresh, the owner's decision on a finding (review), what a check missed
  (missed), deleting a session from the hub, the owner's own check link, cleaners' links (list, create, update,
  revoke), the rooms' references (list, set from an owner's check, delete), and the "keep for testing" switch;
- CheckMediaView, GET checks.MEDIA_URL/<key>: a copied video, photo, still or clip by its key alone, as Home issues'
  attachments are served (never a 401, which Home Assistant counts as a failed login); 404 otherwise. The keys reach
  administrators only, through the subscription.
"""
from __future__ import annotations

from collections.abc import Awaitable
from http import HTTPStatus
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant, callback

from .checks import DECISIONS, MEDIA_URL, AuriChecks, CheckRequestError, get_checks
from .const import DOMAIN

CHECKS_WS = f"{DOMAIN}/checks"
_NAME = vol.All(str, vol.Length(min=1, max=60))
_LANGUAGE = vol.All(str, vol.Length(max=16))
_ID = vol.All(str, vol.Length(min=1, max=64))


class CheckMediaView(HomeAssistantView):
    url = MEDIA_URL + "/{key}"
    name = "api:hey_auri_client:check_media"
    requires_auth = False

    async def get(self, request: web.Request, key: str) -> web.StreamResponse:
        hass = request.app[KEY_HASS]
        checks = get_checks(hass)
        path = checks.media_path(key) if checks is not None else None
        if path is None or not await hass.async_add_executor_job(path.is_file):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


def _ready(connection: websocket_api.ActiveConnection, msg: dict[str, Any], hass: HomeAssistant) -> AuriChecks | None:
    checks = get_checks(hass)
    if checks is None:
        connection.send_error(msg["id"], "not_ready", "Home checks aren't ready yet: try again in a moment.")
    return checks


async def _answer(connection: websocket_api.ActiveConnection, msg: dict[str, Any], work: Awaitable[Any]) -> None:
    """The command's answer, or Hey Auri's refusal as the page's sentence."""
    try:
        result = await work
    except CheckRequestError as err:
        connection.send_error(msg["id"], err.code or "not_done", str(err))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/subscribe"})
@websocket_api.require_admin
@callback
def _ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The checks now and after each change. Opening the tab syncs with Hey Auri (unless one just ran)."""
    checks = _ready(connection, msg, hass)
    if checks is None:
        return

    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], checks.payload()))

    connection.subscriptions[msg["id"]] = checks.async_add_listener(send)
    connection.send_result(msg["id"])
    send()
    checks.note_panel_open()


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/refresh"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_refresh(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        status = await checks.async_sync()
        connection.send_result(msg["id"], {"status": status})


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/review",
    vol.Required("session_id"): _ID,
    vol.Required("finding_id"): _ID,
    vol.Required("decision"): vol.In(DECISIONS),
    vol.Optional("item_id"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_review(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """New (a Home issues item with the finding's still and clip), add (to an item), or not an issue."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_review(msg["session_id"], msg["finding_id"], msg["decision"],
                                                           msg.get("item_id")))


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/missed",
    vol.Required("session_id"): _ID,
    vol.Required("text"): vol.All(str, vol.Length(max=300)),
    vol.Optional("room", default=""): vol.All(str, vol.Length(max=40)),
    vol.Optional("add_item", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_missed(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_missed(msg["session_id"], msg["text"], msg["room"], msg["add_item"]))


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/delete", vol.Required("session_id"): _ID})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A session off the hub, with its videos (what was put on Home issues stays)."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await checks.async_delete(msg["session_id"])
        connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/owner_link", vol.Optional("language", default="en"): _LANGUAGE})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_owner_link(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The owner's own check link (12 hours), for a check or a room's reference."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_owner_link(msg["language"]))


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/links"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_links(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_links())


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/link_create",
    vol.Required("name"): _NAME,
    vol.Optional("language", default="en"): _LANGUAGE,
    vol.Optional("allow_any_time", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_link_create(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """A cleaner's personal link. Its address is in this answer only: Hey Auri and the hub keep a hash, not the link."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_link_create(msg["name"], msg["language"], msg["allow_any_time"]))


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/link_update",
    vol.Required("link_id"): _ID,
    vol.Optional("name"): _NAME,
    vol.Optional("language"): _LANGUAGE,
    vol.Optional("allow_any_time"): bool,
    vol.Optional("approve_device"): bool,
    vol.Optional("rotate"): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_link_update(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Rename, change the language or the any-time switch, allow a new phone, or a new link (the old one stops)."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        changes = {key: msg[key] for key in ("name", "language", "allow_any_time", "approve_device", "rotate") if key in msg}
        await _answer(connection, msg, checks.async_link_update(msg["link_id"], changes))


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/link_revoke", vol.Required("link_id"): _ID})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_link_revoke(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_link_revoke(msg["link_id"]))


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/references"})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_references(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_references())


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/reference_set",
    vol.Required("session_id"): _ID,
    vol.Required("room"): vol.All(str, vol.Length(min=1, max=40)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_reference_set(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """ "Make this the new reference" for a room of the owner's own check."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_reference_set(msg["session_id"], msg["room"]))


@websocket_api.websocket_command({
    vol.Required("type"): f"{CHECKS_WS}/reference_delete",
    vol.Required("room"): vol.All(str, vol.Length(min=1, max=40)),
})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_reference_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_reference_delete(msg["room"]))


@websocket_api.websocket_command({vol.Required("type"): f"{CHECKS_WS}/keep_for_testing", vol.Required("enabled"): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def _ws_keep_for_testing(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """The owner's yes to Hey Auri keeping this home's check videos for its own testing (a year), or the no."""
    checks = _ready(connection, msg, hass)
    if checks is not None:
        await _answer(connection, msg, checks.async_keep_for_testing(msg["enabled"]))


@callback
def async_register(hass: HomeAssistant) -> None:
    """Once per Home Assistant start (async_setup): the view and the commands outlive config entry reloads."""
    if hass.data.get(f"{DOMAIN}_checks_panel_registered"):
        return
    if hass.http is not None:
        hass.http.register_view(CheckMediaView())
    for command in (_ws_subscribe, _ws_refresh, _ws_review, _ws_missed, _ws_delete, _ws_owner_link, _ws_links,
                    _ws_link_create, _ws_link_update, _ws_link_revoke, _ws_references, _ws_reference_set,
                    _ws_reference_delete, _ws_keep_for_testing):
        websocket_api.async_register_command(hass, command)
    hass.data[f"{DOMAIN}_checks_panel_registered"] = True
