"""The home's two calendars, the household's Home Calendar and the guests' Guest Calendar, and the
guests' own shopping list.

Both are Home Assistant Local Calendars, which can add, change and remove events and keep repeating
ones (Local Calendar only for now; other calendars may come later). Hey Auri Client sets up whichever
it needs and is missing: the Home Calendar at once, the Guest Calendar once the home hosts guests (the
account is set to guest or Automatic, or a stay is set). Each is found by its Local Calendar entry, so
renaming its entity doesn't lose it.

The mode decides which calendar Auri and the dashboard use, by the backend's rule for the account's
setting: owner, the Home Calendar; guest, the Guest Calendar; Automatic, owner only when no stay is
under way and someone from the household is home (bookings/automatic_mode.py), guest otherwise. The
backend sends the account's setting with every answer (account_mode), and the hub asks for it every
5 minutes (a setting changed on hey-auri.com reaches no hub by itself); a turn uses the mode the backend
decided for it. The "Auri Mode" sensor shows the mode between turns, for the dashboard.

The Guest Calendar is emptied once per stay, so every guest starts with a clean calendar: when the
stay's guest memory is erased (an hour after check-out), or when a new stay takes over before that.
From then until the next stay's check-in day, whoever talks to Auri in guest mode isn't those guests
(a cleaner, the household while presence is wrong): what Auri adds to the guests' calendar or list
then is removed at their check-in. What the household adds in Home Assistant itself stays.

The shopping list follows the same rule. The household keeps Home Assistant's own Shopping list
(todo.shopping_list); the guests get a Local To-do, the Guest Shopping List, set up and emptied with
the Guest Calendar.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .bookings.automatic_mode import stay_context
from .bookings.presence_notice import update_presence_issue
from .bookings.schedule import stay_state
from .const import DOMAIN
from .memory.guest import before_check_in_day, check_in_words, stay_key, stay_not_started, stay_over
from .pictures import async_clear_guest_pictures

if TYPE_CHECKING:
    from .bookings.sync import BookingSync

_LOGGER = logging.getLogger(__name__)

HOME = "home"
GUEST = "guest"
# The household's list of problems with the home (issues.py): a list a turn may name, owner mode only.
ISSUES = "issues"
# Each calendar's name, and the Local Calendar storage key its name gives (Local Calendar's slugify).
CALENDARS = {HOME: ("Home Calendar", "home_calendar"), GUEST: ("Guest Calendar", "guest_calendar")}
LOCAL_CALENDAR = "local_calendar"
# The guests' shopping list: its name, and the Local To-do storage key its name gives (slugify).
GUEST_LIST = ("Guest Shopping List", "guest_shopping_list")
LOCAL_TODO = "local_todo"
# The household's list: Home Assistant's Shopping list integration (found by its platform).
HOME_LIST = "todo.shopping_list"
ACCOUNT_MODES = frozenset({"owner", "guest", "auto"})
STORAGE_VERSION = 1
# How often the stay, the time and the mode are looked at (presence changes are followed at once).
TICK = timedelta(minutes=1)
# How often the hub asks Hey Auri for the account's mode setting. Nothing tells the hub when it's
# changed on hey-auri.com, and only answers carry it, so without this a home set to Guest by hand kept
# showing the Home Calendar on its dashboard until someone spoke to Auri.
ACCOUNT_CHECK_INTERVAL = timedelta(minutes=5)
# Emptying the Guest Calendar: every event from this long ago to this far ahead.
_CLEAR_BACK = timedelta(days=5 * 365)
_CLEAR_AHEAD = timedelta(days=10 * 365)
# memory.guest.stay_key for a home with no stay set (no booking ID, no check-in).
NO_STAY = "check_in:"
# What Auri added between stays, by kind: to the guests' shopping list, or to their calendar.
LIST = "list"
CALENDAR = "calendar"


def calendar_entity(hass: HomeAssistant, entity_id: str | None) -> Any:
    """The calendar entity object (as Home Assistant's calendar websocket commands get it), or None."""
    if not entity_id:
        return None
    try:
        from homeassistant.components.calendar import DATA_COMPONENT  # noqa: PLC0415
    except ImportError:
        return None
    component = hass.data.get(DATA_COMPONENT)
    return component.get_entity(entity_id) if component is not None else None


def todo_entity(hass: HomeAssistant, entity_id: str | None) -> Any:
    """The to-do list entity object, or None."""
    if not entity_id:
        return None
    try:
        from homeassistant.components.todo import DATA_COMPONENT  # noqa: PLC0415
    except ImportError:
        return None
    component = hass.data.get(DATA_COMPONENT)
    return component.get_entity(entity_id) if component is not None else None


class AuriCalendars:
    """Finds and sets up the two calendars, follows the account's mode, and empties the Guest Calendar."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        bookings: BookingSync | None,
        check_account: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.bookings = bookings
        # Asks Hey Auri for the account's mode setting (SaaSClient.async_check_account), which then
        # comes back through note_account_mode: at start and every ACCOUNT_CHECK_INTERVAL.
        self._check_account = check_account
        self.account_mode: str | None = None  # the account's setting, as the backend last said
        self._marker: dict[str, Any] = {}  # {"stay": the stay the Guest Calendar is for, "cleared": bool}
        # What Auri added in guest mode before the next stay's check-in day: {"stay": that stay, LIST: [uid], CALENDAR: [uid]}.
        self._between: dict[str, Any] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_calendars_{entry.entry_id}")
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._locks = {HOME: asyncio.Lock(), GUEST: asyncio.Lock()}
        self._list_lock = asyncio.Lock()
        self._refreshing = asyncio.Lock()  # the minute's check and a change's never overlap
        self._shown_mode: str | None = None
        self._started = False

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def async_start(self) -> None:
        saved = await self._store.async_load() or {}
        mode = saved.get("account_mode")
        self.account_mode = mode if mode in ACCOUNT_MODES else None
        self._marker = saved.get("marker") if isinstance(saved.get("marker"), dict) else {}
        self._between = saved.get("between") if isinstance(saved.get("between"), dict) else {}
        self._started = True
        await self.async_ensure(HOME)
        if self._hosting():
            await self.async_ensure(GUEST)
        if self.bookings is not None:
            self._unsubs.append(self.bookings.async_add_listener(self._changed))
        self._unsubs.append(async_track_time_interval(self.hass, self._async_tick, TICK))
        if self._check_account is not None:
            self._unsubs.append(async_track_time_interval(self.hass, self._async_ask_account, ACCOUNT_CHECK_INTERVAL))
            self.entry.async_create_background_task(self.hass, self._check_account(), "hey_auri_client account mode")
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._presence_changed, event_filter=_is_person)
        )
        await self._async_check_stay()
        self._shown_mode = self.mode()
        self.update_presence_notice()
        self._notify()

    @callback
    def async_stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()
        self._started = False

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Called when the mode or a calendar changes (the Auri Mode sensor)."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    @callback
    def notify_changed(self) -> None:
        """Something the Auri Mode sensor shows changed outside the calendars."""
        self._notify()

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ── the account's mode ───────────────────────────────────────────────────

    @callback
    def note_account_mode(self, mode: Any) -> None:
        """The account's setting, from a backend answer (SaaSClient.on_account_mode)."""
        if mode not in ACCOUNT_MODES or mode == self.account_mode:
            return
        self.account_mode = mode
        self._save()
        if self._started and self._hosting():
            self.entry.async_create_background_task(self.hass, self.async_ensure(GUEST), "hey_auri_client guest calendar")
        if self._started:
            self.update_presence_notice()
        self._changed()

    def mode(self) -> str:
        """owner or guest now, by the backend's rule for the account's setting (owner until it's known)."""
        mode = self.account_mode or "owner"
        if mode == "auto":
            stay = stay_context(self.hass, self.entry.options)
            return "owner" if stay.get("active") is False and stay.get("household_home") is True else "guest"
        return mode

    def role_for_turn(self, turn_mode: str | None, requested: Any = None) -> str:
        """The calendar a turn uses: guests only theirs; the household its own, or the guests' when named."""
        mode = turn_mode if turn_mode in ("owner", "guest") else self.mode()
        if mode == "guest":
            return GUEST
        return GUEST if requested == GUEST else HOME

    def allowed_roles(self, turn_mode: str | None) -> set[str]:
        """The calendars a turn may change: a guest turn only the Guest Calendar."""
        mode = turn_mode if turn_mode in ("owner", "guest") else self.mode()
        return {GUEST} if mode == "guest" else {HOME, GUEST}

    def list_role_for_turn(self, turn_mode: str | None, requested: Any = None) -> str:
        """The shopping list a turn uses: the same rule as the calendars. The household may also name the Home
        Issues list (issues.py); a guest turn never reaches it."""
        mode = turn_mode if turn_mode in ("owner", "guest") else self.mode()
        if requested == ISSUES and mode != "guest":
            return ISSUES
        return self.role_for_turn(turn_mode, requested)

    def hosting(self) -> bool:
        """Whether the home hosts guests (the Guest Calendar and its list are set up then)."""
        return self._hosting()

    def _hosting(self) -> bool:
        """Whether the home hosts guests: the account is set to guest or Automatic, or a stay is set."""
        if self.account_mode in ("guest", "auto"):
            return True
        state, _ = stay_state(self.entry.options, dt_util.now(), dt_util.get_default_time_zone())
        return state != "none"

    # ── the two Local Calendars ──────────────────────────────────────────────

    def _local_entry(self, role: str) -> ConfigEntry | None:
        key = CALENDARS[role][1]
        return next(
            (entry for entry in self.hass.config_entries.async_entries(LOCAL_CALENDAR) if entry.data.get("storage_key") == key),
            None,
        )

    def entity_for(self, role: str) -> str | None:
        """The calendar's entity id, found by its Local Calendar entry (None when it isn't set up)."""
        entry = self._local_entry(role)
        if entry is None:
            return None
        registry = er.async_get(self.hass)
        return next(
            (item.entity_id for item in er.async_entries_for_config_entry(registry, entry.entry_id) if item.domain == "calendar"),
            None,
        )

    async def async_ensure(self, role: str) -> str | None:
        """The calendar's entity id, setting up its Local Calendar first when it's missing. Never raises."""
        async with self._locks[role]:
            if self._local_entry(role) is None:
                name = CALENDARS[role][0]
                try:
                    await self.hass.config_entries.flow.async_init(
                        LOCAL_CALENDAR, context={"source": SOURCE_USER}, data={"calendar_name": name}
                    )
                    _LOGGER.info("Set up the %s (Local Calendar)", name)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Couldn't set up the %s: %s", name, err)
                    return None
                self._notify()
        if role == GUEST:
            await self.async_ensure_list()
        return self.entity_for(role)

    # ── the guests' shopping list (Local To-do) ──────────────────────────────

    def _list_entry(self) -> ConfigEntry | None:
        return next(
            (
                entry
                for entry in self.hass.config_entries.async_entries(LOCAL_TODO)
                if entry.data.get("storage_key") == GUEST_LIST[1]
            ),
            None,
        )

    def list_for(self, role: str) -> str | None:
        """The shopping list's entity id: Home Assistant's Shopping list for the household, the Guest
        Shopping List for guests (None when it isn't set up)."""
        registry = er.async_get(self.hass)
        if role != GUEST:
            return next(
                (
                    item.entity_id
                    for item in registry.entities.values()
                    if item.platform == "shopping_list" and item.domain == "todo"
                ),
                HOME_LIST,
            )
        entry = self._list_entry()
        if entry is None:
            return None
        return next(
            (item.entity_id for item in er.async_entries_for_config_entry(registry, entry.entry_id) if item.domain == "todo"),
            None,
        )

    async def async_ensure_list(self) -> str | None:
        """The Guest Shopping List's entity id, setting it up first when it's missing. Never raises."""
        async with self._list_lock:
            if self._list_entry() is None:
                try:
                    await self.hass.config_entries.flow.async_init(
                        LOCAL_TODO, context={"source": SOURCE_USER}, data={"todo_list_name": GUEST_LIST[0]}
                    )
                    _LOGGER.info("Set up the %s (Local To-do)", GUEST_LIST[0])
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Couldn't set up the %s: %s", GUEST_LIST[0], err)
                    return None
                self._notify()
        return self.list_for(GUEST)

    # ── emptying the Guest Calendar, once per stay ───────────────────────────

    @callback
    def _changed(self) -> None:
        if self._started:
            self.entry.async_create_background_task(self.hass, self._async_refresh(), "hey_auri_client calendars")

    @callback
    def _presence_changed(self, _event: Event) -> None:
        self._show_mode_if_changed()
        self.update_presence_notice()  # a phone added to or taken off a person changes its attributes

    @callback
    def update_presence_notice(self) -> None:
        """The Repairs notice for a phone tracked on a person whose login is Not a person (Automatic only)."""
        update_presence_issue(self.hass, self.entry, self.account_mode)

    @callback
    def _show_mode_if_changed(self) -> None:
        mode = self.mode()
        if mode != self._shown_mode:
            self._shown_mode = mode
            self._notify()

    async def _async_ask_account(self, _now: Any) -> None:
        if self._check_account is not None:
            await self._check_account()

    async def _async_tick(self, _now: Any) -> None:
        await self._async_refresh()

    async def _async_refresh(self) -> None:
        async with self._refreshing:
            if self._hosting() and (self._local_entry(GUEST) is None or self._list_entry() is None):
                await self.async_ensure(GUEST)
            await self._async_check_stay()
        self._show_mode_if_changed()

    async def _async_check_stay(self) -> None:
        """Empty the Guest Calendar when its stay ends, or when a new stay takes over before that.

        A home with no stay yet has nobody's events to empty: what the household puts there before
        the first booking stays.
        """
        options = self.entry.options
        key = stay_key(options)
        previous = self._marker.get("stay")
        if previous != key:
            if previous and previous != NO_STAY and not self._marker.get("cleared"):
                await self._async_clear_guest("a new stay took over")
            self._marker = {"stay": key, "cleared": False}
            self._save()
        if not self._marker.get("cleared") and stay_over(options):
            await self._async_clear_guest("the stay ended")
            self._marker["cleared"] = True
            self._save()
        between = self._between
        if between and (between.get("stay") != key or not stay_not_started(options)):
            # At the check-in. (Another stay instead: the guests' calendar and list were emptied with that one.)
            if between.get("stay") == key:
                await self._async_remove_between(between)
            self._between = {}
            self._save()

    # ── what Auri adds between stays ──────────────────────────────────────────

    def between_stays_note(self, turn_mode: str | None) -> str | None:
        """For a guest turn before the next stay's check-in day: what to tell the person about what Auri adds for
        them to the guests' calendar or list (it goes at that check-in). None otherwise."""
        options = self.entry.options
        if turn_mode != "guest" or not before_check_in_day(options):
            return None
        return (
            f"No guests are staying now, so this is removed when the next guests' stay starts, at "
            f"{check_in_words(options)}. Say so."
        )

    async def async_add_between_stays(self, turn_mode: str | None, kind: str, add: Callable[[], Awaitable[Any]]) -> Any:
        """Run add (Auri adding to the guests' list or calendar). For a guest turn before the next stay's check-in
        day, remember what it added, to remove at that check-in."""
        if turn_mode != "guest" or not before_check_in_day(self.entry.options):
            return await add()
        before = await self._async_guest_uids(kind)
        result = await add()
        after = await self._async_guest_uids(kind) if before is not None else None
        added = [uid for uid in after or [] if uid not in before]
        if added:
            stay = stay_key(self.entry.options)
            if self._between.get("stay") != stay:
                self._between = {"stay": stay}
            self._between[kind] = list(dict.fromkeys([*self._between.get(kind, []), *added]))
            self._save()
        return result

    async def _async_guest_uids(self, kind: str) -> list[str] | None:
        """The ids of what's on the guests' list or calendar now; None when they can't be read."""
        try:
            if kind == LIST:
                entity = todo_entity(self.hass, self.list_for(GUEST))
                return None if entity is None else [item.uid for item in entity.todo_items or [] if item.uid]
            entity = calendar_entity(self.hass, self.entity_for(GUEST))
            if entity is None:
                return None
            now = dt_util.now()
            events = await entity.async_get_events(self.hass, now - _CLEAR_BACK, now + _CLEAR_AHEAD)
            return list(dict.fromkeys(event.uid for event in events if event.uid))
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Couldn't read the guests' %s: %s", kind, err)
            return None

    async def _async_remove_between(self, between: dict[str, Any]) -> None:
        """Remove, at the check-in, what Auri added to the guests' list and calendar before the check-in day."""
        removed = {LIST: 0, CALENDAR: 0}
        try:
            wanted = set(between.get(LIST) or [])
            entity = todo_entity(self.hass, self.list_for(GUEST))
            if wanted and entity is not None:
                uids = [item.uid for item in entity.todo_items or [] if item.uid in wanted]
                if uids:
                    await entity.async_delete_todo_items(uids)
                    removed[LIST] = len(uids)
            wanted = set(between.get(CALENDAR) or [])
            present = await self._async_guest_uids(CALENDAR) if wanted else None
            entity = calendar_entity(self.hass, self.entity_for(GUEST))
            for uid in [uid for uid in present or [] if uid in wanted]:
                await entity.async_delete_event(uid)  # a repeating event's whole series
                removed[CALENDAR] += 1
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Couldn't remove what was added between stays from the guests' list and calendar: %s", err)
            return
        _LOGGER.info(
            "At check-in, removed what Auri added between stays: %s item(s) from the %s, %s event(s) from the Guest Calendar",
            removed[LIST], GUEST_LIST[0], removed[CALENDAR],
        )

    async def _async_clear_guest(self, why: str) -> None:
        # The guests' pictures, and the notes that show them, go with their calendar and list.
        await async_clear_guest_pictures(self.hass, why)
        await self._async_clear_guest_list(why)
        entity = calendar_entity(self.hass, self.entity_for(GUEST))
        if entity is None:
            return
        now = dt_util.now()
        try:
            events = await entity.async_get_events(self.hass, now - _CLEAR_BACK, now + _CLEAR_AHEAD)
            uids = list(dict.fromkeys(event.uid for event in events if event.uid))
            for uid in uids:  # each repeating series once: no occurrence given removes all of it
                await entity.async_delete_event(uid)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Couldn't empty the Guest Calendar (%s): %s", why, err)
            return
        _LOGGER.info("Emptied the Guest Calendar (%s): %s event(s)", why, len(uids))

    async def _async_clear_guest_list(self, why: str) -> None:
        entity = todo_entity(self.hass, self.list_for(GUEST))
        if entity is None:
            return
        try:
            uids = [item.uid for item in entity.todo_items or [] if item.uid]
            if uids:
                await entity.async_delete_todo_items(uids)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Couldn't empty the %s (%s): %s", GUEST_LIST[0], why, err)
            return
        _LOGGER.info("Emptied the %s (%s): %s item(s)", GUEST_LIST[0], why, len(uids))

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"account_mode": self.account_mode, "marker": self._marker, "between": self._between}, 1
        )


@callback
def _is_person(event_data: Any) -> bool:
    return str(event_data.get("entity_id") or "").startswith("person.")
