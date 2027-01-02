"""Home checks, on the hub (plan auri-home-checks.md, Phase 3, 2026-12-30).

A home check is a session on Hey Auri's check page (AuriPortal /c/<token>): a cleaner, by a personal link, or the
owner, by a short-lived link from the Home issues panel, films the home room by room; Hey Auri compares the clips with
each room's reference (GPT-6.3 Astra, AuriService apis/checks) and asks for closer photos. The hub's side:
- every few minutes (every minute while a check is under way, hourly while the home has none) the hub calls
  /hub/checks/sync. In go its stays (a cleaner's link opens only between them, unless the owner allows any time), its
  UTC offset (the home's own month and day for the caps), its open Home Issues (a check that sees one again says so
  instead of a new finding) and its rooms. Out come notices (a cleaner started a check, a cleaner's link was opened
  on another phone, a check's findings are ready, a reference was saved), which go to the household's phones, and
  the sessions that changed, kept here;
- a checked session's media are copied to the media folder's hey_auri/checks/<session> (out of backups, kept
  KEEP_DAYS; Hey Auri's copy goes after CLOUD_DAYS): today's video and the reference, each the rooms joined in order,
  and the follow-up photos; then a still (with the finding's box drawn) and a short clip for each finding, made with
  Home Assistant's own ffmpeg;
- the owner reviews each finding in the panel's Checks tab (checks_panel.py): a new Home Issues item, with the still
  and the clip; added to an open item; or not an issue. Or says what the check missed. The decisions go back to Hey
  Auri, which learns from them (the beta is the benchmark), and wait here when it can't be reached;
- cleaners' links (add, change, allow a new phone, a new link, remove), the owner's own link, the rooms' references,
  and the "keep for testing" switch, all passed through to Hey Auri.
Nothing from a check reaches the Home Issues list until the owner decides. Words that say who found a problem (a
cleaner's name) stay on the hub: Fix for me leaves them out (issue_repairs._PROVENANCE).
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from datetime import UTC, datetime, timedelta, tzinfo
import json
import logging
from pathlib import Path
import re
import secrets
import shutil
from typing import TYPE_CHECKING, Any
import uuid

import aiohttp
from yarl import URL

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .bookings.schedule import current_stay
from .const import DOMAIN, RUNTIME_CHECKS
from .exceptions import SaaSRequestError
from .issue_items import WALKTHROUGH, clean, ffmpeg_binary

if TYPE_CHECKING:
    from .bookings.schedule import Stay
    from .issue_items import Item
    from .issues import AuriIssues
    from .saas_client import SaaSClient

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
HUB_PATH = "/hub/checks/"
TICK = timedelta(minutes=1)
SYNC_EVERY = timedelta(minutes=5)
SYNC_LIVE = timedelta(minutes=1)  # while a check is under way, so the panel follows it
SYNC_OFF = timedelta(hours=1)  # while the home has no checks, or Hey Auri can't be reached
LIVE_FOR = timedelta(hours=3)  # an open session nobody touched for this long isn't followed every minute
FRESH = timedelta(seconds=30)  # the panel opening syncs, unless one just ran
SINCE_OVERLAP = timedelta(minutes=1)  # Hey Auri's times are to the second: ask a minute back, and keep the newest
KEEP_DAYS = 90  # a session and its media on the hub; what the owner put on Home issues stays
CLOUD_DAYS = 7  # Hey Auri's copy of a session's media (its bucket's lifecycle)
KEPT_CLOUD_DAYS = 365  # ... while the home keeps its checks for testing (AuriService check_service.media_until)
COPY_TRIES = 3
MEDIA_URL = "/api/hey_auri_client/check_media"
MEDIA_FOLDER = ("hey_auri", "checks")
MAX_VIDEO_BYTES = 800 * 1024 * 1024  # a joined video: at most 9 minutes at 720p
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_REQUEST_VIDEO_BYTES = 200 * 1024 * 1024  # a request's one video: at most a minute at 720p
DOWNLOAD_TIMEOUT_SECONDS = 1800
FFMPEG_TIMEOUT_SECONDS = 120
CLIP_BEFORE_SECONDS, CLIP_SECONDS = 2.0, 6.0  # a finding's clip: from just before its moment
FRAME = (1280, 720)  # the joined videos' frame (AuriService check_media.cut), where findings' boxes are given
MAX_STAYS, MAX_OPEN_ISSUES, MAX_ROOMS = 40, 50, 12  # as AuriService takes them
MAX_TOLD = 5  # notices pushed to the phones from one sync; the rest in one line
TELL_WITHIN = timedelta(days=1)  # older notices (a hub that was off for days) aren't pushed
MAX_OUTBOX_TRIES = 20
NOTIFY_TITLE = "Home checks"
DECISIONS = ("new", "add", "not_an_issue")
PROVENANCE = "Found in the home check"  # every note a check adds starts so (issue_repairs keeps it off Fix for me)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_TIME = re.compile(r"^(\d{1,3}):(\d{1,2}(?:\.\d+)?)$")
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class CheckRequestError(Exception):
    """A home-check request couldn't be done: a sentence for the page, with Hey Auri's code and status if it gave them."""

    def __init__(self, message: str, code: str = "", status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status

    @property
    def lasting(self) -> bool:
        """Hey Auri refused it for good (sending it again won't help): any 4xx but a rate limit."""
        return self.status is not None and 400 <= self.status < 500 and self.status != 429


class _CopyError(Exception):
    """A session's media couldn't be copied to the hub."""


def get_checks(hass: HomeAssistant) -> AuriChecks | None:
    return hass.data.get(DOMAIN, {}).get("runtime", {}).get(RUNTIME_CHECKS)


# ── words ───────────────────────────────────────────────────────────────────────


def day_text(iso_value: Any) -> str:
    """A date as the household reads it, in the home's time zone: "Dec 30"."""
    moment = dt_util.parse_datetime(str(iso_value or ""))
    if moment is None:
        moment = dt_util.utcnow()
    local = dt_util.as_local(moment)
    return f"{_MONTHS[local.month - 1]} {local.day}"


def check_title(session: Mapping[str, Any] | None, who: Any = None) -> str:
    """ "Dana's home check", "Your home check" (the owner's own), or "A home check"."""
    session = session or {}
    if session.get("role") == "owner":
        return "Your home check"
    name = clean(who if who is not None else session.get("who"), 60)
    return f"{name}'s home check" if name else "A home check"


def provenance(session: Mapping[str, Any]) -> str:
    """The note a check's finding carries on Home Issues: when, and by whom when a cleaner filmed it."""
    who = clean(session.get("who"), 60) if session.get("role") == "cleaner" else ""
    return f"{PROVENANCE} on {day_text(session.get('created_at'))}" + (f", by {who}" if who else "")


def finding_seconds(value: Any) -> float | None:
    """A finding's moment ("m:ss" in its video, or seconds) as seconds; None when it has none (a spoken report)."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{1,4}(?:\.\d+)?", text):
        return float(text)
    match = _TIME.match(text)
    if match is None:
        return None
    seconds = float(match.group(2))
    return int(match.group(1)) * 60 + seconds if seconds < 60 else None


def _to_review(finding: Mapping[str, Any]) -> bool:
    """A finding the owner still has to decide on: not cleared by a closer photo."""
    return finding.get("status") != "cleared"


def notice_text(notice: Mapping[str, Any], session: Mapping[str, Any] | None) -> str | None:
    """What the household's phones say about one of Hey Auri's notices (None: nothing to say)."""
    event = notice.get("event")
    if event == "session_started":
        if notice.get("role") != "cleaner":
            return None  # the owner started it
        return f"{clean(notice.get('who'), 60) or 'Your cleaner'} started a home check."
    if event == "new_device":
        name = clean(notice.get("name"), 60) or "A cleaner"
        return (f"{name}'s home check link was opened on another phone, and refused. If it was {name}, allow the new "
                "phone in Home issues, Checks, Cleaners.")
    if event == "findings_ready":
        title = check_title(session, notice.get("who") if not session else None)
        try:
            count = max(0, int(notice.get("findings") or 0))
        except (TypeError, ValueError):
            count = 0
        failed = notice.get("failed") is True
        if not count:
            if failed:
                return f"{title} couldn't be compared with the reference. You can watch it in Home issues, Checks."
            return f"{title} found nothing to review."
        found = [f for f in (session or {}).get("findings") or [] if _to_review(f) and f.get("source") == "check"]
        names = [f"{clean(f.get('object'), 60)} ({clean(f.get('room'), 40)})" if clean(f.get("room"), 40)
                 else clean(f.get("object"), 60) for f in found[:3] if clean(f.get("object"), 60)]
        more = count - len(names)
        listed = (": " + ", ".join(names) + (f", and {more} more" if more > 0 else "")) if names else ""
        part = " Part of it couldn't be compared." if failed else ""
        return f"{title} found {count} thing{'' if count == 1 else 's'} to review{listed}.{part}"
    if event == "reference_saved":
        rooms = [clean(room, 40) for room in notice.get("rooms") or [] if clean(room, 40)]
        return f"The reference is saved for {', '.join(rooms)}." if rooms else None
    if event == "reference_failed":
        rooms = [clean(room, 40) for room in notice.get("rooms") or [] if clean(room, 40)]
        return (f"The new reference for {', '.join(rooms)} couldn't be saved: that check's videos are no longer in Hey "
                "Auri's cloud. Start a check and choose the reference to film it again.") if rooms else None
    return None


def stays_payload(options: Mapping[str, Any], booked: list[Stay], now: datetime, tz: tzinfo) -> list[dict[str, str]]:
    """The stays Hey Auri needs (a cleaner's link opens between them): the one Guest Settings holds and the booking
    calendar's, those not over yet, in order."""
    pairs: list[tuple[datetime, datetime]] = []
    held = current_stay(options, tz)
    if held is not None and held.check_in is not None and held.check_out is not None:
        pairs.append((held.check_in, held.check_out))
    pairs.extend((stay.check_in, stay.check_out) for stay in booked)
    out: list[dict[str, str]] = []
    seen: set[tuple[datetime, datetime]] = set()
    for start, end in sorted(pairs):
        if end <= now or end <= start or (start, end) in seen:
            continue
        seen.add((start, end))
        out.append({"check_in": start.isoformat(), "check_out": end.isoformat()})
    return out[:MAX_STAYS]


def _service_time(moment: datetime) -> str:
    """A time as Hey Auri writes them (UTC, to the second, "Z"), so its "changed since" comparison holds."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _box(value: Any) -> tuple[int, int, int, int] | None:
    """A finding's box ([x_min, y_min, x_max, y_max] in the joined video's pixels) as x, y, width, height."""
    if not (isinstance(value, list) and len(value) == 4 and all(isinstance(v, (int, float)) for v in value)):
        return None
    width, height = FRAME
    x0, x1 = sorted(min(max(int(v), 0), width - 1) for v in (value[0], value[2]))
    y0, y1 = sorted(min(max(int(v), 0), height - 1) for v in (value[1], value[3]))
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return x0, y0, x1 - x0, y1 - y0


# ── ffmpeg ──────────────────────────────────────────────────────────────────────


async def _run(command: list[str]) -> str | None:
    """Runs ffmpeg; None when it worked, else the last line it said."""
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), FFMPEG_TIMEOUT_SECONDS)
    except TimeoutError:
        process.kill()
        await process.wait()
        return "took too long"
    if process.returncode:
        return (stderr.decode("utf-8", "replace").strip().splitlines() or ["ffmpeg failed"])[-1][:200]
    return None


async def cut_still(binary: str, video: Path, at: float, box: tuple[int, int, int, int] | None, target: Path) -> str | None:
    """The frame at a finding's moment, with its box drawn in red."""
    draw = ["-vf", "drawbox=x={}:y={}:w={}:h={}:color=red@0.9:t=5".format(*box)] if box else []
    return await _run([
        binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, at):.2f}", "-i", str(video),
        "-frames:v", "1", *draw, "-q:v", "3", str(target),
    ])


async def cut_clip(binary: str, video: Path, at: float, target: Path) -> str | None:
    """A few seconds around a finding's moment, as an MP4 every browser plays."""
    return await _run([
        binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, at - CLIP_BEFORE_SECONDS):.2f}",
        "-i", str(video), "-t", f"{CLIP_SECONDS:.0f}", "-map", "0:v:0", "-map", "0:a:0?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-threads", "2",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(target),
    ])


def _remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _remove_file(*paths: Path) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


# ── the hub's side ──────────────────────────────────────────────────────────────


class AuriChecks:
    """The home's checks: syncing with Hey Auri, telling the household, the media copies, and the owner's decisions."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        issues: AuriIssues,
        client: Callable[[], SaaSClient | None],
        stays: Callable[[], list[Stay]] | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.issues = issues
        self.items = issues.items
        self._client = client
        self._stays = stays or list
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_checks_{entry.entry_id}")
        media = (getattr(hass.config, "media_dirs", None) or {}).get("local") or hass.config.path("media")
        self.root = Path(media).joinpath(*MEDIA_FOLDER)
        # What Hey Auri last said: whether the home has checks, what's left this month, the switch; and any error.
        self.status: dict[str, Any] = {}
        self.sessions: dict[str, dict[str, Any]] = {}  # by id, as Hey Auri sent them (its review_view)
        # By session, what only the hub has: its media's keys and files, the owner's decisions, the copy's state.
        self.local: dict[str, dict[str, Any]] = {}
        self._since = ""
        self._outbox: list[dict[str, Any]] = []  # decisions Hey Auri didn't get yet
        self._hidden: list[str] = []  # sessions deleted here, never brought back by a sync
        self._keys: dict[str, Path] = {}  # a media key, and its file
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._tasks: set[asyncio.Task] = set()
        self._sync_lock = asyncio.Lock()
        self._copy_lock = asyncio.Lock()
        self._copying: set[str] = set()
        self._last_sync: datetime | None = None
        self._last_try: datetime | None = None
        self._started = False

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def async_start(self) -> None:
        saved = await self._store.async_load() or {}
        self.status = dict(saved.get("status") or {})
        self.sessions = {sid: s for sid, s in (saved.get("sessions") or {}).items() if isinstance(s, dict)}
        self.local = {sid: s for sid, s in (saved.get("local") or {}).items() if isinstance(s, dict)}
        self._since = str(saved.get("since") or "")
        self._outbox = [e for e in saved.get("outbox") or [] if isinstance(e, dict)]
        self._hidden = [str(s) for s in saved.get("hidden") or []]
        for local in self.local.values():
            if (local.get("copy") or {}).get("state") == "copying":
                local["copy"] = {**local["copy"], "state": "failed", "error": "Home Assistant restarted while copying"}
        self._index()
        self._started = True
        self._unsubs.append(async_track_time_interval(self.hass, self._async_tick, TICK))
        self._spawn(self._async_tick(), "first sync")  # in the background: Home Assistant's start doesn't wait

    @callback
    def async_stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()
        for task in list(self._tasks):
            task.cancel()
        self._started = False

    def _spawn(self, job: Coroutine[Any, Any, Any], name: str) -> None:
        task = self.hass.async_create_background_task(job, f"{DOMAIN} checks {name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: {
            "status": self.status, "sessions": self.sessions, "local": self.local, "since": self._since,
            "outbox": self._outbox, "hidden": self._hidden,
        }, 1)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Called after every change (the panel's subscriptions)."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    @callback
    def _changed(self) -> None:
        self._save()
        for listener in list(self._listeners):
            listener()

    def _local(self, session_id: str) -> dict[str, Any]:
        local = self.local.setdefault(session_id, {})
        for name in ("files", "joined", "photos", "videos", "finding_media", "decisions"):
            local.setdefault(name, {})
        local.setdefault("missed", [])
        return local

    def _index(self) -> None:
        self._keys = {
            key: self.root / session_id / name
            for session_id, local in self.local.items()
            for key, name in (local.get("files") or {}).items()
            if _KEY.match(str(key)) and isinstance(name, str) and "/" not in name and "\\" not in name and ".." not in name
        }

    def media_path(self, key: str) -> Path | None:
        """A copied file by its key (checks_panel.CheckMediaView); None when there's none."""
        return self._keys.get(str(key or "")) if _KEY.match(str(key or "")) else None

    def _keep(self, session_id: str, path: Path) -> str:
        """A key for a copied file of the session (its link in the panel)."""
        key = secrets.token_urlsafe(24)
        self._local(session_id)["files"][key] = path.name
        self._keys[key] = path
        return key

    def _file(self, session_id: str, key: Any) -> Path | None:
        name = ((self.local.get(session_id) or {}).get("files") or {}).get(str(key or ""))
        return self.root / session_id / name if name else None

    # ── talking to Hey Auri ───────────────────────────────────────────────────

    async def _call(self, action: str, payload: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
        client = self._client()
        if client is None:
            raise CheckRequestError("Hey Auri isn't connected yet: try again in a moment.", "not_connected")
        try:
            return await client.post_json(f"{HUB_PATH}{action.replace('_', '-')}", payload, timeout_seconds=timeout)
        except SaaSRequestError as err:
            status = getattr(err, "status_code", None)
            try:
                body = json.loads(getattr(err, "response_body", "") or "{}")
            except (TypeError, ValueError):
                body = {}
            body = body if isinstance(body, dict) else {}
            code, message = str(body.get("error") or ""), body.get("message")
            if status == 404 and not code:
                raise CheckRequestError("Home checks aren't available from Hey Auri yet.", "not_available", status) from err
            if status == 429:
                raise CheckRequestError(message or "Too many requests for now: try again later.", code or "too_many_requests",
                                        status) from err
            if status in (401, 403) and not code:
                raise CheckRequestError("Hey Auri didn't accept this hub's request.", "not_accepted", status) from err
            raise CheckRequestError(str(message or "Hey Auri couldn't do that."), code or "failed", status) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CheckRequestError("Hey Auri can't be reached right now.", "unreachable") from err

    # ── syncing ───────────────────────────────────────────────────────────────

    def _live(self) -> bool:
        """A check under way: the hub follows it every minute."""
        cutoff = dt_util.utcnow() - LIVE_FOR
        for session in self.sessions.values():
            changed = dt_util.parse_datetime(str(session.get("updated_at") or session.get("created_at") or ""))
            if session.get("state") in ("open", "checking") and changed is not None and changed >= cutoff:
                return True
        return False

    async def _async_tick(self, _now: Any = None) -> None:
        now = dt_util.utcnow()
        await self._async_prune(now)
        if self.status.get("enabled") is not True:
            every = SYNC_OFF
        else:
            every = SYNC_LIVE if self._live() else SYNC_EVERY
        if self._last_try is None or now - self._last_try >= every - timedelta(seconds=5):
            await self.async_sync()

    @callback
    def note_panel_open(self) -> None:
        """The panel opened (or asked again): a sync now, unless one just ran or is running."""
        if self._sync_lock.locked():
            return
        if self._last_try is None or dt_util.utcnow() - self._last_try >= FRESH:
            self._spawn(self.async_sync(), "sync")

    def _sync_payload(self, full: bool) -> dict[str, Any]:
        """What the sync sends. A home without checks sends nothing about itself: it only asks whether it has them."""
        if not full:
            return {"since": self._since}
        now = dt_util.now()
        tz = dt_util.get_default_time_zone()
        offset = now.utcoffset()
        try:
            booked = self._stays()
        except Exception:  # noqa: BLE001 (the stays are a help; a sync goes without them)
            _LOGGER.debug("Couldn't read the booking calendar's stays for home checks", exc_info=True)
            booked = []
        registry = ar.async_get(self.hass)
        rooms = sorted({clean(area.name, 40) for area in registry.async_list_areas() if clean(area.name, 40)}, key=str.casefold)
        return {
            "stays": stays_payload(self.entry.options, booked, now, tz),
            "utc_offset_minutes": int(offset.total_seconds() // 60) if offset is not None else 0,
            "open_issues": [{"id": item.id, "summary": item.summary, "room": item.room}
                            for item in self.items.open_items()[:MAX_OPEN_ISSUES]],
            "rooms": rooms[:MAX_ROOMS],
            "since": self._since,
        }

    async def async_sync(self) -> dict[str, Any]:
        """One sync with Hey Auri (two when the home just got checks: the second sends its stays, issues and rooms).
        Errors stay in the status (the panel shows them) and are never raised."""
        async with self._sync_lock:
            for _ in range(2):
                full = self.status.get("enabled") is True
                self._last_try = dt_util.utcnow()
                try:
                    answer = await self._call("sync", self._sync_payload(full))
                except CheckRequestError as err:
                    if err.code != self.status.get("error_code"):
                        _LOGGER.info("Home checks: the sync with Hey Auri didn't work: %s", err)
                    self.status = {**self.status, "error": str(err), "error_code": err.code,
                                   "enabled": False if err.code == "not_available" else self.status.get("enabled")}
                    self._changed()
                    return self.status
                self._last_sync = dt_util.utcnow()
                await self._async_apply_sync(answer)
                if full or self.status.get("enabled") is not True:
                    break
        if self.status.get("enabled") is True:
            await self._async_flush_outbox()
        self._copy_what_is_new()
        return self.status

    async def _async_apply_sync(self, answer: Mapping[str, Any]) -> None:
        try:
            sessions_left = max(0, int(answer.get("sessions_left") or 0))
            cad_left = max(0.0, float(answer.get("cad_left") or 0))
        except (TypeError, ValueError):
            sessions_left, cad_left = 0, 0.0
        self.status = {
            "enabled": answer.get("enabled") is True, "sessions_left": sessions_left, "cad_left": round(cad_left, 2),
            "keep_for_testing": answer.get("keep_for_testing") is True, "synced_at": dt_util.utcnow().isoformat(),
            "error": None, "error_code": None,
        }
        for session in answer.get("sessions") or []:
            session_id = str((session or {}).get("session_id") or "") if isinstance(session, dict) else ""
            if session_id and session_id not in self._hidden:
                self.sessions[session_id] = session
        moment = dt_util.parse_datetime(str(answer.get("now") or ""))
        if moment is not None:
            self._since = _service_time(moment - SINCE_OVERLAP)
        self._changed()
        await self._async_tell(answer.get("notices") or [])

    async def _async_tell(self, notices: list[Any]) -> None:
        """Hey Auri's notices, to the household's phones (each notice comes once)."""
        cutoff = dt_util.utcnow() - TELL_WITHIN
        texts: list[str] = []
        for notice in notices:
            if not isinstance(notice, dict):
                continue
            at = dt_util.parse_datetime(str(notice.get("at") or ""))
            if at is not None and at < cutoff:
                continue
            text = notice_text(notice, self.sessions.get(str(notice.get("session_id") or "")))
            if text:
                texts.append(text)
        for text in texts[:MAX_TOLD]:
            await self.issues.async_notify(title=NOTIFY_TITLE, message=text)
        if len(texts) > MAX_TOLD:
            await self.issues.async_notify(title=NOTIFY_TITLE,
                                           message=f"And {len(texts) - MAX_TOLD} more: see Home issues, Checks.")

    async def _async_prune(self, now: datetime) -> None:
        """Sessions older than KEEP_DAYS go, with their media (what the owner put on Home issues stays)."""
        cutoff = now - timedelta(days=KEEP_DAYS)
        for session_id, session in list(self.sessions.items()):
            created = dt_util.parse_datetime(str(session.get("created_at") or ""))
            if created is not None and created < cutoff:
                await self.async_delete(session_id)

    # ── the media copies ──────────────────────────────────────────────────────

    @staticmethod
    def _video_side(finding: Mapping[str, Any]) -> str:
        """Which joined video a finding's moment is in: the reference (video 1: a missing thing) or today's."""
        return "reference" if str(finding.get("video")) == "1" else "today"

    def _wanted(self, session: Mapping[str, Any]) -> tuple[set[str], set[str], set[str]]:
        """What a session's copy still lacks: joined videos (by group), photos and requests' videos (by upload), and the
        cuts of findings whose video is here."""
        session_id = str(session.get("session_id") or "")
        local = self.local.get(session_id) or {}
        joined, photos, cuts = local.get("joined") or {}, local.get("photos") or {}, local.get("finding_media") or {}
        videos = local.get("videos") or {}
        groups = {str(g.get("index")) for g in session.get("groups") or []
                  if isinstance(g, dict) and g.get("layout_today") and str(g.get("index")) not in joined}
        uploads = {str(u.get("id")) for u in session.get("uploads") or []
                   if isinstance(u, dict) and u.get("state") in ("ready", "answered")
                   and ((u.get("kind") == "photo" and str(u.get("id")) not in photos)
                        or (u.get("kind") == "clip" and u.get("request_id") and str(u.get("id")) not in videos))}
        findings = {str(f.get("id")) for f in session.get("findings") or []
                    if isinstance(f, dict) and finding_seconds(f.get("time")) is not None and str(f.get("id")) not in cuts
                    and (joined.get(str(f.get("group"))) or {}).get(self._video_side(f))}
        return groups, uploads, findings

    @callback
    def _copy_what_is_new(self) -> None:
        """After each sync: copy what a checked session has that the hub hasn't (one session at a time)."""
        cloud_cutoff = dt_util.utcnow() - timedelta(days=CLOUD_DAYS)
        for session_id, session in self.sessions.items():
            if session.get("kind") != "check" or session.get("state") not in ("followup", "done") or session_id in self._copying:
                continue
            copy = (self.local.get(session_id) or {}).get("copy") or {}
            if copy.get("state") == "failed" and int(copy.get("tries") or 0) >= COPY_TRIES:
                continue  # the panel says so; deleting the session from the hub is the owner's way out
            groups, uploads, findings = self._wanted(session)
            created = dt_util.parse_datetime(str(session.get("created_at") or ""))
            fetch = bool(groups or uploads)
            if fetch and (copy.get("state") == "expired" or (created is not None and created < cloud_cutoff)):
                if copy.get("state") != "expired":  # Hey Auri's copy is gone: what's here is all there is
                    self._local(session_id)["copy"] = {"state": "expired", "at": dt_util.utcnow().isoformat()}
                    self._changed()
                fetch = False
            if not (fetch or findings):
                continue
            self._copying.add(session_id)
            self._spawn(self._async_copy(session_id, fetch), f"copy {session_id}")

    async def _async_copy(self, session_id: str, fetch: bool) -> None:
        try:
            async with self._copy_lock:
                await self._async_copy_now(session_id, fetch)
        finally:
            self._copying.discard(session_id)

    async def _async_copy_now(self, session_id: str, fetch: bool) -> None:
        session = self.sessions.get(session_id)
        if session is None:
            return
        local = self._local(session_id)
        before = dict(local.get("copy") or {})
        tries = int(before.get("tries") or 0)
        folder = self.root / session_id
        if fetch:
            local["copy"] = {"state": "copying", "at": dt_util.utcnow().isoformat(), "tries": tries}
            self._changed()
        try:
            await self.hass.async_add_executor_job(lambda: folder.mkdir(parents=True, exist_ok=True))
            if fetch:
                groups, uploads, _ = self._wanted(session)
                answer = await self._call("media", {"session_id": session_id})
                for joined in answer.get("joined") or []:
                    index = str(joined.get("index"))
                    if index not in groups:
                        continue
                    entry: dict[str, str] = {}
                    for side in ("today", "reference"):
                        if joined.get(side):
                            path = folder / f"group{index}-{side}.mp4"
                            await self._download(str(joined[side]), path, MAX_VIDEO_BYTES)
                            entry[side] = self._keep(session_id, path)
                    local["joined"][index] = entry
                clips = {str(u.get("id")) for u in session.get("uploads") or [] if isinstance(u, dict) and u.get("kind") == "clip"}
                for upload in answer.get("files") or []:
                    upload_id = str(upload.get("upload_id") or "")
                    if upload_id not in uploads or not upload.get("url") or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", upload_id):
                        continue
                    if upload.get("kind") == "photo" and upload_id not in clips:
                        path = folder / f"photo-{upload_id}.jpg"
                        await self._download(str(upload["url"]), path, MAX_PHOTO_BYTES)
                        local["photos"][upload_id] = self._keep(session_id, path)
                    elif upload.get("kind") == "clip" and upload_id in clips:  # a request's video (rooms' clips aren't wanted)
                        path = folder / f"video-{upload_id}.mp4"
                        await self._download(str(upload["url"]), path, MAX_REQUEST_VIDEO_BYTES)
                        local["videos"][upload_id] = self._keep(session_id, path)
                # What Hey Auri had nothing for won't come later: not asked for again.
                for index in groups - set(local["joined"]):
                    local["joined"][index] = {}
                for upload_id in uploads - set(local["photos"]) - set(local["videos"]):
                    local["videos" if upload_id in clips else "photos"][upload_id] = None
            await self._async_cut_findings(session_id, session, folder)
            local["copy"] = {"state": "done", "at": dt_util.utcnow().isoformat()} if fetch or before.get("state") != "expired" \
                else before
        except Exception as err:  # noqa: BLE001 (any failure leaves the session as it was, for the next try)
            _LOGGER.warning("Home checks: couldn't copy a session's videos to the hub: %s", err)
            local["copy"] = {"state": "failed", "at": dt_util.utcnow().isoformat(), "error": str(err)[:200],
                             "tries": tries + 1}
        self._changed()

    async def _async_cut_findings(self, session_id: str, session: Mapping[str, Any], folder: Path) -> None:
        """A still with its box, and a short clip, for each finding with a moment in a video copied here."""
        local = self._local(session_id)
        binary = ffmpeg_binary(self.hass)
        for finding in session.get("findings") or []:
            finding_id = str(finding.get("id") or "")
            at = finding_seconds(finding.get("time"))
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", finding_id) or at is None or finding_id in local["finding_media"]:
                continue
            video = self._file(session_id, (local["joined"].get(str(finding.get("group"))) or {}).get(self._video_side(finding)))
            if video is None or not await self.hass.async_add_executor_job(video.is_file):
                continue
            media: dict[str, str] = {}
            still = folder / f"{finding_id}.jpg"
            if await cut_still(binary, video, at, _box(finding.get("box")), still) is None:
                media["still"] = self._keep(session_id, still)
            clip = folder / f"{finding_id}.mp4"
            if await cut_clip(binary, video, at, clip) is None:
                media["clip"] = self._keep(session_id, clip)
            local["finding_media"][finding_id] = media

    async def _download(self, url: str, path: Path, limit: int) -> None:
        """A file from Hey Auri's cloud (an hour-long link), to the hub, in pieces."""
        partial = path.with_name(path.name + ".part")
        hass = self.hass
        try:
            async with async_get_clientsession(hass).get(
                URL(url, encoded=True), timeout=aiohttp.ClientTimeout(total=DOWNLOAD_TIMEOUT_SECONDS)
            ) as response:
                if response.status != 200:
                    raise _CopyError(f"Hey Auri's cloud answered HTTP {response.status}")
                handle = await hass.async_add_executor_job(partial.open, "wb")
                size = 0
                try:
                    async for chunk in response.content.iter_chunked(1024 * 1024):
                        size += len(chunk)
                        if size > limit:
                            raise _CopyError("a file was larger than the hub takes")
                        await hass.async_add_executor_job(handle.write, chunk)
                finally:
                    await hass.async_add_executor_job(handle.close)
            await hass.async_add_executor_job(partial.replace, path)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise _CopyError(f"the download stopped ({type(err).__name__})") from err
        finally:
            await hass.async_add_executor_job(_remove_file, partial)

    # ── the panel ─────────────────────────────────────────────────────────────

    def payload(self) -> dict[str, Any]:
        """The status and the sessions as the panel shows them: newest first, with the hub's links and decisions."""
        sessions = sorted(self.sessions.values(), key=lambda s: str(s.get("created_at") or ""), reverse=True)
        return {"status": self.status, "sessions": [self._session_payload(s) for s in sessions]}

    def _session_payload(self, session: Mapping[str, Any]) -> dict[str, Any]:
        session_id = str(session.get("session_id") or "")
        local = self.local.get(session_id) or {}
        url = lambda key: f"{MEDIA_URL}/{key}" if key else None  # noqa: E731
        decisions = local.get("decisions") or {}
        photos = local.get("photos") or {}
        videos = local.get("videos") or {}
        findings = []
        for finding in session.get("findings") or []:
            finding_id = str(finding.get("id") or "")
            media = (local.get("finding_media") or {}).get(finding_id) or {}
            decided = decisions.get(finding_id) or ({"decision": finding["decision"]} if finding.get("decision") else None)
            findings.append({
                **{key: finding.get(key) for key in ("id", "group", "room", "kind", "object", "description", "confidence",
                                                     "time", "video", "status", "source", "verdict_reason")},
                "still": url(media.get("still")), "clip": url(media.get("clip")),
                "photo": url(photos.get(str(finding.get("photo_id")))) if finding.get("photo_id") else None,
                "closer_video": url(videos.get(str(finding.get("video_id")))) if finding.get("video_id") else None,
                "decided": decided, "to_review": _to_review(finding) and not decided,
            })
        groups = []
        for group in session.get("groups") or []:
            joined = (local.get("joined") or {}).get(str(group.get("index"))) or {}
            groups.append({"index": group.get("index"), "rooms": group.get("rooms") or [],
                           "layout_today": group.get("layout_today") or [], "layout_reference": group.get("layout_reference") or [],
                           "error": group.get("error"), "today": url(joined.get("today")), "reference": url(joined.get("reference"))})
        uploads = {str(u.get("id")): u for u in session.get("uploads") or [] if isinstance(u, dict)}
        requests = []
        for request in session.get("requests") or []:
            answered = [u for u in uploads.values() if u.get("kind") == "photo" and u.get("request_id") == request.get("id")]
            video = next((str(u.get("id")) for u in uploads.values() if u.get("kind") == "clip"
                          and u.get("request_id") == request.get("id") and videos.get(str(u.get("id")))), None)
            requests.append({**{key: request.get(key) for key in ("id", "ask", "why", "room", "finding", "status")},
                             "photos": [url(photos.get(str(u.get("id")))) for u in answered if photos.get(str(u.get("id")))],
                             "video": url(videos.get(video)) if video else None})
        known = [{"id": item.id, "summary": item.summary} for item in
                 (self.items.get(str(i)) for i in session.get("known_again") or []) if item is not None]
        # What the owner said the check missed: the hub's own, and any Hey Auri has that the hub doesn't (a restore).
        missed = [{key: m.get(key) for key in ("text", "room", "at", "item_id")} for m in local.get("missed") or []]
        said = {m["text"] for m in missed}
        missed += [{key: m.get(key) for key in ("text", "room", "at")} for m in session.get("missed") or []
                   if isinstance(m, dict) and m.get("text") not in said]
        cloud_until = self._cloud_until(session)
        return {
            **{key: session.get(key) for key in ("session_id", "kind", "state", "who", "role", "created_at", "done_at",
                                                 "updated_at", "rooms", "error", "kept")},
            "cloud_until": cloud_until.isoformat() if cloud_until else None,
            "title": check_title(session), "findings": findings, "groups": groups, "requests": requests,
            "known_again": known, "missed": missed, "copy": local.get("copy"),
            "to_review": sum(1 for f in findings if f["to_review"]),
        }

    def _cloud_until(self, session: Mapping[str, Any]) -> datetime | None:
        """Until when Hey Auri still has a session's videos (as AuriService's media_until reckons it): CLOUD_DAYS after
        it started, a year while the home keeps its checks for testing. After it, a check can't become a reference."""
        created = dt_util.parse_datetime(str(session.get("created_at") or ""))
        if created is None:
            return None
        keeps = session.get("kept") is True and self.status.get("keep_for_testing") is True
        return created + timedelta(days=KEPT_CLOUD_DAYS if keeps else CLOUD_DAYS)

    # ── the owner's decisions ─────────────────────────────────────────────────

    def _finding(self, session_id: str, finding_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        session = self.sessions.get(str(session_id or ""))
        finding = next((f for f in (session or {}).get("findings") or [] if str(f.get("id")) == str(finding_id or "")), None)
        if session is None or finding is None:
            raise CheckRequestError("That finding isn't there any more.", "unknown_finding")
        return session, finding

    async def async_review(self, session_id: str, finding_id: str, decision: str, item_id: str | None = None) -> dict[str, Any]:
        """New (a Home Issues item with the still and the clip), add (to an item), or not an issue."""
        if decision not in DECISIONS:
            raise CheckRequestError("Pick new, add or not an issue.", "bad_request")
        session, finding = self._finding(session_id, finding_id)
        local = self._local(session_id)
        before = local["decisions"].get(finding_id) or {"decision": finding.get("decision")}
        if before.get("decision") in ("new", "add"):
            raise CheckRequestError("This one is on Home issues already.", "decided")
        description = clean(finding.get("description"), 400)
        item: Item | None = None
        if decision == "new":
            summary = clean(finding.get("object"), 100) or description[:100] or "Found in a home check"
            notes = [provenance(session)]
            if description and description.casefold() != summary.casefold():
                notes.append(description)
            if finding.get("verdict_reason") and finding.get("status") == "confirmed":
                notes.append(f"A closer photo: {clean(finding.get('verdict_reason'), 300)}")
            item = self.items.add(summary[:1].upper() + summary[1:], clean(finding.get("room"), 40), notes)
        elif decision == "add":
            item = self.items.get(str(item_id or ""))
            if item is None:
                raise CheckRequestError("That item isn't on the list.", "no_item")
            self.items.add_note(item, f"Also: {provenance(session)}: {description}")
        if item is not None:
            await self._async_attach(session_id, finding, item)
        local["decisions"][finding_id] = {"decision": decision, "item_id": item.id if item else None,
                                          "at": dt_util.utcnow().isoformat()}
        self._changed()
        await self._async_send("review", {"session_id": session_id, "finding_id": finding_id, "decision": decision})
        return {"item_id": item.id if item else None}

    async def _async_attach(self, session_id: str, finding: Mapping[str, Any], item: Item) -> None:
        """The finding's still, its closer photo and its clip, onto the item (copies: the session's own stay here)."""
        local = self._local(session_id)
        media = local["finding_media"].get(str(finding.get("id"))) or {}
        pictures = [self._file(session_id, media.get("still"))]
        if finding.get("photo_id") and finding.get("status") == "confirmed":
            pictures.append(self._file(session_id, local["photos"].get(str(finding.get("photo_id")))))
        for path in pictures:
            if path is None or not await self.hass.async_add_executor_job(path.is_file):
                continue
            try:
                await self.items.async_add_photo(item.id, await self.hass.async_add_executor_job(path.read_bytes), WALKTHROUGH)
            except ValueError as err:
                _LOGGER.info("Home checks: a still wasn't added to %r: %s", item.summary, err)
        clip = self._file(session_id, media.get("clip"))
        if clip is not None and await self.hass.async_add_executor_job(clip.is_file):
            copy = self.root / ".incoming" / f"{uuid.uuid4().hex}.mp4"

            def _copy() -> None:
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(clip, copy)

            await self.hass.async_add_executor_job(_copy)
            try:
                await self.items.async_add_video_file(item.id, copy, WALKTHROUGH)  # it takes the copy away
            except ValueError as err:
                _LOGGER.info("Home checks: a clip wasn't added to %r: %s", item.summary, err)

    async def async_missed(self, session_id: str, text: str, room: str = "", add_item: bool = False) -> dict[str, Any]:
        """"The check missed something": to Hey Auri (it learns from it), and onto Home issues if the owner wants."""
        session = self.sessions.get(str(session_id or ""))
        text, room = clean(text, 300), clean(room, 40)
        if session is None:
            raise CheckRequestError("That check isn't there any more.", "unknown_session")
        if not any(char.isalnum() for char in text):
            raise CheckRequestError("Say what the check missed, in a few words.", "bad_request")
        item = None
        if add_item:
            notes = [f"Added by the household after the home check on {day_text(session.get('created_at'))}"]
            item = self.items.add(text[:100], room, notes + ([text] if len(text) > 100 else []))
        local = self._local(session_id)
        entry = {"text": text, "room": room, "at": dt_util.utcnow().isoformat(), "item_id": item.id if item else None}
        local["missed"].append(entry)
        self._changed()
        entry["sent"] = await self._async_send("missed", {"session_id": session_id, "text": text, "room": room})
        self._changed()
        return {"item_id": item.id if item else None}

    async def _async_send(self, action: str, body: dict[str, Any]) -> bool:
        """A decision to Hey Auri now, or later from the outbox when it can't be reached. Returns whether it went."""
        try:
            await self._call(action, body)
        except CheckRequestError as err:
            if err.lasting:
                _LOGGER.info("Home checks: Hey Auri refused a %s: %s", action, err)
                return False
            self._outbox.append({"action": action, "body": body, "tries": 0})
            self._save()
            return False
        return True

    async def _async_flush_outbox(self) -> None:
        for entry in list(self._outbox):
            try:
                await self._call(str(entry.get("action")), dict(entry.get("body") or {}))
            except CheckRequestError as err:
                entry["tries"] = int(entry.get("tries") or 0) + 1
                if err.lasting or entry["tries"] >= MAX_OUTBOX_TRIES:
                    self._outbox.remove(entry)
                self._save()
                if not err.lasting:
                    return  # Hey Auri is away again: the rest wait too
                continue
            self._outbox.remove(entry)
            self._mark_sent(entry)
            self._save()

    def _mark_sent(self, entry: Mapping[str, Any]) -> None:
        if entry.get("action") != "missed":
            return
        body = entry.get("body") or {}
        for missed in (self.local.get(str(body.get("session_id"))) or {}).get("missed") or []:
            if missed.get("text") == body.get("text") and not missed.get("sent"):
                missed["sent"] = True
                break

    async def async_delete(self, session_id: str) -> None:
        """A session off the hub, with its media (Hey Auri's copy goes by itself); a sync won't bring it back."""
        session_id = str(session_id or "")
        self.sessions.pop(session_id, None)
        self.local.pop(session_id, None)
        if session_id not in self._hidden:
            self._hidden = [*self._hidden, session_id][-500:]
        self._index()
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session_id):
            await self.hass.async_add_executor_job(_remove_tree, self.root / session_id)
        self._changed()

    # ── passed through to Hey Auri ────────────────────────────────────────────

    async def async_owner_link(self, language: str) -> dict[str, Any]:
        answer = await self._call("owner_link", {"language": clean(language, 16) or "en"})
        return {"url": answer.get("url"), "expires_at": answer.get("expires_at")}

    async def async_links(self) -> dict[str, Any]:
        return {"links": (await self._call("links", {})).get("links") or []}

    async def async_link_create(self, name: str, language: str, allow_any_time: bool) -> dict[str, Any]:
        return await self._call("link_create", {"name": clean(name, 60), "language": clean(language, 16) or "en",
                                                "allow_any_time": allow_any_time})

    async def async_link_update(self, link_id: str, changes: Mapping[str, Any]) -> dict[str, Any]:
        body = {"link_id": link_id, **{k: v for k, v in changes.items()
                                       if k in ("name", "language", "allow_any_time", "approve_device", "rotate")}}
        return await self._call("link_update", body)

    async def async_link_revoke(self, link_id: str) -> dict[str, Any]:
        return await self._call("link_revoke", {"link_id": link_id})

    async def async_references(self) -> dict[str, Any]:
        return {"references": (await self._call("references", {})).get("references") or []}

    async def async_reference_set(self, session_id: str, room: str) -> dict[str, Any]:
        session = self.sessions.get(str(session_id or ""))
        if session is None or session.get("role") != "owner":
            raise CheckRequestError("Only your own checks can become the reference.", "owner_only")
        return await self._call("reference_set", {"session_id": session_id, "room": clean(room, 40)})

    async def async_reference_delete(self, room: str) -> dict[str, Any]:
        return await self._call("reference_delete", {"room": clean(room, 40)})

    async def async_keep_for_testing(self, enabled: bool) -> dict[str, Any]:
        answer = await self._call("keep_for_testing", {"enabled": enabled})
        self.status = {**self.status, "keep_for_testing": answer.get("keep_for_testing") is True}
        self._changed()
        return {"keep_for_testing": self.status["keep_for_testing"]}


__all__ = ["AuriChecks", "CheckRequestError", "get_checks", "notice_text", "provenance", "stays_payload"]
