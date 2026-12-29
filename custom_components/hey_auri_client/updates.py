"""Hey Auri Client updates itself on hubs Auri set up: to the version a manager approved, at night.

Once a night, at a random minute in the first half of the hour before memory's night job (03:00
to 03:30 with the default day boundary of 04:00; a new minute each night), the client asks Hey Auri which version it
should run (POST /hub/update). The answer depends on the account: hubs Auri set up are in the
"try first" or "everyone" group, and every other account (a DIY customer, a test hub whose code is
copied by hand) gets no version, so nothing happens there.

With a version to run that isn't installed, it first backs Home Assistant up with the hub's automatic
backup settings (backup.create_automatic, waiting until it's done): an update can change data an older
version can't read (0.2.15 moved the memory database to schema 2), so a restore point right before it
is the only way back. Without a finished backup, nothing is installed that night; a backup still running
after 45 minutes (a big one uploading off-site) is left to finish, never cancelled. Then it installs that
version through Home Assistant's Marketplace (its update entity, update.install with the version: a
release tag such as v0.2.7) and restarts Home Assistant, which the new code needs. Nothing restarts when nothing was
installed. While a voice satellite is in a conversation or an alarm rings within 15 minutes, it
tries again every 10 minutes that night (only what was busy: the client, or those satellites) until
10 minutes before memory's night job, then waits for the next night; busy never counts as failed. It
gives up
on a version after 3 failed nights; Auri staff see that on their Hubs to check list (the security
summary's update_status).

The same answer carries the satellites' approved firmware (satellite_firmware.py), put on each satellite
first, one at a time: a client update's backup and restart then don't hold the satellites up.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import random
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.event import async_call_later, async_track_point_in_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DATA_ALARMS, DOMAIN
from .memory.config import CONF_MEMORY_DAY_BOUNDARY_HOUR, DEFAULT_MEMORY_DAY_BOUNDARY_HOUR
from .satellite_firmware import SatelliteFirmware

if TYPE_CHECKING:
    from .saas_client import SaaSClient

_LOGGER = logging.getLogger(__name__)

UPDATE_PATH = "/hub/update"
SATELLITE_SETUP_PATH = "/hub/satellite-setup"
REPOSITORY = "williamshen26/AuriClient"
ENTITY_ID = "update.hey_auri_client"
FAILED_NIGHTS_BEFORE_GIVING_UP = 3
INSTALL_TIMEOUT = timedelta(minutes=15)
# Longer than this, and the night is left for memory's night job (an hour after the update starts).
BACKUP_TIMEOUT = timedelta(minutes=45)
# A satellite in these states is in a conversation: a restart now would cut it off.
BUSY_SATELLITE_STATES = frozenset({"listening", "processing", "responding"})
# No restart this long before an alarm: Home Assistant and the satellites might not be back in time.
ALARM_QUIET_BEFORE = timedelta(minutes=15)
# A busy night is tried again this often, until this long before memory's night job.
RETRY_EVERY = timedelta(minutes=10)
RETRY_UNTIL_BEFORE_NIGHT_JOB = timedelta(minutes=10)
_ASK_TIMEOUT_SECONDS = 20
_STORAGE_VERSION = 1
_STORAGE_KEY = f"{DOMAIN}_updates"


def _log_late_backup_failure(task: asyncio.Task) -> None:
    """A backup the updater stopped waiting for still reports how it ended (and its error is read)."""
    if task.cancelled():
        return
    if (err := task.exception()) is not None:
        _LOGGER.warning("The backup before updating Hey Auri Client failed: %s: %s", type(err).__name__, err)


def version_key(version: str | None) -> tuple[int, ...]:
    """v0.2.7 → (0, 2, 7): tags have the v, manifest.json doesn't."""
    return tuple(int(part) for part in str(version or "").lstrip("v").split(".") if part.isdigit())


def same_version(first: str | None, second: str | None) -> bool:
    return bool(first) and bool(second) and version_key(first) == version_key(second)


def update_hour(options: dict[str, Any]) -> int:
    """The hour before memory's night job (its day boundary, 4 by default)."""
    try:
        boundary = int(options.get(CONF_MEMORY_DAY_BOUNDARY_HOUR, DEFAULT_MEMORY_DAY_BOUNDARY_HOUR))
    except (TypeError, ValueError):
        boundary = DEFAULT_MEMORY_DAY_BOUNDARY_HOUR
    return (boundary - 1) % 24


def find_update_entity(hass: HomeAssistant) -> State | None:
    """The Marketplace's update entity for Hey Auri Client, if it was installed from there."""
    for state in hass.states.async_all("update"):
        if f"github.com/{REPOSITORY}" in str(state.attributes.get("release_url") or ""):
            return state
    return hass.states.get(ENTITY_ID)


class AutoUpdater:
    """Asks for the approved version once a night, installs it, and restarts Home Assistant."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SaaSClient) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self._store: Store[dict[str, Any]] = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        # What Hey Auri said last ("" until it was asked), and the failed nights for that version.
        self._asked = False
        self._target: str | None = None
        self._failures = 0
        self._unsub: Callable[[], None] | None = None
        self._retry_unsub: Callable[[], None] | None = None
        # The night's answer from Hey Auri, for its later tries.
        self._answer: dict[str, Any] | None = None
        self._running = asyncio.Lock()
        self.firmware = SatelliteFirmware(hass)

    async def async_start(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._asked = bool(stored.get("asked"))
            self._target = str(stored.get("target") or "") or None
            self._failures = int(stored.get("failures") or 0)
        await self.firmware.async_start()
        self.firmware.async_start_key_check()
        self.async_schedule()

    @callback
    def async_schedule(self) -> None:
        """Every night at a random minute of the first half of the hour before memory's night job."""
        self._stop_nightly()
        self._schedule_after(dt_util.now())

    @callback
    def _schedule_after(self, after: datetime) -> None:
        """The next night's run after `after`, at a new random minute (so one alarm can't block every night)."""
        at = after.replace(hour=update_hour(dict(self.entry.options)), minute=random.randint(0, 29),
                           second=random.randint(0, 59), microsecond=0)
        if at <= after:
            at += timedelta(days=1)
        self._unsub = async_track_point_in_time(self.hass, self._async_nightly, at)

    @callback
    def async_stop(self) -> None:
        self._stop_nightly()
        self.firmware.async_stop()

    @callback
    def _stop_nightly(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        self._stop_retry()

    @callback
    def _stop_retry(self) -> None:
        if self._retry_unsub is not None:
            self._retry_unsub()
            self._retry_unsub = None

    async def _async_nightly(self, now: datetime) -> None:
        self._stop_nightly()
        self._schedule_after(now.replace(minute=59, second=59))  # tomorrow
        self._plan_retry(await self.async_check())

    def _night_job_starts(self, now: datetime) -> datetime:
        """The start of memory's night job after `now`: the hour after the update's."""
        at = now.replace(hour=update_hour(dict(self.entry.options)), minute=0, second=0, microsecond=0) + timedelta(hours=1)
        return at if at > now else at + timedelta(days=1)

    @callback
    def _plan_retry(self, result: dict[str, Any]) -> None:
        """What was busy (the client's update, satellites) is tried again in 10 minutes, if the night has room."""
        client = result.get("result") == "busy"
        firmware = result.get("firmware") or {}
        satellites = [entity_id for entity_id, outcome in (firmware.get("satellites") or {}).items() if outcome == "busy"]
        if not client and not satellites:
            return
        now = dt_util.now()
        if now + RETRY_EVERY > self._night_job_starts(now) - RETRY_UNTIL_BEFORE_NIGHT_JOB:
            _LOGGER.info("Still busy at the end of the night: the update waits for the next night")
            return
        _LOGGER.info("Busy now: the update is tried again in %s minutes", int(RETRY_EVERY.total_seconds() // 60))

        async def _retry(_now: datetime) -> None:
            self._retry_unsub = None
            self._plan_retry(await self._async_retry(client, satellites))

        self._retry_unsub = async_call_later(self.hass, RETRY_EVERY, _retry)

    async def _async_retry(self, client: bool, satellites: list[str]) -> dict[str, Any]:
        """A later try the same night: only what was busy, with the night's answer (Hey Auri isn't asked again)."""
        async with self._running:
            if self._answer is None:
                return {}
            try:
                return await self._async_apply(self._answer, client=client, satellites=satellites)
            except Exception:  # noqa: BLE001 (an update must never break the integration)
                _LOGGER.exception("Couldn't try the Hey Auri Client update again")
                return {}

    def summary(self) -> dict[str, Any]:
        """For the hub's security summary: update_status and update_target, and the satellites' firmware."""
        return {**self._client_summary(), **self.firmware.summary()}

    def _client_summary(self) -> dict[str, Any]:
        if not self._asked:
            return {"update_status": None, "update_target": None}
        if self._target is None:
            return {"update_status": "off", "update_target": None}
        state = find_update_entity(self.hass)
        if state is None:
            status = "no_entity"
        elif same_version(state.attributes.get("installed_version"), self._target):
            status = "current"
        elif self._failures >= FAILED_NIGHTS_BEFORE_GIVING_UP:
            status = "failed"
        else:
            status = "pending"
        return {"update_status": status, "update_target": self._target}

    async def async_check(self) -> dict[str, Any]:
        """The nightly check, also run by the check_for_update action. Never raises; returns what happened."""
        async with self._running:
            try:
                return await self._async_check()
            except Exception:  # noqa: BLE001 (an update must never break the integration)
                _LOGGER.exception("Couldn't check for a Hey Auri Client update")
                return {"result": "error"}

    async def _async_check(self) -> dict[str, Any]:
        try:
            answer = await self.client.post_json(UPDATE_PATH, {}, timeout_seconds=_ASK_TIMEOUT_SECONDS, measurement_key="update")
        except Exception as err:  # noqa: BLE001 (asked again the next night)
            _LOGGER.debug("Couldn't ask Hey Auri which version to run: %s", err)
            return {"result": "unreachable"}
        target = str(answer.get("version") or "") or None
        if target != self._target:
            self._failures = 0  # a new version gets its own tries
        self._asked, self._target = True, target
        await self._async_save()
        self._answer = answer
        return await self._async_apply(answer)

    async def _async_apply(
        self, answer: dict[str, Any], *, client: bool = True, satellites: list[str] | None = None
    ) -> dict[str, Any]:
        """The satellites' firmware, then the client's own update. `client` False and `satellites` (entity IDs)
        are a later try the same night: only those parts, and the satellites' passwords aren't asked again."""
        result: dict[str, Any] = {}
        if satellites is None or satellites:
            satellite_firmware = answer.get("satellite_firmware") or {}
            firmware_target = str(satellite_firmware.get("version") or "") or None
            try:
                firmware = await self.firmware.async_run(
                    firmware_target, self._busy, fleet=satellite_firmware,
                    passwords=self._async_satellite_passwords if satellites is None else None, only=satellites,
                )
            except Exception:  # noqa: BLE001 (the satellites never stop the client's own update)
                _LOGGER.exception("Couldn't update the satellites' firmware")
                firmware = {"result": "error"}
            result["firmware"] = firmware
        if client:
            result = {**await self._async_client_update(self._target), **result}
        return result

    async def _async_satellite_passwords(self) -> dict[str, str]:
        """The hub's satellites' own setup passwords (fleet firmware), by satellite ID. Never logged."""
        answer = await self.client.post_json(SATELLITE_SETUP_PATH, {}, timeout_seconds=_ASK_TIMEOUT_SECONDS,
                                             measurement_key="satellite_setup")
        satellites = answer.get("satellites") or {}
        return {str(key): str(value) for key, value in satellites.items()} if isinstance(satellites, dict) else {}

    async def _async_client_update(self, target: str | None) -> dict[str, Any]:
        if target is None:
            return {"result": "off"}

        state = find_update_entity(self.hass)
        if state is None:
            _LOGGER.warning(
                "Hey Auri Client should run %s, but it wasn't installed from the Marketplace, so it can't update itself",
                target,
            )
            return {"result": "no_entity", "version": target}
        if same_version(state.attributes.get("installed_version"), target):
            return {"result": "current", "version": target}
        if self._failures >= FAILED_NIGHTS_BEFORE_GIVING_UP:
            return {"result": "failed", "version": target}
        if self._busy():
            return {"result": "busy", "version": target}

        # A restore point right before anything changes. Then the household again: the backup took a while.
        if (why := await self._async_backup()) is not None:
            return await self._async_failed(target, why, result="backup_failed")
        if self._busy():
            return {"result": "busy", "version": target}

        _LOGGER.info("Updating Hey Auri Client from %s to %s", state.attributes.get("installed_version"), target)
        try:
            async with asyncio.timeout(INSTALL_TIMEOUT.total_seconds()):
                await self.hass.services.async_call(
                    "update", "install", {"entity_id": state.entity_id, "version": target}, blocking=True
                )
        except Exception as err:  # noqa: BLE001 (counted; tried again the next night)
            return await self._async_failed(target, f"{type(err).__name__}: {err}")

        installed = find_update_entity(self.hass)
        if installed is None or not same_version(installed.attributes.get("installed_version"), target):
            return await self._async_failed(target, "the Marketplace didn't report the new version as installed")

        self._failures = 0
        await self._async_save()
        _LOGGER.info("Hey Auri Client %s is installed: restarting Home Assistant", target)
        await self.hass.services.async_call("homeassistant", "restart", {}, blocking=False)
        return {"result": "installed", "version": target}

    def _busy(self) -> bool:
        """A satellite in a conversation, or an alarm about to ring: no restart now."""
        if busy := [s.entity_id for s in self.hass.states.async_all("assist_satellite") if s.state in BUSY_SATELLITE_STATES]:
            _LOGGER.info("Not updating Hey Auri Client now: %s is in a conversation", ", ".join(busy))
            return True
        alarms = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id, {}).get(DATA_ALARMS)
        if alarms is not None and (soon := alarms.ringing_soon(ALARM_QUIET_BEFORE)) is not None:
            _LOGGER.info("Not updating Hey Auri Client now: an alarm rings at %s", dt_util.as_local(soon).strftime("%H:%M"))
            return True
        return False

    async def _async_backup(self) -> str | None:
        """Back Home Assistant up with its automatic backup settings and wait; why it couldn't, or None."""
        if not self.hass.services.has_service("backup", "create_automatic"):
            return "Home Assistant's backup action isn't available"
        _LOGGER.info("Backing up Home Assistant before updating Hey Auri Client")
        # Its own task, waited on through a shield: running out of time stops the waiting, never the
        # backup, which may be uploading to an off-site location (Hey Auri's) and finishes on its own.
        backup = self.hass.async_create_background_task(
            self.hass.services.async_call("backup", "create_automatic", {}, blocking=True),
            "hey_auri_client backup before update",
        )
        backup.add_done_callback(_log_late_backup_failure)
        try:
            async with asyncio.timeout(BACKUP_TIMEOUT.total_seconds()):
                await asyncio.shield(backup)
        except TimeoutError:
            return f"the backup took over {int(BACKUP_TIMEOUT.total_seconds() // 60)} minutes (it carries on)"
        except Exception as err:  # noqa: BLE001 (counted; tried again the next night)
            return f"the backup failed: {type(err).__name__}: {err}"
        return None

    async def _async_failed(self, target: str, why: str, *, result: str = "install_failed") -> dict[str, Any]:
        self._failures += 1
        await self._async_save()
        _LOGGER.warning(
            "Couldn't install Hey Auri Client %s (night %s of %s): %s",
            target, self._failures, FAILED_NIGHTS_BEFORE_GIVING_UP, why,
        )
        return {"result": result, "version": target}

    async def _async_save(self) -> None:
        await self._store.async_save({"asked": self._asked, "target": self._target, "failures": self._failures})
