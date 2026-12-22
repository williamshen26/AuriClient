"""report_issue: a problem with the home a guest tells Auri about, for the household's Home issues (issues.py).

The backend offers it in guest mode while this hub says it takes reports (context.stay.issues). The answer
never says whether the problem was on the list already: a guest mustn't learn what's on it. photos: the ids of
photos the guest sent in the Hey Auri chat ("[Photo <id>]", attachments.py), copied onto the item.
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from ...issues import get_issues

ISSUE_TOOL_NAMES = frozenset({"report_issue"})


class IssueToolService:
    """Handle report_issue."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def report_issue(self, arguments: dict[str, Any]) -> dict[str, Any]:
        issues = get_issues(self.hass)
        if issues is None:
            return {
                "success": False,
                "error": "The host's list of issues isn't ready: tell the host with send_host_notification instead.",
            }
        urgent = arguments.get("urgent")
        photos = arguments.get("photos")
        if photos is not None and not isinstance(photos, list):
            return {"retry": "photos must be a list of photo ids, from the guest's [Photo <id>]"}
        return await issues.async_report(
            summary=arguments.get("summary"),
            area=arguments.get("area"),
            details=arguments.get("details"),
            urgent=urgent is True or str(urgent).strip().lower() == "true",
            # Offered to guests; the household's own reports (if a model calls it in owner mode) say so.
            guest=getattr(arguments.get("_turn"), "mode", None) != "owner",
            photos=photos,
        )
