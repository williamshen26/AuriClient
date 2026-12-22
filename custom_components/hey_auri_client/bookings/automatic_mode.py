"""What the client reports about the stay (context.stay) for the backend.

The backend decides the mode. For an account set to Automatic, it uses this
report: owner only when no stay is under way and someone from the household
is home, guest otherwise, so a cleaner between stays never gets owner mode.
"Home" is Home Assistant's presence (a person's state, usually from the
companion app's location). Persons whose login is marked Not a person under
Who uses each login don't count. In guest mode, the backend also uses it to
have Auri ask the guests their name (guest_name.py), and to know when they check
out: most likely the day they fly, and when their alarms end (alarms.py). Before
the next stay's check-in day nobody here is those guests: the backend gets that
check-in instead, when alarms set now are cleared. On the check-in day itself
whoever is here counts as the arriving guests, who may be early.
"""
from __future__ import annotations

from typing import Any, Mapping

from homeassistant.const import STATE_HOME
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ..const import CONF_MEMORY_LOGIN_PEOPLE
from ..memory.guest import CHECK_OUT_GRACE
from ..memory.identity import LOGIN_NOT_A_PERSON, household_persons
from .guest_name import name_request
from .schedule import current_stay, stay_active, stay_state


def stay_context(hass: HomeAssistant, options: Mapping[str, Any]) -> dict[str, Any]:
    """context.stay: whether a stay is under way, when its guests check out (ISO, the home's time, while they're
    staying or on their check-in day), the next guests' check-in (before its day), whether anyone from the
    household is home, and the guests' name."""
    now, tz = dt_util.now(), dt_util.get_default_time_zone()
    active = stay_active(options, now, tz, CHECK_OUT_GRACE)
    phase, until = stay_state(options, now, tz)
    stay = current_stay(options, tz)
    check_out: str | None = None
    next_check_in: str | None = None
    if phase == "staying" and until is not None:
        check_out = until.astimezone(tz).isoformat()
    elif phase == "upcoming" and stay is not None and stay.check_in is not None:
        if now.astimezone(tz).date() < stay.check_in.astimezone(tz).date():
            next_check_in = stay.check_in.astimezone(tz).isoformat()
        elif stay.check_out is not None:
            check_out = stay.check_out.astimezone(tz).isoformat()
    household_home = False
    # A person whose login someone else uses still counts here: it may be the one their phone is tracked with.
    services = {
        user_id: used_by
        for user_id, used_by in (options.get(CONF_MEMORY_LOGIN_PEOPLE) or {}).items()
        if used_by == LOGIN_NOT_A_PERSON
    }
    for person in household_persons(hass, services):
        state = hass.states.get(person["entity_id"])
        if state is not None and state.state == STATE_HOME:
            household_home = True
            break
    return {
        "active": active,
        "check_out": check_out,
        "next_check_in": next_check_in,
        "household_home": household_home,
        **name_request(options, now, tz),
    }
