"""Home Issues: problems with the home that guests report, for the household only (plan auri-guest-issues.md).

The items are kept by Hey Auri Client itself (issue_items.py, from 0.3.0; before, a Local To-do that Home Assistant's
To-do panel showed to every login) and shown in the "Home issues" panel, for administrators only (issues_panel.py).
They're never an entity, so Assist and a guest turn never see them; owner mode reaches them through the
shopping-list tools (list "issues"). Items get on the list four ways:
- report_issue, while a guest tells Auri about a problem, with any photos they sent in the Hey Auri chat; urgent
  ones go to the household's phones at once. A report in other words than an open item's (a loud fan, the fan's
  strange noise) is matched by meaning after Auri has answered (/memory/stay-issues with the report as the
  transcript): the same problem goes on that item as a dated line, with its photos, not on an item of its own. Before a stay's check-in, whoever is here in guest mode isn't its
  guests (a cleaner, the household while presence is wrong): those reports say "between stays", aren't in that
  stay's summary, and every one goes to the household's phones at once;
- the check-out question: from the evening before check-out the hub has Auri ask once whether anything was
  broken (context.stay.ask_issues, as for the guests' name);
- the pass after the stay: just before the stay's guest memory is erased (memory/runtime.py), its
  conversations go to /memory/stay-issues, which lists problems that were mentioned but not reported;
- the household, in the panel (with photos and videos) or by asking Auri.
After each stay the household gets one notification with what the stay added. Auri never tells the next
guests about anything on the list, and never tells a guest whether a problem was known already. Only the
problems reach the household, in neutral words: never quotes or anything else from the conversations.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta, tzinfo
import logging
from typing import TYPE_CHECKING, Any, Mapping

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .bookings.schedule import stay_active
from .const import CONF_BOOKING_ID, CONF_CHECK_IN, CONF_CHECK_OUT, DOMAIN, RUNTIME_ISSUES
from .issue_items import GUEST, HOUSEHOLD, IssueItems, Item, clean, words_key
from .issue_repairs import IssueRepairs
from .memory.config import CONF_MEMORY_LOGIN_PEOPLE
from .memory.guest import CHECK_OUT_GRACE, parse_stay_time, stay_key, stay_not_started
from .memory.identity import LOGIN_SHARED
from .memory.transcript import build_transcript

if TYPE_CHECKING:
    from .memory.api import MemoryApi
    from .memory.store import MemoryStore

_LOGGER = logging.getLogger(__name__)

# The list's name; before 0.3.0 also its Local To-do's, and the storage key its name gave (Local To-do's slugify).
ISSUES_LIST = ("Home Issues", "home_issues")
LOCAL_TODO = "local_todo"
STORAGE_VERSION = 1
TICK = timedelta(minutes=1)
# The check-out question: from this hour the evening before check-out (and at least this long after check-in,
# so a one-night stay isn't asked on arrival) until the stay ends, check-out plus the grace hour.
ASK_FROM_HOUR = 18
ASK_NOT_BEFORE_CHECK_IN = timedelta(hours=12)
# After a stay ends, how long its summary waits for the pass over its conversations (run when guest memory is
# erased, right at the end) before going without it.
SUMMARY_WAIT = timedelta(minutes=10)
PASS_TIMEOUT_SECONDS = 120
MATCH_TIMEOUT_SECONDS = 20  # a report matched by meaning to an open item: in the background, after Auri answers
MAX_SUMMARY_CHARS = 100
MAX_AREA_CHARS = 40
MAX_DETAILS_CHARS = 300
MAX_PHOTOS = 3  # a report's photos from the Hey Auri chat
# What /memory/stay-issues takes: the stay's conversations (the latest when longer) and the open items to match.
MAX_TRANSCRIPT_CHARS = 60_000
MAX_LISTED = 50
MAX_STAYS_KEPT = 6
MAX_NOTIFIED_ITEMS = 6
NO_STAY = "check_in:"  # memory.guest.stay_key for a home with no stay set
_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# ── before 0.3.0: the Local To-do ────────────────────────────────────────────


def issues_list_entry(hass: HomeAssistant) -> ConfigEntry | None:
    """The Local To-do "Home Issues" of a client before 0.3.0 (found by its storage key), until it's imported."""
    return next(
        (entry for entry in hass.config_entries.async_entries(LOCAL_TODO) if entry.data.get("storage_key") == ISSUES_LIST[1]),
        None,
    )


def issues_entity_id(hass: HomeAssistant) -> str | None:
    """That Local To-do's entity id (None when there's none)."""
    entry = issues_list_entry(hass)
    if entry is None:
        return None
    registry = er.async_get(hass)
    return next(
        (item.entity_id for item in er.async_entries_for_config_entry(registry, entry.entry_id) if item.domain == "todo"),
        None,
    )


def get_issues(hass: HomeAssistant) -> AuriIssues | None:
    return hass.data.get(DOMAIN, {}).get("runtime", {}).get(RUNTIME_ISSUES)


# ── words and dates ────────────────────────────────────────────────────────────


def _day(moment: datetime) -> str:
    return f"{_MONTHS[moment.month - 1]} {moment.day}"


def stay_label(options: Mapping[str, Any], tz: tzinfo) -> str:
    """'Dec 19–22', 'Dec 30–Jan 2', or '' without dates."""
    check_in = parse_stay_time(options.get(CONF_CHECK_IN))
    check_out = parse_stay_time(options.get(CONF_CHECK_OUT))
    if check_in and check_out:
        start, end = check_in.astimezone(tz), check_out.astimezone(tz)
        if (start.year, start.month) == (end.year, end.month):
            return f"{_day(start)}–{end.day}"
        return f"{_day(start)}–{_day(end)}"
    if check_out:
        return f"ending {_day(check_out.astimezone(tz))}"
    if check_in:
        return f"from {_day(check_in.astimezone(tz))}"
    return ""


def in_ask_window(options: Mapping[str, Any], now: datetime, tz: tzinfo) -> bool:
    """Whether it's time for the check-out question: from the evening before check-out until the stay ends."""
    check_out = parse_stay_time(options.get(CONF_CHECK_OUT))
    if check_out is None or not stay_active(options, now, tz, CHECK_OUT_GRACE):
        return False
    start = datetime.combine(check_out.astimezone(tz).date() - timedelta(days=1), time(ASK_FROM_HOUR), tzinfo=tz)
    check_in = parse_stay_time(options.get(CONF_CHECK_IN))
    if check_in is not None:
        start = max(start, check_in + ASK_NOT_BEFORE_CHECK_IN)
    return now >= start


def _item_line(summary: str, area: str) -> str:
    return f"{summary} ({area})" if area else summary


def _tail(lines: list[str], max_chars: int) -> str:
    """The latest whole lines that fit in max_chars (the end of a stay matters most)."""
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        line = line[:max_chars]
        if size + len(line) + 1 > max_chars:
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(reversed(kept))


def _todo_items(response: Any) -> list[dict[str, Any]]:
    """The items of a todo.get_items answer."""
    items: list[dict[str, Any]] = []
    for payload in (response or {}).values() if isinstance(response, dict) else ():
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            items.extend(item for item in payload["items"] if isinstance(item, dict))
    return items


class AuriIssues:
    """Home Issues: guests' reports, the check-out question, the pass after each stay, and telling the household."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        memory_api: MemoryApi | None = None,
        client: Callable[[], Any] | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._api = memory_api
        self.items = IssueItems(hass, entry)
        # Fix for me: problems sent to Hey Auri to be fixed, and their repair status (issue_repairs.py).
        self.repairs = IssueRepairs(hass, entry, self.items, client or (lambda: None), self.async_notify)
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_issues_{entry.entry_id}")
        # By stay (memory.guest.stay_key): its label, booking and end, whether Auri asked the check-out question,
        # what it added, whether the pass ran and whether the household was told.
        self._stays: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()  # reports, the pass and the summary never interleave
        self._unsubs: list[CALLBACK_TYPE] = []
        self._started = False

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def async_start(self) -> None:
        await self.items.async_load()
        await self.repairs.async_load()
        saved = await self._store.async_load() or {}
        stays = saved.get("stays")
        self._stays = {key: value for key, value in stays.items() if isinstance(value, dict)} if isinstance(stays, dict) else {}
        self._started = True
        self._unsubs.append(async_track_time_interval(self.hass, self._async_tick, TICK))
        await self._async_tick()

    @callback
    def async_stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()
        self.items.stop()
        self.repairs.stop()
        self._started = False

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(lambda: {"stays": self._stays}, 1)

    # ── the list ─────────────────────────────────────────────────────────────

    @callback
    def _add(self, summary: str, area: str, details: str, source: str, ref: str) -> tuple[str | None, Item]:
        """Put a problem on the list. Returns its line for the household's notification (new, or "(again)" for an
        open item from an earlier report; None when this stay already has it) and the item."""
        same = self.items.find_open(summary)
        if same is not None:
            if ref and ref in same.description:
                return None, same  # this stay has it already
            self.items.add_note(same, f"Also: {source}")
            return f"{_item_line(same.summary, area)} (again)", same
        item = self.items.add(summary, area, [source, *([details] if details else [])])
        return _item_line(item.summary, item.room), item

    async def _async_attach_chat_photos(self, item: Item, photo_ids: list[str]) -> int:
        """Photos a guest sent in the Hey Auri chat ("[Photo <id>]"), copied onto the item: the chat's guest pictures
        are erased after the stay, the item's copies stay."""
        if not photo_ids:
            return 0
        from .pictures import async_get_pictures  # noqa: PLC0415 (pictures imports the conversation helpers)

        pictures = await async_get_pictures(self.hass)
        attached = 0
        for photo_id in photo_ids[:MAX_PHOTOS]:
            picture = pictures.by_id(str(photo_id).strip())
            path = pictures.file_path(picture.path) if picture is not None else None
            if path is None:
                continue
            try:
                data = await self.hass.async_add_executor_job(path.read_bytes)
                await self.items.async_add_photo(item.id, data, GUEST)
                attached += 1
            except (OSError, ValueError) as err:
                _LOGGER.warning("Couldn't add a guest's photo to the Home Issues item %r: %s", item.summary, err)
        return attached

    # ── stays ────────────────────────────────────────────────────────────────

    def _record(self, options: Mapping[str, Any]) -> dict[str, Any]:
        """The record of the options' current stay, kept from while it's under way (the next booking replaces its dates)."""
        key = stay_key(options)
        record = self._stays.get(key)
        if record is None:
            check_out = parse_stay_time(options.get(CONF_CHECK_OUT))
            end = check_out + CHECK_OUT_GRACE if check_out else None
            record = {
                "label": stay_label(options, dt_util.get_default_time_zone()),
                "booking": clean(options.get(CONF_BOOKING_ID), 40),
                "end": end.isoformat() if end else None,
                "asked": False,
                "added": [],
                "passed": False,
                "notified": False,
            }
            self._stays[key] = record
            while len(self._stays) > MAX_STAYS_KEPT:
                self._stays.pop(next(iter(self._stays)))
            self._save()
        return record

    @staticmethod
    def _ref(record: Mapping[str, Any]) -> str:
        """'Dec 19–22, booking HMTESTF003': which stay, in an item's notes."""
        parts = [str(record.get("label") or "")]
        if record.get("booking"):
            parts.append(f"booking {record['booking']}")
        return ", ".join(part for part in parts if part)

    def stay_flags(self, options: Mapping[str, Any]) -> dict[str, Any]:
        """For context.stay: guests' reports can be taken (report_issue), the home's language for them, and
        whether Auri asks the check-out question in this reply (once per stay)."""
        now, tz = dt_util.now(), dt_util.get_default_time_zone()
        record = self._stays.get(stay_key(options)) or {}
        return {
            "issues": True,
            "issues_language": str(self.hass.config.language or "en"),
            "ask_issues": in_ask_window(options, now, tz) and not record.get("asked"),
        }

    @callback
    def mark_asked(self) -> None:
        """Auri asked this stay's guests the check-out question: once per stay."""
        record = self._record(self.entry.options)
        if not record.get("asked"):
            record["asked"] = True
            self._save()

    # ── reports ──────────────────────────────────────────────────────────────

    async def async_report(
        self,
        *,
        summary: Any,
        area: Any = "",
        details: Any = "",
        urgent: bool = False,
        guest: bool = True,
        photos: list[Any] | None = None,
    ) -> dict[str, Any]:
        """report_issue: put a problem on the list (with the photos the guest sent in the Hey Auri chat), and tell
        the household at once when it's urgent.

        The answer never says whether the problem was on the list already: a guest mustn't learn what's on it.
        """
        text = clean(summary, MAX_SUMMARY_CHARS)
        if not any(char.isalnum() for char in text):
            return {"retry": "summary is required: what's wrong, in a few words."}
        room, more = clean(area, MAX_AREA_CHARS), clean(details, MAX_DETAILS_CHARS)
        options = self.entry.options
        tz = dt_util.get_default_time_zone()
        now = dt_util.now().astimezone(tz)
        record: dict[str, Any] | None = None
        ref = ""
        # Before a stay's check-in, whoever is here in guest mode isn't its guests (a cleaner, the household while
        # presence is wrong): not blamed on them, not in their stay's summary, and the household hears of it at once.
        between = guest and stay_not_started(options)
        if between:
            label = stay_label(options, tz)  # "Dec 23–27", or "from Dec 23"
            booking = clean(options.get(CONF_BOOKING_ID), 40)
            # Unlike the stay's own ref ("Dec 23–27, booking B"), so its guests reporting it too still add a line.
            ref = (f"before the {label} stay" if "–" in label else f"before the stay {label}") + (
                f" (booking {booking})" if booking else ""
            )
            source = f"Reported between stays on {_day(now)}, {ref}"
        elif guest:
            record = self._record(options)
            ref = self._ref(record)
            when = "when Auri asked before check-out" if in_ask_window(options, dt_util.now(), tz) else "during their stay"
            source = f"Reported by the guests on {_day(now)}, {when}" + (f" ({ref})" if ref else "")
        else:
            source = "Added by the household"
        async with self._lock:
            new = self.items.find_open(text) is None
            line, item = self._add(text, room, more, source, ref)
            if record is not None and line is not None:
                record["added"].append(line)
                self._save()
        photo_ids = [str(p) for p in photos or [] if str(p or "").strip()] if isinstance(photos, list) else []
        if new and guest and self._api is not None and any(other.id != item.id for other in self.items.open_items()):
            # Maybe an open item in other words: asked after Auri answers (about 2 s), never holding the reply up.
            self.hass.async_create_background_task(
                self._async_match(item, text, room, more, source, ref, record, line, photo_ids), "hey_auri_client issue match"
            )
        else:
            await self._async_attach_chat_photos(item, photo_ids)
        result: dict[str, Any] = {"success": True}
        what = _item_line(text, room)
        if between and (urgent or line is not None):
            # No stay's summary will carry it, and it's when the household can still fix it before the guests come.
            result["host_notified"] = await self.async_notify(
                title="Urgent: a problem was reported between stays" if urgent else "A problem was reported between stays",
                message=f"{what}." + (f" {more}" if more else "") + f" Reported in guest mode {ref}.",
            )
        elif urgent and guest:
            result["host_notified"] = await self.async_notify(
                title="Urgent: the guests reported a problem",
                message=f"{what}." + (f" {more}" if more else "") + (f" Stay {ref}." if ref else ""),
            )
        return result

    async def _async_match(
        self, item: Item, text: str, room: str, more: str, source: str, ref: str,
        record: dict[str, Any] | None, line: str | None, photo_ids: list[str],
    ) -> None:
        """A new report that may be an open item in other words: if Hey Auri says it's the same problem, the report
        goes on that item as a line (with its photos) and the new item goes. Unreachable or unsure: it stays new."""
        from .memory.api import MemoryApiError  # noqa: PLC0415 (memory.api imports the cloud client)

        listed = [other for other in self.items.open_items() if other.id != item.id][:MAX_LISTED]
        said = _item_line(text, room) + (f". {more}" if more else "")
        answer: dict[str, Any] = {}
        try:
            answer = await asyncio.wait_for(
                self._api.stay_issues(
                    scope="guest",
                    language=str(self.hass.config.language or "en"),
                    stay=str((record or {}).get("label") or ""),
                    transcript=f"[{dt_util.now().strftime('%H:%M')}] Guest: {said}",
                    listed=[{"id": index, "summary": other.summary} for index, other in enumerate(listed)],
                ),
                MATCH_TIMEOUT_SECONDS,
            )
        except (MemoryApiError, HomeAssistantError, TimeoutError) as err:
            _LOGGER.debug("Couldn't match a report to the open Home Issues items: %s", err)
        again = [index for index in answer.get("listed_again") or [] if isinstance(index, int) and 0 <= index < len(listed)]
        async with self._lock:
            same = listed[again[0]] if again else None
            if same is not None and self.items.get(same.id) is same and not same.done and self.items.get(item.id) is item:
                had_stay = bool(ref) and ref in same.description
                self.items.add_note(same, f"Also: {source}: {said}")
                await self.items.async_delete(item.id)
                _LOGGER.info("A report went on the open Home Issues item %r: the same problem", same.summary)
                if record is not None and line in record["added"]:
                    record["added"].remove(line)
                    again_line = f"{_item_line(same.summary, same.room)} (again)"
                    if not had_stay and again_line not in record["added"]:
                        record["added"].append(again_line)
                    self._save()
                item = same
        await self._async_attach_chat_photos(item, photo_ids)

    @callback
    def add_by_household(self, summary: Any, room: Any = "") -> tuple[str | None, Item] | None:
        """The household adding a problem (the shopping-list tools' list "issues"); None without words."""
        text = clean(summary, MAX_SUMMARY_CHARS)
        if not any(char.isalnum() for char in text):
            return None
        return self._add(text, clean(room, MAX_AREA_CHARS), "", "Added by the household", "")

    # ── after the stay ───────────────────────────────────────────────────────

    async def async_before_guest_erase(self, store: MemoryStore, stay: Mapping[str, Any]) -> None:
        """The pass over a stay's conversations, just before its guest memory is erased (memory/runtime.py).

        Problems the guests mentioned but didn't report go on the list; open items they mentioned again get a
        line saying so. Then the household hears what the stay added. If Hey Auri can't be reached, the pass is
        skipped: the erase never waits long, and what the guests reported is on the list already.
        """
        key = str(stay.get("stay") or "")
        if not key or key == NO_STAY:
            return
        async with self._lock:
            record = self._stays.setdefault(
                key, {"label": "", "booking": "", "end": None, "asked": False, "added": [], "passed": False, "notified": False}
            )
            if record.get("passed"):
                return
            record["passed"] = True
            self._save()
        found = await self._async_pass(store, record) if self._api is not None else []
        async with self._lock:
            if not record.get("notified"):
                await self._async_send_summary(record)
            elif found:
                await self._async_send_summary(record, lines=found, follow_up=True)

    async def _async_pass(self, store: MemoryStore, record: dict[str, Any]) -> list[str]:
        from .memory.api import MemoryApiError  # noqa: PLC0415 (memory.api imports the cloud client)

        # [start, end): a minute ahead, so the last turn is in even if it was written this very moment.
        rows = await self.hass.async_add_executor_job(store.messages_between, _EPOCH, dt_util.utcnow() + timedelta(minutes=1))
        lines = build_transcript(rows, dt_util.get_default_time_zone(), guest=True)
        if not lines:
            return []
        listed = self.items.open_items()[:MAX_LISTED]
        try:
            answer = await asyncio.wait_for(
                self._api.stay_issues(
                    scope="guest",
                    language=str(self.hass.config.language or "en"),
                    stay=str(record.get("label") or ""),
                    transcript=_tail(lines, MAX_TRANSCRIPT_CHARS),
                    listed=[{"id": index, "summary": item.summary} for index, item in enumerate(listed)],
                ),
                PASS_TIMEOUT_SECONDS,
            )
        except (MemoryApiError, HomeAssistantError, TimeoutError) as err:
            _LOGGER.warning("Couldn't look through the stay's conversations for problems: %s", err)
            return []
        ref = self._ref(record)
        source = "Mentioned by the guests during their stay" + (f" ({ref})" if ref else "")
        found: list[str] = []
        async with self._lock:
            for entry in answer.get("issues") or []:
                if not isinstance(entry, dict):
                    continue
                summary = clean(entry.get("summary"), MAX_SUMMARY_CHARS)
                if not any(char.isalnum() for char in summary):
                    continue
                line, _ = self._add(
                    summary, clean(entry.get("area"), MAX_AREA_CHARS), clean(entry.get("details"), MAX_DETAILS_CHARS),
                    source, ref,
                )
                if line is not None:
                    found.append(line)
            for index in answer.get("listed_again") or []:
                if not isinstance(index, int) or not 0 <= index < len(listed):
                    continue
                item = listed[index]
                if (ref and ref in item.description) or item.id not in {i.id for i in self.items.open_items()}:
                    continue  # this stay's own report, or no longer open
                self.items.add_note(item, f"Also: {source}")
                found.append(f"{item.summary} (again)")
            record["added"].extend(found)
            self._save()
        return found

    async def _async_send_summary(
        self, record: dict[str, Any], *, lines: list[str] | None = None, follow_up: bool = False
    ) -> None:
        """One notification with what a stay added (nothing when it added nothing). Call with self._lock held."""
        shown_lines = list(record.get("added") or []) if lines is None else lines
        record["notified"] = True
        self._save()
        if not shown_lines:
            return
        shown = shown_lines[:MAX_NOTIFIED_ITEMS]
        more = len(shown_lines) - len(shown)
        label = record.get("label")
        stay = f"the {label} stay" if label else "the last stay"
        message = (
            f"From {stay}{', also' if follow_up else ''}: "
            + "; ".join(shown)
            + (f"; and {more} more" if more else "")
            + f". They're on the {ISSUES_LIST[0]} list."
        )
        await self.async_notify(title="What the guests reported", message=message)

    async def _async_tick(self, _now: Any = None) -> None:
        """Every minute: bring in a Local To-do "Home Issues" from before 0.3.0, remember the stay under way, and send
        a stay's summary when its pass didn't (guest memory off, or the pass couldn't run)."""
        if not self.items.legacy_imported:
            await self._async_import_legacy()
        options = self.entry.options
        now, tz = dt_util.now(), dt_util.get_default_time_zone()
        if stay_key(options) != NO_STAY and stay_active(options, now, tz, CHECK_OUT_GRACE):
            self._record(options)
        async with self._lock:
            for record in list(self._stays.values()):
                if record.get("notified"):
                    continue
                end = dt_util.parse_datetime(str(record.get("end") or ""))
                if end is None or now < end + SUMMARY_WAIT:
                    continue
                await self._async_send_summary(record)

    async def _async_import_legacy(self) -> None:
        """The Local To-do "Home Issues" (built before 0.3.0): its items move here, and the Local To-do goes. Waits for it to load."""
        entry = issues_list_entry(self.hass)
        if entry is None:
            self.items.import_legacy([])
            return
        entity_id = issues_entity_id(self.hass)
        if entry.state is not ConfigEntryState.LOADED or entity_id is None or self.hass.states.get(entity_id) is None:
            return
        try:
            response = await self.hass.services.async_call(
                "todo", "get_items", {"status": ["needs_action", "completed"]}, target={"entity_id": entity_id},
                blocking=True, return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Couldn't read the old %s list to move it: %s", ISSUES_LIST[0], err)
            return
        count = self.items.import_legacy(_todo_items(response))
        await self.hass.config_entries.async_remove(entry.entry_id)
        _LOGGER.info("Moved %s item(s) from the old %s to-do list into Home issues, and removed the list", count, ISSUES_LIST[0])

    # ── telling the household ────────────────────────────────────────────────

    async def async_notify(self, *, title: str, message: str) -> bool:
        """Tell the household: in Home Assistant's notifications, and on their phones (the Home Assistant app),
        or through the host's notify.notify where no phone took it. Returns whether a phone or notify got it."""
        persistent_notification.async_create(
            self.hass, message, title=title, notification_id=f"{DOMAIN}_home_issues_{dt_util.utcnow().timestamp():.0f}"
        )
        sent = False
        for device_id in await self._async_household_phones():
            try:
                from homeassistant.components.mobile_app import device_action  # noqa: PLC0415

                await device_action.async_call_action_from_config(
                    self.hass, {CONF_DEVICE_ID: device_id, "title": title, "message": message}, {}, None
                )
                sent = True
            except (HomeAssistantError, ImportError) as err:
                _LOGGER.debug("Couldn't send the issue notification to a phone: %s", err)
        if not sent and self.hass.services.has_service("notify", "notify"):
            try:
                await self.hass.services.async_call("notify", "notify", {"title": title, "message": message}, blocking=True)
                sent = True
            except HomeAssistantError as err:
                _LOGGER.warning("Couldn't send the issue notification: %s", err)
        return sent

    async def _async_household_phones(self) -> list[str]:
        """Phones with the Home Assistant app, but Auri support's and those on a login marked Shared (a guest tablet)."""
        from .support import async_support_user  # noqa: PLC0415 (support imports the auth models)

        login_people = self.entry.options.get(CONF_MEMORY_LOGIN_PEOPLE) or {}
        support = await async_support_user(self.hass, dict(self.entry.options))
        staff = support.id if support is not None else None
        registry = dr.async_get(self.hass)
        phones: list[str] = []
        for entry in self.hass.config_entries.async_entries("mobile_app"):
            user_id = str(entry.data.get("user_id") or "")
            if (staff and user_id == staff) or login_people.get(user_id) == LOGIN_SHARED:
                continue
            phones.extend(device.id for device in dr.async_entries_for_config_entry(registry, entry.entry_id))
        return phones


__all__ = ["AuriIssues", "GUEST", "HOUSEHOLD", "get_issues", "issues_entity_id", "issues_list_entry", "words_key"]
