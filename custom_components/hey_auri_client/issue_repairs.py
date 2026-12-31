"""Fix for me, on the hub (plan auri-home-issues-panel.md, Phase 2, 2026-12-21).

On the Home issues page an administrator picks problems and presses Fix for me. After a confirm screen (the
problems, their photos and videos, the contact details and the address a repair company gets) the hub sends them to
Hey Auri (AuriService apis/repairs, signed like every hub request):
- start: the problems with their words and attachments' sizes; Hey Auri answers an upload link for each attachment;
- the hub puts each photo and video straight into Hey Auri's bucket in Canada through its link;
- confirm: Hey Auri keeps what arrived, and tells its office.
Staff then email a repair company, which books, starts and finishes the work on a page of its own. Each change
moves the account's `repairs_changed_at`, which every answer from Hey Auri carries (saas_client.on_repairs_changed):
when it moves, the hub fetches the statuses, keeps them on the items, and tells the household's phones. What the
owner does here (cancel, "it's fixed", reopen) goes back to Hey Auri. Words that say who reported a problem and
when (a guest, a booking code) never leave the hub: only the problem, its room and its details.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import re
from typing import TYPE_CHECKING, Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .exceptions import SaaSRequestError
from .issue_items import IssueItems, clean

if TYPE_CHECKING:
    from .saas_client import SaaSClient

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
HUB_PATH = "/hub/repairs/"
ACTIVE = ("pending", "approved", "scheduled", "in_progress")
OWNER_ACTIONS = ("cancel", "resolved", "reopen")
UPLOAD_TIMEOUT_SECONDS = 600
# Who reported a problem and when (a guest, a stay, a booking code, the cleaner whose home check found it): kept on
# the hub, never sent.
_PROVENANCE = re.compile(r"^(Reported |Mentioned |Added by the household|Also: |Found in the home check)")


class RepairRequestError(Exception):
    """Fix for me couldn't be done: a sentence for the page."""


def shared_details(notes: list[str]) -> list[str]:
    """An item's notes that Fix for me sends (and the confirm screen shows): not the ones about who reported it."""
    return [note for note in notes if not _PROVENANCE.match(note)][:10]


def _when(iso: Any) -> str:
    moment = dt_util.parse_datetime(str(iso or ""))
    if moment is None:
        return ""
    local = dt_util.as_local(moment)
    return f"{local:%a %b} {local.day}, {local:%I:%M %p}".replace(" 0", " ")


def change_text(summary: str, repair: dict[str, Any]) -> str | None:
    """What the household's phones say about a change Hey Auri or the repair company made (None: nothing to say)."""
    company = ((repair.get("company") or {}).get("name") or "").strip()
    phone = ((repair.get("company") or {}).get("phone") or "").strip()
    last = (repair.get("history") or [{}])[-1]
    note = f" {last['note']}" if last.get("note") and last.get("by") == "company" else ""
    status = repair.get("status")
    if status == "approved":
        return f"{summary}: {company or 'A repair company'} will contact you to quote and book it" + (f" ({phone})." if phone else ".")
    if status == "scheduled":
        return f"{summary}: {company or 'The repair company'} is booked for {_when(repair.get('scheduled_for'))}.{note}"
    if status == "in_progress":
        return f"{summary}: {company or 'The repair company'} started on it.{note}"
    if status == "resolved":
        return f"{summary}: {company or 'Hey Auri'} says it's fixed. If it isn't, reopen it in Home issues.{note}"
    if status == "cancelled":
        why = f" {last['note']}" if last.get("note") else ""
        return f"{summary}: Hey Auri couldn't arrange this repair.{why}"
    return None


class IssueRepairs:
    """Sending problems to be fixed, and keeping their repair status on the items."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        items: IssueItems,
        client: Callable[[], SaaSClient | None],
        notify: Callable[..., Awaitable[bool]],
    ) -> None:
        self.hass = hass
        self.items = items
        self._client = client
        self._notify = notify
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_issue_repairs_{entry.entry_id}")
        self.contact: dict[str, str] = {}
        self.address = ""
        self._seen_changed: str | None = None
        self._refresh_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        self.contact = {k: str(v) for k, v in (saved.get("contact") or {}).items() if k in ("name", "phone", "email")}
        self.address = str(saved.get("address") or "")
        self._seen_changed = saved.get("seen_changed") or None

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"contact": self.contact, "address": self.address, "seen_changed": self._seen_changed}, 1
        )

    @callback
    def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    # ── talking to Hey Auri ───────────────────────────────────────────────────

    async def _call(self, action: str, payload: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
        client = self._client()
        if client is None:
            raise RepairRequestError("Hey Auri isn't connected yet: try again in a moment.")
        try:
            return await client.post_json(f"{HUB_PATH}{action}", payload, timeout_seconds=timeout)
        except SaaSRequestError as err:
            status = getattr(err, "status_code", None)
            try:
                message = json.loads(getattr(err, "response_body", "") or "{}").get("message")
            except (TypeError, ValueError):
                message = None
            if status == 404 and not message:
                raise RepairRequestError("Fix for me isn't available from Hey Auri yet.") from err
            if status == 429:
                raise RepairRequestError("Too many repair requests for now: try again later.") from err
            if status in (401, 403):
                raise RepairRequestError("Hey Auri didn't accept this hub's request.") from err
            raise RepairRequestError(message or "Hey Auri couldn't take the request.") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise RepairRequestError("Hey Auri can't be reached right now.") from err

    # ── sending ───────────────────────────────────────────────────────────────

    async def async_send(
        self, item_ids: list[str], *, skip: list[str], contact: dict[str, Any], address: str
    ) -> dict[str, Any]:
        """Fix for me: the problems, the photos and videos not skipped, the contact details and the address."""
        chosen = [self.items.get(item_id) for item_id in dict.fromkeys(item_ids)]
        if not chosen or any(item is None for item in chosen):
            raise RepairRequestError("Pick the problems to fix.")
        if any(item.done or (item.repair or {}).get("status") in ACTIVE for item in chosen):
            raise RepairRequestError("A problem that's fixed, or already being fixed, can't be sent again.")
        contact = {name: clean(contact.get(name), 120) for name in ("name", "phone", "email")}
        address = clean(address, 200)
        skipped = set(skip)
        files: dict[tuple[str, str], Any] = {}
        payload_items = []
        for item in chosen:
            attachments = []
            for attachment in item.attachments:
                if attachment.state != "ready" or attachment.id in skipped:
                    continue
                path = self.items.file_path(item, attachment)
                size = await self.hass.async_add_executor_job(lambda p=path: p.stat().st_size if p.is_file() else 0)
                if size:
                    attachments.append({"id": attachment.id, "kind": attachment.kind, "bytes": size})
                    files[(item.id, attachment.id)] = path
            payload_items.append({
                "item_id": item.id, "summary": item.summary, "room": item.room,
                "details": shared_details(item.notes),
                "attachments": attachments,
            })
        started = await self._call("start", {"contact": contact, "address": address, "items": payload_items})
        request_id = str(started.get("request_id") or "")
        sent = 0
        session = async_get_clientsession(self.hass)
        for upload in started.get("uploads") or []:
            path = files.get((upload.get("item_id"), upload.get("attachment_id")))
            if path is None:
                continue
            try:
                data = await self.hass.async_add_executor_job(path.read_bytes)
                async with session.put(
                    upload["url"], data=data, headers=upload.get("headers") or {},
                    timeout=aiohttp.ClientTimeout(total=UPLOAD_TIMEOUT_SECONDS),
                ) as response:
                    if response.status >= 300:
                        _LOGGER.warning("A photo or video for Fix for me wasn't accepted (HTTP %s)", response.status)
                        continue
                sent += 1
            except (aiohttp.ClientError, TimeoutError, OSError) as err:
                _LOGGER.warning("A photo or video for Fix for me couldn't be sent: %s", err)
        confirmed = await self._call("confirm", {"request_id": request_id})
        self.contact, self.address = contact, address
        self._save()
        self._apply(confirmed.get("request") or {}, notify=False)
        return {"request_id": request_id, "sent": sent, "attachments": len(files)}

    # ── statuses ─────────────────────────────────────────────────────────────

    @callback
    def note_changed(self, changed_at: str) -> None:
        """From any answer of Hey Auri's: the account's repairs changed at this time. Fetch them when it's new."""
        if changed_at == self._seen_changed:
            return
        task = self.hass.async_create_background_task(self._async_refresh_for(changed_at), f"{DOMAIN} repairs")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _async_refresh_for(self, changed_at: str) -> None:
        try:
            await self.async_refresh()
        except RepairRequestError as err:
            _LOGGER.info("Couldn't fetch the repairs' statuses: %s", err)
            return
        self._seen_changed = changed_at
        self._save()

    async def async_refresh(self) -> None:
        async with self._refresh_lock:
            answer = await self._call("status", {})
            for request in answer.get("requests") or []:
                await self._apply_and_tell(request)

    async def async_owner_update(self, item_id: str, action: str) -> None:
        item = self.items.get(item_id)
        if item is None or not item.repair or action not in OWNER_ACTIONS:
            raise RepairRequestError("That problem hasn't been sent to be fixed.")
        answer = await self._call("update", {"request_id": item.repair.get("request_id"), "item_id": item.id, "action": action})
        self._apply(answer.get("request") or {}, notify=False)

    async def _apply_and_tell(self, request: dict[str, Any]) -> None:
        for summary, text in self._apply(request, notify=True):
            await self._notify(title="Home issues", message=text)

    @callback
    def _apply(self, request: dict[str, Any], *, notify: bool) -> list[tuple[str, str]]:
        """A request as Hey Auri sent it, onto its items. Returns what to tell the household about changes others made."""
        told: list[tuple[str, str]] = []
        changed = False
        for entry in request.get("items") or []:
            item = self.items.get(str(entry.get("item_id") or ""))
            if item is None:
                continue  # deleted here meanwhile
            before = item.repair or {}
            repair = {
                "request_id": request.get("request_id"), "status": entry.get("status"), "company": entry.get("company"),
                "scheduled_for": entry.get("scheduled_for"), "history": entry.get("history") or [],
                "request_status": request.get("status"), "sent_at": before.get("sent_at") or request.get("created_at"),
            }
            if repair == before:
                continue
            item.repair = repair
            changed = True
            news = len(repair["history"]) != len(before.get("history") or []) or repair["status"] != before.get("status")
            last_by = (repair["history"] or [{}])[-1].get("by")
            if notify and news and last_by != "owner" and (text := change_text(item.summary, repair)):
                told.append((item.summary, text))
            # Fixed by the company (or Hey Auri): the item is ticked off, until the owner reopens it.
            if repair["status"] == "resolved" and not item.done:
                item.done, item.done_at = True, dt_util.utcnow().isoformat()
            elif repair["status"] in ACTIVE and before.get("status") in ("resolved", "cancelled") and item.done:
                item.done, item.done_at = False, None
        if changed:
            self.items.changed()
        return told
