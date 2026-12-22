"""Config flow for the thin frontend integration prototype."""
from __future__ import annotations

from datetime import datetime
from functools import partial
import logging
import re
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.hassio import is_hassio
from homeassistant.util import dt as dt_util

from .bookings.calendar import CalendarError, bookings_only_feed, fetch_calendar, parse_bookings, valid_calendar_url
from .bookings.guest_name import host_guest_name, stated_guest_name
from .bookings.schedule import current_stay
from .const import (
    CONF_SUPPORT_USER,
    API_ENDPOINT,
    CONF_BOOKING_CALENDAR_SOURCE,
    CONF_BOOKING_CALENDAR_URL,
    CONF_BOOKING_ID,
    CONF_CHECK_IN,
    CONF_CHECK_IN_INSTRUCTION,
    CONF_CHECK_OUT,
    CONF_CHECK_OUT_INSTRUCTION,
    CONF_CLIENT_ID,
    CONF_GUEST_COUNT,
    CONF_GUEST_MEMORY_ENABLED,
    CONF_GUEST_MEMORY_RESET_AT,
    CONF_GUEST_NAME,
    CONF_GUEST_PHONE_NUMBER,
    CONF_HOST_CONTACT_INSTRUCTION,
    CONF_HOUSE_RULES,
    CONF_LOCAL_RECOMMENDATIONS,
    CONF_MEMORY_ARCHIVE_RETENTION_DAYS,
    CONF_MEMORY_DAY_BOUNDARY_HOUR,
    CONF_MEMORY_DB_HOST,
    CONF_MEMORY_DB_NAME,
    CONF_MEMORY_DB_PASSWORD,
    CONF_MEMORY_DB_PORT,
    CONF_MEMORY_DB_SSLMODE,
    CONF_MEMORY_DB_USER,
    CONF_MEMORY_ENABLED,
    CONF_MEMORY_SHARE_HOUSEHOLD,
    CONF_MEMORY_VAULT_INCLUDE_PRIVATE,
    CONF_MEMORY_VAULT_PATH,
    CONF_METRICS_DATABASE,
    CONF_METRICS_ENABLED,
    CONF_METRICS_HOST,
    CONF_METRICS_MEASUREMENT,
    CONF_METRICS_PASSWORD,
    CONF_METRICS_PORT,
    CONF_METRICS_SSL,
    CONF_METRICS_USERNAME,
    CONF_NOTES,
    CONF_PARKING_INSTRUCTION,
    CONF_PROPERTY_KNOWLEDGE,
    CONF_REQUEST_TIMEOUT,
    CONF_STT_LANGUAGE,
    CONF_SHARED_SECRET,
    SUPPORTED_LANGUAGES,
    CONF_TRASH_DISPOSAL_INSTRUCTION,
    CONF_USUAL_CHECK_IN_TIME,
    CONF_USUAL_CHECK_OUT_TIME,
    CONF_WIFI_INSTRUCTION,
    DEFAULT_USUAL_CHECK_IN_TIME,
    DEFAULT_USUAL_CHECK_OUT_TIME,
    DEFAULT_MEMORY_ARCHIVE_RETENTION_DAYS,
    DEFAULT_MEMORY_DAY_BOUNDARY_HOUR,
    DEFAULT_MEMORY_DB_PORT,
    DEFAULT_MEMORY_DB_SSLMODE,
    DEFAULT_METRICS_MEASUREMENT,
    DEFAULT_METRICS_PORT,
    DEFAULT_NAME,
    DEFAULT_REQUEST_TIMEOUT,
    DEFAULT_STT_LANGUAGE,
    DEFAULT_TTS_STREAM_ENDPOINT,
    DOMAIN,
    CONF_TTS_STREAM_ENDPOINT,
    SSL_MODES,
    SUGGESTED_MEMORY_DB_HOST,
    SUGGESTED_MEMORY_DB_NAME,
    SUGGESTED_MEMORY_DB_USER,
    SUGGESTED_MEMORY_VAULT_PATH,
)
from .exceptions import SaaSRequestError
from .memory.config import MemoryConfig
from .memory.db import MemoryDbError, test_connection
from .saas_client import SaaSClient
from .memory.logins import answers, async_logins, logins_form, names_text, unanswered
from .memory.obsidian import validate_vault
from .support import NO_SUPPORT_USER, async_default_support_user, async_people_logins, support_user_id, username_of

_LOGGER = logging.getLogger(__name__)
# Memory text fields an empty input clears (rather than keeping the old value).
_MEMORY_TEXT_FIELDS = (CONF_MEMORY_DB_HOST, CONF_MEMORY_DB_NAME, CONF_MEMORY_DB_USER, CONF_MEMORY_VAULT_PATH)
# Guest Settings checkbox: erase guest memory and start it again from the guest details.
_RESET_GUEST_MEMORY = "reset_guest_memory"
_PHONE_NANP_10_PATTERN = re.compile(r"[2-9]\d{9}")


def _optional_with_value(key: str, value: Any) -> vol.Optional:
    """An optional field pre-filled with its value, or left out when empty.

    Date-and-time fields reject an empty default, so a form without a booking
    yet (a booking calendar link entered first) couldn't be saved.
    """
    text = str(value or "").strip()
    return vol.Optional(key, default=text) if text else vol.Optional(key)


def _preselected_text(labels: list[str]) -> str:
    """For Who uses each login's description: the logins it starts as Not a person, if any."""
    if not labels:
        return ""
    return (
        f"\n\n**Set to Not a person, because the name looks like a service's or a device's:** {names_text(labels)}."
        " If one is someone's own login, choose their person instead."
    )

# Display names for the STT language dropdown only — SUPPORTED_LANGUAGES
# itself stays plain ISO 639-1 codes for everything else (Cartesia's API,
# OpenAI's transcription language param). Scoped to this file rather than
# const.py since nothing else needs it.
_LANGUAGE_DISPLAY_NAMES: dict[str, str] = {
    "en": "English",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "pt": "Portuguese",
    "zh": "Chinese",
    "ja": "Japanese",
    "hi": "Hindi",
    "it": "Italian",
    "ko": "Korean",
    "nl": "Dutch",
    "pl": "Polish",
    "ru": "Russian",
    "sv": "Swedish",
    "tr": "Turkish",
    "tl": "Tagalog",
    "bg": "Bulgarian",
    "ro": "Romanian",
    "ar": "Arabic",
    "cs": "Czech",
    "el": "Greek",
    "fi": "Finnish",
    "hr": "Croatian",
    "ms": "Malay",
    "sk": "Slovak",
    "da": "Danish",
    "ta": "Tamil",
    "uk": "Ukrainian",
    "hu": "Hungarian",
    "no": "Norwegian",
    "vi": "Vietnamese",
    "bn": "Bengali",
    "th": "Thai",
    "he": "Hebrew",
    "ka": "Georgian",
    "id": "Indonesian",
    "te": "Telugu",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "mr": "Marathi",
    "pa": "Punjabi",
}


def _stt_language_options() -> list[selector.SelectOptionDict]:
    """STT language dropdown options, sorted alphabetically by display name."""
    options = [
        selector.SelectOptionDict(
            value=code,
            label=_LANGUAGE_DISPLAY_NAMES.get(code, code),
        )
        for code in SUPPORTED_LANGUAGES
    ]
    options.sort(key=lambda option: option["label"])
    return options

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
        vol.Required(CONF_CLIENT_ID): str,
        vol.Required(CONF_SHARED_SECRET): str,
    }
)


class InvalidAuth(Exception):
    """The backend didn't accept the client ID and secret, or the account isn't active."""


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Validate that the backend is reachable and accepts the credentials.

    The check is a signed request for the account's session page, so a new account also gets
    its first session here, and the QR code works without pressing Refresh Session.
    """
    client_id = str(data[CONF_CLIENT_ID]).strip()
    shared_secret = str(data[CONF_SHARED_SECRET]).strip()

    if not client_id:
        raise ValueError("Client ID is required")
    if not shared_secret:
        raise ValueError("Shared secret is required")

    client = SaaSClient(
        hass, endpoint=API_ENDPOINT, timeout=10, client_id=client_id, shared_secret=str(data[CONF_SHARED_SECRET])
    )
    try:
        await client.request_session_url(if_missing=True)
    except SaaSRequestError as err:
        if err.status_code in (401, 403):
            raise InvalidAuth from err
        raise ConnectionError(str(err)) from err
    except (aiohttp.ClientError, TimeoutError) as err:
        raise ConnectionError(str(err)) from err


def _normalize_guest_phone_number(phone_number: Any) -> str | None:
    """Normalize guest phone number to +1 E.164 for reliable SMS routing.

    Returns an empty string when no phone number is provided, so this field can stay optional.
    Returns None when the phone number format is invalid.
    """
    raw = str(phone_number or "").strip()
    if not raw:
        return ""

    if raw.startswith("+"):
        digits = re.sub(r"\D", "", raw[1:])
        if len(digits) == 11 and digits.startswith("1") and _PHONE_NANP_10_PATTERN.fullmatch(digits[1:]):
            normalized = f"+{digits}"
        else:
            return None
    elif raw.startswith("00"):
        digits = re.sub(r"\D", "", raw[2:])
        if len(digits) == 11 and digits.startswith("1") and _PHONE_NANP_10_PATTERN.fullmatch(digits[1:]):
            normalized = f"+{digits}"
        else:
            return None
    else:
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 10 and _PHONE_NANP_10_PATTERN.fullmatch(digits):
            normalized = f"+1{digits}"
        elif len(digits) == 11 and digits.startswith("1") and _PHONE_NANP_10_PATTERN.fullmatch(digits[1:]):
            normalized = f"+{digits}"
        else:
            return None

    return normalized


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for the thin frontend integration."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow for this handler."""
        return OptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial setup step."""
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=STEP_USER_DATA_SCHEMA)

        errors: dict[str, str] = {}

        try:
            await validate_input(self.hass, user_input)
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except ConnectionError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected exception during thin integration setup")
            errors["base"] = "unknown"
        else:
            return self.async_create_entry(
                title=user_input.get(CONF_NAME, DEFAULT_NAME),
                data={
                    CONF_CLIENT_ID: user_input[CONF_CLIENT_ID],
                    CONF_SHARED_SECRET: user_input[CONF_SHARED_SECRET],
                },
            )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )


DASHBOARD_URL = "https://hey-auri.com/dashboard"


def _cloud_copy_text(hass: HomeAssistant) -> str:
    """The owner's cloud copy switch as the hub last heard it (backup.cloud_copy). Shown, not changed, here: it's
    the account owner's choice, kept on the account (the cloud refuses uploads when it's off), so it changes only
    on the Hey Auri dashboard."""
    from .backup import NOT_OFFERED_COUNTRIES, cloud_copy  # backup imports HA's backup component

    if str(hass.config.country or "").upper() in NOT_OFFERED_COUNTRIES:
        return "\n\n**Cloud copy:** not offered where Home Assistant's country is mainland China."
    state = cloud_copy(hass)
    if state is None:
        status = "not known yet (your hub hears it the next time it talks to Hey Auri)"
    elif state:
        status = "on: nightly backups also go to Hey Auri's storage in Canada"
    else:
        status = "off: backups stay on this hub"
    return f"\n\n**Cloud copy:** {status}. The account owner changes it on the [Hey Auri dashboard]({DASHBOARD_URL}) under Hub security."


class OptionsFlow(config_entries.OptionsFlow):
    """Handle options for the thin frontend integration."""

    # Memory settings waiting for the Who uses each login answers (async_step_memory).
    _options: dict[str, Any] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show options group menu, with the account's cloud copy switch (read-only here)."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["general", "guest", "booking_calendar", "memory", "logins", "support", "metrics"],
            description_placeholders={"cloud_copy": _cloud_copy_text(self.hass)},
        )

    async def async_step_general(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage general options."""
        if user_input is not None:
            data = dict(self.config_entry.options)
            data.update(user_input)
            return self.async_create_entry(title="", data=data)

        options = self.config_entry.options

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_REQUEST_TIMEOUT,
                    default=int(options.get(CONF_REQUEST_TIMEOUT, DEFAULT_REQUEST_TIMEOUT)),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=300)),
                vol.Optional(
                    CONF_STT_LANGUAGE,
                    default=str(options.get(CONF_STT_LANGUAGE, DEFAULT_STT_LANGUAGE)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=_stt_language_options(),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_TTS_STREAM_ENDPOINT,
                    default=str(options.get(CONF_TTS_STREAM_ENDPOINT, DEFAULT_TTS_STREAM_ENDPOINT)),
                ): str,
            }
        )

        return self.async_show_form(step_id="general", data_schema=schema)

    async def async_step_guest(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage guest options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = dict(user_input)
            normalized_phone_number = _normalize_guest_phone_number(
                user_input.get(CONF_GUEST_PHONE_NUMBER, "")
            )
            if normalized_phone_number is None:
                errors[CONF_GUEST_PHONE_NUMBER] = "invalid_guest_phone_number"
            else:
                user_input[CONF_GUEST_PHONE_NUMBER] = normalized_phone_number

            if user_input.get(CONF_GUEST_MEMORY_ENABLED) and not MemoryConfig.from_options(self.config_entry.options).configured:
                errors[CONF_GUEST_MEMORY_ENABLED] = "guest_memory_needs_memory"

            if not errors:
                data = dict(self.config_entry.options)
                reset = bool(user_input.pop(_RESET_GUEST_MEMORY, False))
                data.update(user_input)
                if reset:
                    data[CONF_GUEST_MEMORY_RESET_AT] = dt_util.utcnow().isoformat()
                return self.async_create_entry(title="", data=data)

        options = user_input or self.config_entry.options
        calendar_link = str(self.config_entry.options.get(CONF_BOOKING_CALENDAR_URL) or "").strip()
        # With a booking calendar link (its own options page), the calendar owns the booking ID,
        # check-in and check-out: they're shown in the description instead of as fields.
        booking_fields = (
            {}
            if calendar_link
            else {
                vol.Optional(CONF_BOOKING_ID, default=str(options.get(CONF_BOOKING_ID, ""))): str,
                _optional_with_value(CONF_CHECK_IN, options.get(CONF_CHECK_IN)): selector.DateTimeSelector(),
                _optional_with_value(CONF_CHECK_OUT, options.get(CONF_CHECK_OUT)): selector.DateTimeSelector(),
            }
        )

        schema = vol.Schema(
            {
                **booking_fields,
                vol.Optional(
                    CONF_GUEST_NAME,
                    default=str(options.get(CONF_GUEST_NAME, "")),
                ): str,
                vol.Optional(
                    CONF_GUEST_PHONE_NUMBER,
                    default=str(options.get(CONF_GUEST_PHONE_NUMBER, "")),
                ): str,
                vol.Optional(
                    CONF_GUEST_COUNT,
                    default=int(options.get(CONF_GUEST_COUNT, 4)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=1,
                        max=20,
                        step=1,
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional(
                    CONF_NOTES,
                    default=str(options.get(CONF_NOTES, "")),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_CHECK_IN_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_CHECK_IN_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_CHECK_OUT_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_CHECK_OUT_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_WIFI_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_WIFI_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_PARKING_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_PARKING_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_HOUSE_RULES,
                    default=str(
                        options.get(
                            CONF_HOUSE_RULES,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_TRASH_DISPOSAL_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_TRASH_DISPOSAL_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_HOST_CONTACT_INSTRUCTION,
                    default=str(
                        options.get(
                            CONF_HOST_CONTACT_INSTRUCTION,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_PROPERTY_KNOWLEDGE,
                    default=str(
                        options.get(
                            CONF_PROPERTY_KNOWLEDGE,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_LOCAL_RECOMMENDATIONS,
                    default=str(
                        options.get(
                            CONF_LOCAL_RECOMMENDATIONS,
                            "",
                        )
                    ),
                ): selector.TemplateSelector(),
                vol.Optional(
                    CONF_GUEST_MEMORY_ENABLED,
                    default=bool(options.get(CONF_GUEST_MEMORY_ENABLED, False)),
                ): bool,
                # Not stored: saving with it ticked records when the host asked.
                vol.Optional(_RESET_GUEST_MEMORY, default=False): bool,
            }
        )

        return self.async_show_form(
            step_id="guest",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "calendar_booking": self._calendar_booking_text(
                    calendar_link,
                    without_link="\n\nTo fill in bookings by themselves, add your calendar's link under **Booking calendar**.",
                ),
                "stated_name": self._stated_name_text(),
            },
        )

    def _stated_name_text(self) -> str:
        """The name this stay's guests gave Auri, for the Guest form's description (while the host's is empty)."""
        options = self.config_entry.options
        stated = stated_guest_name(options)
        if not stated or host_guest_name(options):
            return ""
        return f"\n\n**The guests told Auri their name:** {stated}. To use another, type it in Guest name."

    async def async_step_booking_calendar(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """The host's booking calendar: with its link, Auri fills in each booking by itself."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = dict(user_input)
            # An emptied link field isn't sent at all: that clears the link.
            calendar_url = str(user_input.get(CONF_BOOKING_CALENDAR_URL) or "").strip()
            user_input[CONF_BOOKING_CALENDAR_URL] = calendar_url
            if calendar_url and calendar_url != str(self.config_entry.options.get(CONF_BOOKING_CALENDAR_URL) or "").strip():
                calendar_error = await self._async_validate_calendar(calendar_url)
                if calendar_error:
                    errors[CONF_BOOKING_CALENDAR_URL] = calendar_error

            if not errors:
                data = dict(self.config_entry.options)
                data.update(user_input)
                if not calendar_url:
                    # Without a link, the stay in Guest Settings is the host's.
                    data.pop(CONF_BOOKING_CALENDAR_SOURCE, None)
                return self.async_create_entry(title="", data=data)

        values = {**self.config_entry.options, **(user_input or {})}
        schema = vol.Schema(
            {
                # suggested_value rather than default, so the link can be cleared.
                vol.Optional(
                    CONF_BOOKING_CALENDAR_URL,
                    description={"suggested_value": str(values.get(CONF_BOOKING_CALENDAR_URL) or "")},
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_USUAL_CHECK_IN_TIME,
                    default=str(values.get(CONF_USUAL_CHECK_IN_TIME) or DEFAULT_USUAL_CHECK_IN_TIME),
                ): selector.TimeSelector(),
                vol.Optional(
                    CONF_USUAL_CHECK_OUT_TIME,
                    default=str(values.get(CONF_USUAL_CHECK_OUT_TIME) or DEFAULT_USUAL_CHECK_OUT_TIME),
                ): selector.TimeSelector(),
            }
        )
        calendar_link = str(self.config_entry.options.get(CONF_BOOKING_CALENDAR_URL) or "").strip()
        return self.async_show_form(
            step_id="booking_calendar",
            data_schema=schema,
            errors=errors,
            description_placeholders={"calendar_booking": self._calendar_booking_text(calendar_link)},
        )

    def _calendar_booking_text(self, calendar_link: str, *, without_link: str = "") -> str:
        """What the booking calendar filled in, for a form's description (without_link when there's no link)."""
        if not calendar_link:
            return without_link
        tz = dt_util.get_default_time_zone()
        stay = current_stay(self.config_entry.options, tz)
        if stay is None or not stay.booking_id:
            return "\n\n**From the booking calendar:** no booking yet."

        def when(moment: datetime | None) -> str:
            return moment.astimezone(tz).strftime("%a %Y-%m-%d %H:%M") if moment else "not set"

        return (
            f"\n\n**From the booking calendar:** booking {stay.booking_id}, "
            f"check-in {when(stay.check_in)}, check-out {when(stay.check_out)}."
        )

    async def _async_validate_calendar(self, url: str) -> str | None:
        """Check a new booking calendar link downloads and reads as iCal; returns an error key."""
        if not valid_calendar_url(url):
            return "calendar_invalid_link"
        try:
            fetched = await fetch_calendar(async_get_clientsession(self.hass), url)
        except CalendarError:
            return "calendar_unreachable"
        try:
            await self.hass.async_add_executor_job(
                partial(parse_bookings, fetched.text or "", bookings_only=bookings_only_feed(url))
            )
        except CalendarError:
            return "calendar_not_ical"
        return None

    async def async_step_memory(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage long-term memory (PostgreSQL + optional Obsidian vault copy)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            data = dict(self.config_entry.options)
            # The password is never shown in the form; leaving it empty keeps the saved one.
            password = str(user_input.pop(CONF_MEMORY_DB_PASSWORD, "") or "")
            data.update(user_input)
            for key in _MEMORY_TEXT_FIELDS:
                data[key] = str(user_input.get(key) or "").strip()
            for key in (CONF_MEMORY_DAY_BOUNDARY_HOUR, CONF_MEMORY_ARCHIVE_RETENTION_DAYS):
                if key in user_input:
                    data[key] = int(user_input[key])  # number selectors return floats
            if password:
                data[CONF_MEMORY_DB_PASSWORD] = password

            errors = await self._async_validate_memory(MemoryConfig.from_options(data))
            if not errors:
                if await self._async_ask_logins_first(data):
                    # Saved together with the answers, so memory never lists a service as a household member.
                    self._options = data
                    return await self.async_step_logins()
                return self.async_create_entry(title="", data=data)

        values = {**self.config_entry.options, **(user_input or {})}
        if user_input is None:
            values = {**await self._async_memory_suggestions(), **values}

        def _suggested(key: str) -> dict[str, Any]:
            return {"suggested_value": str(values.get(key) or "")}

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_MEMORY_ENABLED,
                    default=bool(values.get(CONF_MEMORY_ENABLED, False)),
                ): bool,
                vol.Optional(CONF_MEMORY_DB_HOST, description=_suggested(CONF_MEMORY_DB_HOST)): str,
                vol.Optional(
                    CONF_MEMORY_DB_PORT,
                    default=int(values.get(CONF_MEMORY_DB_PORT, DEFAULT_MEMORY_DB_PORT)),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Optional(CONF_MEMORY_DB_NAME, description=_suggested(CONF_MEMORY_DB_NAME)): str,
                vol.Optional(CONF_MEMORY_DB_USER, description=_suggested(CONF_MEMORY_DB_USER)): str,
                vol.Optional(CONF_MEMORY_DB_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional(
                    CONF_MEMORY_DB_SSLMODE,
                    default=str(values.get(CONF_MEMORY_DB_SSLMODE, DEFAULT_MEMORY_DB_SSLMODE)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(SSL_MODES),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_MEMORY_VAULT_PATH, description=_suggested(CONF_MEMORY_VAULT_PATH)): str,
                vol.Optional(
                    CONF_MEMORY_VAULT_INCLUDE_PRIVATE,
                    default=bool(values.get(CONF_MEMORY_VAULT_INCLUDE_PRIVATE, False)),
                ): bool,
                vol.Optional(
                    CONF_MEMORY_DAY_BOUNDARY_HOUR,
                    default=int(values.get(CONF_MEMORY_DAY_BOUNDARY_HOUR, DEFAULT_MEMORY_DAY_BOUNDARY_HOUR)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=23, step=1, mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MEMORY_ARCHIVE_RETENTION_DAYS,
                    default=int(
                        values.get(CONF_MEMORY_ARCHIVE_RETENTION_DAYS, DEFAULT_MEMORY_ARCHIVE_RETENTION_DAYS)
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=0, max=3650, step=1, mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MEMORY_SHARE_HOUSEHOLD,
                    default=bool(values.get(CONF_MEMORY_SHARE_HOUSEHOLD, False)),
                ): bool,
            }
        )

        return self.async_show_form(step_id="memory", data_schema=schema, errors=errors)

    async def _async_memory_suggestions(self) -> dict[str, str]:
        """Starting values for the Memory text fields; saved values win over them, empty ones too.

        The host is the TimescaleDB app's, so it's suggested only on Home Assistant OS (or Supervised),
        and the vault folder only when it's ready, so it can't stop the first save.
        """
        suggestions: dict[str, str] = {
            CONF_MEMORY_DB_NAME: SUGGESTED_MEMORY_DB_NAME,
            CONF_MEMORY_DB_USER: SUGGESTED_MEMORY_DB_USER,
        }
        if is_hassio(self.hass):
            suggestions[CONF_MEMORY_DB_HOST] = SUGGESTED_MEMORY_DB_HOST
        problem = await self.hass.async_add_executor_job(
            partial(
                validate_vault,
                SUGGESTED_MEMORY_VAULT_PATH,
                config_dir=self.hass.config.config_dir,
                is_allowed_path=self.hass.config.is_allowed_path,
            )
        )
        if problem is None:
            suggestions[CONF_MEMORY_VAULT_PATH] = SUGGESTED_MEMORY_VAULT_PATH
        return suggestions

    async def _async_ask_logins_first(self, options: dict[str, Any]) -> bool:
        """Whether turning memory on asks Who uses each login first: once, and only with more than one login."""
        if not options.get(CONF_MEMORY_ENABLED) or self.config_entry.options.get(CONF_MEMORY_ENABLED):
            return False
        logins = await async_logins(self.hass)
        return len(logins) > 1 and bool(unanswered(logins, options))

    async def _async_validate_memory(self, cfg: MemoryConfig) -> dict[str, str]:
        """Dry-run the database setup and check the vault folder; changes nothing."""
        if not cfg.enabled:
            return {}
        if not cfg.configured:
            return {"base": "memory_settings_missing"}
        try:
            await self.hass.async_add_executor_job(test_connection, cfg)
        except MemoryDbError as err:
            return {"base": err.code}
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error testing the memory database")
            return {"base": "unknown"}
        if cfg.vault_path:
            problem = await self.hass.async_add_executor_job(
                partial(
                    validate_vault,
                    cfg.vault_path,
                    config_dir=self.hass.config.config_dir,
                    is_allowed_path=self.hass.config.is_allowed_path,
                )
            )
            if problem:
                return {CONF_MEMORY_VAULT_PATH: problem}
        return {}

    async def async_step_logins(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Say who uses each Home Assistant login, so memory knows who is speaking."""
        options = self._options if self._options is not None else dict(self.config_entry.options)
        logins = await async_logins(self.hass)
        if user_input is not None:
            return self.async_create_entry(title="", data=answers(logins, user_input, options))

        schema, preselected = logins_form(self.hass, logins, options)
        return self.async_show_form(
            step_id="logins",
            data_schema=schema,
            description_placeholders={"preselected": _preselected_text(preselected)},
        )

    async def async_step_support(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Choose the account Auri support signs in with: its sign-ins are announced and end after 12 hours."""
        users = await async_people_logins(self.hass)
        options = dict(self.config_entry.options)
        if user_input is not None:
            chosen = str(user_input.get(CONF_SUPPORT_USER) or NO_SUPPORT_USER)
            options[CONF_SUPPORT_USER] = chosen if chosen in {user.id for user in users} else NO_SUPPORT_USER
            return self.async_create_entry(title="", data=options)

        current = support_user_id(options)
        if CONF_SUPPORT_USER not in options:
            # Never chosen: the account named support already counts as Auri support's.
            default = await async_default_support_user(self.hass)
            current = None if default is None else default.id
        choices = [selector.SelectOptionDict(value=NO_SUPPORT_USER, label="None")]
        for user in users:
            username = username_of(user)
            label = f"{user.name} ({username})" if username and username != user.name else str(user.name or user.id)
            choices.append(selector.SelectOptionDict(value=user.id, label=label))
        if current not in {user.id for user in users}:
            current = NO_SUPPORT_USER
        schema = vol.Schema(
            {
                vol.Required(CONF_SUPPORT_USER, default=current): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=choices, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(step_id="support", data_schema=schema)

    async def async_step_metrics(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage metrics options."""
        if user_input is not None:
            data = dict(self.config_entry.options)
            data.update(user_input)
            return self.async_create_entry(title="", data=data)

        options = self.config_entry.options

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_METRICS_ENABLED,
                    default=bool(options.get(CONF_METRICS_ENABLED, False)),
                ): bool,
                vol.Optional(
                    CONF_METRICS_HOST,
                    default=str(options.get(CONF_METRICS_HOST, "")),
                ): str,
                vol.Optional(
                    CONF_METRICS_PORT,
                    default=int(options.get(CONF_METRICS_PORT, DEFAULT_METRICS_PORT)),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Optional(
                    CONF_METRICS_DATABASE,
                    default=str(options.get(CONF_METRICS_DATABASE, "")),
                ): str,
                vol.Optional(
                    CONF_METRICS_USERNAME,
                    default=str(options.get(CONF_METRICS_USERNAME, "")),
                ): str,
                vol.Optional(
                    CONF_METRICS_PASSWORD,
                    default=str(options.get(CONF_METRICS_PASSWORD, "")),
                ): str,
                vol.Optional(
                    CONF_METRICS_MEASUREMENT,
                    default=str(
                        options.get(CONF_METRICS_MEASUREMENT, DEFAULT_METRICS_MEASUREMENT)
                    ),
                ): str,
                vol.Optional(
                    CONF_METRICS_SSL,
                    default=bool(options.get(CONF_METRICS_SSL, False)),
                ): bool,
            }
        )

        return self.async_show_form(step_id="metrics", data_schema=schema)
