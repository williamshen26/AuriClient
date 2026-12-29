"""Home issues: guests' reports, the check-out question, the pass after the stay, the household's notifications
(issues.py, plan auri-guest-issues.md, 2026-12-18), and from 0.3.0 the items kept by the client with their photos
and videos, the Home issues page's commands and links (issue_items.py, issues_panel.py, plan auri-home-issues-panel.md).

Uses pytest-homeassistant-custom-component (Linux only: Home Assistant's test harness doesn't run on Windows).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

pytest.importorskip("pytest_homeassistant_custom_component.common")

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.config_entries import SOURCE_USER  # noqa: E402
from homeassistant.core import Context, HomeAssistant, ServiceCall  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.hey_auri_client import issues as issues_module, issues_panel  # noqa: E402
from custom_components.hey_auri_client.attachments import picture_id  # noqa: E402
from custom_components.hey_auri_client.calendars import AuriCalendars  # noqa: E402
from custom_components.hey_auri_client.const import (  # noqa: E402
    CONF_BOOKING_ID,
    CONF_CHECK_IN,
    CONF_CHECK_OUT,
    CONF_CLIENT_ID,
    CONF_MEMORY_LOGIN_PEOPLE,
    CONF_SHARED_SECRET,
    DOMAIN,
    RUNTIME_CALENDARS,
    RUNTIME_ISSUES,
)
from custom_components.hey_auri_client.conversation.agent_class import ThinOpenAIAgent  # noqa: E402
from custom_components.hey_auri_client.conversation.custom_services.issue_services import IssueToolService  # noqa: E402
from custom_components.hey_auri_client.conversation.custom_services.shopping_list_services import (  # noqa: E402
    ISSUES_KEY,
    ShoppingListToolService,
)
from custom_components.hey_auri_client.conversation.helpers import get_exposed_entities  # noqa: E402
from custom_components.hey_auri_client.entities.mode import AuriModeSensor  # noqa: E402
from custom_components.hey_auri_client.issue_items import VIDEO_SECONDS  # noqa: E402
from custom_components.hey_auri_client.issues import AuriIssues, issues_list_entry  # noqa: E402
from custom_components.hey_auri_client.pictures import async_clear_guest_pictures, async_get_pictures  # noqa: E402
from custom_components.hey_auri_client.saas_client import SaaSTurnResponse  # noqa: E402

NOW = "2026-11-18T10:00:00-07:00"  # a Wednesday, in America/Phoenix (no daylight saving time)
STAY = {CONF_BOOKING_ID: "B1", CONF_CHECK_IN: "2026-11-17 15:00:00", CONF_CHECK_OUT: "2026-11-19 11:00:00"}
GUEST_TURN = SimpleNamespace(mode="guest", user_is_admin=None)
OWNER = SimpleNamespace(mode="owner", user_is_admin=True)
WS = "hey_auri_client/issues"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeApi:
    """/memory/stay-issues, answering what the test says and keeping what it was sent."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.answer: dict = {"issues": [], "listed_again": []}

    async def stay_issues(self, **fields):
        self.calls.append(fields)
        return self.answer


class FakeStore:
    """A guest memory's conversation archive."""

    def __init__(self, *said: str) -> None:
        """Each line a guest's message, or Auri's when it starts with "A:"."""
        start = dt_util.parse_datetime("2026-11-18T09:00:00-07:00")
        self.rows = []
        for index, line in enumerate(said):
            assistant = line.startswith("A:")
            self.rows.append({
                "exchange_id": f"e{index}",
                "role": "assistant" if assistant else "user",
                "content": line.removeprefix("A:").strip(),
                "kind": "chat",
                "created_at": start + timedelta(minutes=index),
                "speaker_source": None,
                "speaker_name": None,
            })

    def messages_between(self, start: datetime, end: datetime) -> list[dict]:
        return self.rows


@pytest.fixture
async def home(hass: HomeAssistant, freezer, tmp_path, monkeypatch):
    hass.config.config_dir = str(tmp_path)
    hass.config.media_dirs = {"local": str(tmp_path / "media")}
    (tmp_path / ".storage").mkdir()
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("America/Phoenix")
    await async_setup_component(hass, "homeassistant", {})
    shopping = MockConfigEntry(domain="shopping_list")
    shopping.add_to_hass(hass)
    await hass.config_entries.async_setup(shopping.entry_id)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "client", CONF_SHARED_SECRET: "secret"}, options=dict(STAY))
    entry.add_to_hass(hass)
    calendars = AuriCalendars(hass, entry, None)
    api = FakeApi()
    issues = AuriIssues(hass, entry, memory_api=api)
    runtime = hass.data.setdefault(DOMAIN, {}).setdefault("runtime", {})
    runtime[RUNTIME_CALENDARS] = calendars
    runtime[RUNTIME_ISSUES] = issues
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        issues_module.persistent_notification, "async_create", lambda _hass, message, title=None, **_: notes.append((title, message))
    )
    pushed: list[dict] = []

    async def host_notify(call: ServiceCall) -> None:
        pushed.append(dict(call.data))

    hass.services.async_register("notify", "notify", host_notify)
    await calendars.async_start()
    await issues.async_start()
    tools = IssueToolService(hass)
    shopping_tools = ShoppingListToolService(hass)

    async def report(turn=GUEST_TURN, **arguments):
        return await tools.report_issue({**arguments, "_turn": turn})

    async def shop(name: str, turn=OWNER, **arguments):
        return await getattr(shopping_tools, name)({"entity_id": "todo.shopping_list", **arguments, "_turn": turn})

    async def hosting() -> None:
        calendars.note_account_mode("auto")
        await hass.async_block_till_done(wait_background_tasks=True)
        await issues._async_tick()  # noqa: SLF001

    yield SimpleNamespace(
        entry=entry, calendars=calendars, issues=issues, api=api, notes=notes, pushed=pushed,
        report=report, shop=shop, hosting=hosting, freezer=freezer, tmp_path=tmp_path,
    )
    issues.async_stop()
    calendars.async_stop()


def _items(home) -> dict[str, str]:
    """Open and done items: summary → description (its room, then its notes, as the list showed it before 0.3.0)."""
    return {item.summary: item.description for item in home.issues.items.items()}


# ── the list ─────────────────────────────────────────────────────────────────


async def test_home_issues_is_no_entity_and_the_dashboard_finds_its_page(hass: HomeAssistant, home) -> None:
    """Before 0.3.0 it was a Local To-do, which Home Assistant's To-do panel showed to every login (a guest tablet
    too). Now the client keeps it: nothing in the To-do panel, nothing for Assist or a guest turn to see."""
    await home.hosting()
    await home.report(summary="Shower drips", area="Bathroom")
    assert not [e for e in hass.config_entries.async_entries("local_todo") if e.data.get("storage_key") == "home_issues"]
    assert not [state.entity_id for state in hass.states.async_all("todo") if "issue" in state.entity_id]
    assert all("issue" not in entity["entity_id"] for entity in get_exposed_entities(hass))
    assert AuriModeSensor(home.entry, home.calendars).extra_state_attributes["issues_panel"] == "/hey-auri-issues"


async def test_a_local_todo_from_before_0_3_0_moves_in(hass: HomeAssistant, home) -> None:
    await hass.config_entries.flow.async_init("local_todo", context={"source": SOURCE_USER}, data={"todo_list_name": "Home Issues"})
    await hass.async_block_till_done()
    old = issues_list_entry(hass)
    assert old is not None
    for summary, description in (
        ("Shower drips", "Room: Bathroom\nReported by the guests during their stay (Nov 10–12, booking B0)\nFor a minute."),
        ("Garage door squeaks", "Added by the household"),
    ):
        await hass.services.async_call("todo", "add_item", {"item": summary, "description": description},
                                       target={"entity_id": "todo.home_issues"}, blocking=True)
    await hass.services.async_call("todo", "update_item", {"item": "Garage door squeaks", "status": "completed"},
                                   target={"entity_id": "todo.home_issues"}, blocking=True)
    home.issues.items.legacy_imported = False  # as on a hub that had 0.2.29

    await home.issues._async_tick()  # noqa: SLF001
    await hass.async_block_till_done()

    shower = home.issues.items.find_open("Shower drips")
    assert (shower.room, shower.notes) == ("Bathroom", ["Reported by the guests during their stay (Nov 10–12, booking B0)", "For a minute."])
    assert [i.summary for i in home.issues.items.items() if i.done] == ["Garage door squeaks"]
    assert issues_list_entry(hass) is None and home.issues.items.legacy_imported
    # Once: the next minute imports nothing.
    await home.issues._async_tick()  # noqa: SLF001
    assert len(home.issues.items.items()) == 2


async def test_a_guest_report_goes_on_the_list_with_its_stay(hass: HomeAssistant, home) -> None:
    await home.hosting()
    answer = await home.report(summary="  Shower drips after it's turned off ", area="Bathroom", details="For about a minute.")
    assert answer == {"success": True}
    assert _items(home) == {
        "Shower drips after it's turned off": (
            "Room: Bathroom\nReported by the guests on Nov 18, during their stay (Nov 17–19, booking B1)\nFor about a minute."
        )
    }

    # Said again this stay: one item, and the guest can't tell it was there already.
    assert await home.report(summary="shower drips after its turned off") == {"success": True}
    assert len(_items(home)) == 1
    assert "retry" in await home.report(summary=" ?! ")
    assert not home.notes and not home.pushed  # not urgent: the household hears after the stay


async def test_a_guests_chat_photos_go_with_their_report(hass: HomeAssistant, home) -> None:
    """The guest sent a photo in the Hey Auri chat ("[Photo <id>]"): it stays on the item after the stay's pictures go."""
    pictures = await async_get_pictures(hass)
    photo = await pictures.async_add(_jpeg((900, 600)), title="Leak", kind="upload", guest=True, max_side=2048, author="")
    answer = await home.report(summary="Water under the sink", area="Kitchen", photos=[picture_id(photo), "nothing-here"])
    assert answer == {"success": True}
    item = home.issues.items.find_open("Water under the sink")
    (attachment,) = item.attachments
    assert (attachment.kind, attachment.source, attachment.state) == ("photo", "guest", "ready")
    await async_clear_guest_pictures(hass, "the stay ended")
    assert home.issues.items.file_path(item, attachment).is_file()
    assert "retry" in await home.report(summary="Fan rattles", photos="not a list")


async def test_the_household_reaches_the_list_and_guests_never_do(hass: HomeAssistant, home) -> None:
    await home.hosting()
    await home.report(summary="TV remote missing", area="Living room")
    owner = await home.shop("get_shopping_list", OWNER, status=["needs_action"], list="issues")
    assert owner["list"] == "issues"
    assert [item["summary"] for item in owner[ISSUES_KEY]["items"]] == ["TV remote missing"]
    assert "Reported by the guests" in owner[ISSUES_KEY]["items"][0]["description"]

    # A guest naming it gets their own shopping list.
    guest = await home.shop("get_shopping_list", GUEST_TURN, status=["needs_action"], list="issues")
    assert guest["list"] == "guest" and ISSUES_KEY not in guest
    assert (await home.shop("add_shopping_list_item", GUEST_TURN, item="Fix the TV", list="issues"))["list"] == "guest"
    assert list(_items(home)) == ["TV remote missing"]

    # The household adds and ticks off.
    assert (await home.shop("add_shopping_list_item", OWNER, item="Garage door squeaks", list="issues"))["list"] == "issues"
    uid = owner[ISSUES_KEY]["items"][0]["uid"]
    assert (await home.shop("mark_shopping_list_item_complete", OWNER, uid=uid, list="issues"))["success"]
    open_items = await home.shop("get_shopping_list", OWNER, status=["needs_action"], list="issues")
    assert [item["summary"] for item in open_items[ISSUES_KEY]["items"]] == ["Garage door squeaks"]
    assert "retry" in await home.shop("mark_shopping_list_item_complete", OWNER, uid="zzzzzzzz", list="issues")
    assert (await home.shop("remove_completed_shopping_list_item", OWNER, list="issues"))["removed"] == 1
    assert list(_items(home)) == ["Garage door squeaks"]


async def test_urgent_reports_reach_the_household_at_once(hass: HomeAssistant, home) -> None:
    await home.hosting()
    answer = await home.report(summary="Water leaking under the kitchen sink", area="Kitchen", urgent=True)
    assert answer == {"success": True, "host_notified": True}
    message = "Water leaking under the kitchen sink (Kitchen). Stay Nov 17–19, booking B1."
    assert home.pushed == [{"title": "Urgent: the guests reported a problem", "message": message}]
    assert home.notes == [("Urgent: the guests reported a problem", message)]

    # Without a phone or the host's notify, Auri mustn't say the host knows.
    hass.services.async_remove("notify", "notify")
    assert (await home.report(summary="No hot water", urgent="true"))["host_notified"] is False


async def test_a_problem_reported_between_stays_isnt_blamed_on_the_next_guests(hass: HomeAssistant, home) -> None:
    """Before the next check-in, whoever talks to Auri in guest mode (a cleaner, the household while presence is
    wrong) isn't those guests: Guest Settings already hold their booking."""
    next_stay = {CONF_BOOKING_ID: "B2", CONF_CHECK_IN: "2026-11-20 15:00:00", CONF_CHECK_OUT: "2026-11-22 11:00:00"}
    hass.config_entries.async_update_entry(home.entry, options=next_stay)
    await home.hosting()

    assert await home.report(summary="Dishwasher doesn't drain", area="Kitchen") == {"success": True, "host_notified": True}
    assert _items(home) == {
        "Dishwasher doesn't drain": "Room: Kitchen\nReported between stays on Nov 18, before the Nov 20–22 stay (booking B2)"
    }
    # The household hears at once, not urgent or not: no stay's summary will carry it.
    message = "Dishwasher doesn't drain (Kitchen). Reported in guest mode before the Nov 20–22 stay (booking B2)."
    assert home.pushed == [{"title": "A problem was reported between stays", "message": message}]
    assert await home.report(summary="dishwasher doesnt drain") == {"success": True}  # said again: once is enough
    assert len(home.pushed) == 1
    await home.report(summary="No heat", urgent=True)
    assert home.pushed[-1]["title"] == "Urgent: a problem was reported between stays"
    assert not home.issues._stays.get("booking:B2", {}).get("added")  # noqa: SLF001  (not in that stay's summary)

    # The guests finding it too still adds their line.
    home.freezer.move_to("2026-11-21T10:00:00-07:00")
    assert await home.report(summary="Dishwasher doesn't drain") == {"success": True}
    assert "\nAlso: Reported by the guests on Nov 21, during their stay (Nov 20–22, booking B2)" in _items(home)["Dishwasher doesn't drain"]
    assert home.issues._stays["booking:B2"]["added"] == ["Dishwasher doesn't drain (again)"]  # noqa: SLF001


async def test_phones_are_the_households_not_support_or_a_shared_tablet(hass: HomeAssistant, home) -> None:
    owner_user, tablet_user = await hass.auth.async_create_user("Will"), await hass.auth.async_create_user("Tablet")
    registry = dr.async_get(hass)
    phones = {}
    for name, user in (("Will's phone", owner_user), ("Hall tablet", tablet_user)):
        app = MockConfigEntry(domain="mobile_app", data={"user_id": user.id}, title=name)
        app.add_to_hass(hass)
        phones[name] = registry.async_get_or_create(config_entry_id=app.entry_id, identifiers={("mobile_app", name)}).id
    hass.config_entries.async_update_entry(home.entry, options={**home.entry.options, CONF_MEMORY_LOGIN_PEOPLE: {tablet_user.id: "shared"}})
    assert await home.issues._async_household_phones() == [phones["Will's phone"]]  # noqa: SLF001


# ── the check-out question ─────────────────────────────────────────────────


async def test_the_check_out_question_comes_once_from_the_evening_before(hass: HomeAssistant, home) -> None:
    flags = lambda: home.issues.stay_flags(home.entry.options)  # noqa: E731
    assert flags() == {"issues": True, "issues_language": "en", "ask_issues": False}
    home.freezer.move_to("2026-11-18T17:59:00-07:00")
    assert not flags()["ask_issues"]
    home.freezer.move_to("2026-11-18T18:00:00-07:00")
    assert flags()["ask_issues"]
    home.issues.mark_asked()
    assert not flags()["ask_issues"]

    # A one-night stay isn't asked the evening they arrive, but in the morning.
    hass.config_entries.async_update_entry(
        home.entry, options={CONF_BOOKING_ID: "B2", CONF_CHECK_IN: "2026-11-18 15:00:00", CONF_CHECK_OUT: "2026-11-19 11:00:00"}
    )
    home.freezer.move_to("2026-11-18T20:00:00-07:00")
    assert not flags()["ask_issues"]
    home.freezer.move_to("2026-11-19T07:00:00-07:00")
    assert flags()["ask_issues"]
    # Until the stay ends, an hour after check-out.
    home.freezer.move_to("2026-11-19T12:01:00-07:00")
    assert not flags()["ask_issues"]


class ScriptedClient:
    """The backend, answering turns and tool results from a script and keeping what it was sent."""

    def __init__(self, *responses: SaaSTurnResponse) -> None:
        self.responses = list(responses)
        self.payloads: list[dict] = []

    async def send_user_turn(self, payload: dict) -> SaaSTurnResponse:
        self.payloads.append(payload)
        return self.responses.pop(0)

    send_tool_results = send_user_turn


def reply(content: str, mode: str = "guest") -> SaaSTurnResponse:
    return SaaSTurnResponse(response_type="final", conversation_id="s1", content=content, mode=mode)


def report_call(**arguments) -> SaaSTurnResponse:
    call = {"id": "c1", "type": "function", "function": {"name": "report_issue", "arguments": json.dumps(arguments)}}
    return SaaSTurnResponse(response_type="tool_calls", conversation_id="s1", turn_id="t1", tool_calls=[call], mode="guest")


async def say(agent: ThinOpenAIAgent, text: str, *, device_id: str | None = "satellite-1") -> conversation.ConversationResult:
    return await agent.async_process(
        conversation.ConversationInput(
            text=text, context=Context(), conversation_id="s1", device_id=device_id,
            satellite_id=None, language="en", agent_id="hey_auri_client",
        )
    )


async def test_auri_asks_once_at_check_out_and_the_answer_goes_on_the_list(hass: HomeAssistant, home) -> None:
    await home.hosting()
    agent = ThinOpenAIAgent(hass, home.entry)

    # Before the evening before check-out: reports are taken, nothing is asked.
    agent.client = client = ScriptedClient(reply("The Wi-Fi is HomeNet."))
    await say(agent, "What's the Wi-Fi?")
    stay = client.payloads[0]["context"]["stay"]
    assert (stay["issues"], stay["issues_language"], stay["ask_issues"]) == (True, "en", False)

    home.freezer.move_to("2026-11-18T19:00:00-07:00")
    # An automation talking to Auri isn't asked.
    agent.client = client = ScriptedClient(reply("Done."))
    await say(agent, "Tell the guests the pool closes at 9", device_id=None)
    assert client.payloads[0]["context"]["stay"]["ask_issues"] is False

    # A reply that only confirms (after a device command the model sometimes skips the question, 2026-12-21):
    # the question waits for the next reply instead of being lost for the stay.
    agent.client = client = ScriptedClient(reply("Office light is on."))
    await say(agent, "Turn on the light in the office")
    assert client.payloads[0]["context"]["stay"]["ask_issues"] is True
    assert home.issues.stay_flags(home.entry.options)["ask_issues"] is True

    # The first guest conversation: Auri asks, instead of the guests' name, and only once.
    agent.client = client = ScriptedClient(reply("Checkout is at 11. Before you go, was anything broken?"))
    await say(agent, "When is checkout?")
    stay = client.payloads[0]["context"]["stay"]
    assert stay["ask_issues"] is True and stay["ask_name"] is False
    assert home.issues.stay_flags(home.entry.options)["ask_issues"] is False

    # The answer goes on the list as reported at check-out; the tool's answer says nothing of what's there.
    agent.client = client = ScriptedClient(
        report_call(summary="Lamp in the bedroom doesn't turn on", area="Bedroom", urgent=False), reply("Thanks, I'll tell the host.")
    )
    await say(agent, "The bedroom lamp doesn't work")
    assert client.payloads[1]["tool_results"][0]["result"] == {"success": True}
    assert "Reported by the guests on Nov 18, when Auri asked before check-out (Nov 17–19, booking B1)" in _items(home)["Lamp in the bedroom doesn't turn on"]


# ── after the stay ─────────────────────────────────────────────────────────


async def test_the_pass_adds_what_was_mentioned_and_tells_the_household(hass: HomeAssistant, home) -> None:
    await home.hosting()
    # Open from an earlier stay.
    home.issues.items.add("TV remote missing", "", ["Reported by the guests during their stay (Nov 10–12, booking B0)"])
    await home.report(summary="Shower drips", area="Bathroom")
    await hass.async_block_till_done(wait_background_tasks=True)  # its match: not the remote (the fake says none)
    home.api.calls.clear()
    home.api.answer = {
        "issues": [
            {"summary": "Dishwasher leaves dishes dirty", "area": "Kitchen", "details": ""},
            {"summary": "shower drips", "area": "Bathroom", "details": ""},  # reported this stay already
        ],
        "listed_again": [0],
    }
    store = FakeStore("the dishwasher didn't clean anything", "A:Sorry about that.", "the remote is gone again")

    home.freezer.move_to("2026-11-19T12:00:00-07:00")
    await home.issues.async_before_guest_erase(store, {"stay": "booking:B1"})

    (call,) = home.api.calls
    assert call["scope"] == "guest" and call["language"] == "en" and call["stay"] == "Nov 17–19"
    assert call["listed"] == [{"id": 0, "summary": "TV remote missing"}, {"id": 1, "summary": "Shower drips"}]
    assert "Guest: the dishwasher didn't clean anything" in call["transcript"] and "Assistant: Sorry about that." in call["transcript"]
    items = _items(home)
    assert set(items) == {"TV remote missing", "Shower drips", "Dishwasher leaves dishes dirty"}
    assert items["Dishwasher leaves dishes dirty"] == "Room: Kitchen\nMentioned by the guests during their stay (Nov 17–19, booking B1)"
    assert items["TV remote missing"].endswith("\nAlso: Mentioned by the guests during their stay (Nov 17–19, booking B1)")
    assert home.notes == [(
        "What the guests reported",
        "From the Nov 17–19 stay: Shower drips (Bathroom); Dishwasher leaves dishes dirty (Kitchen); TV remote missing (again)."
        " They're on the Home Issues list.",
    )]

    # Once per stay: an erase retried later doesn't ask or tell again.
    await home.issues.async_before_guest_erase(store, {"stay": "booking:B1"})
    assert len(home.api.calls) == 1 and len(home.notes) == 1
    await home.issues._async_tick()  # noqa: SLF001
    assert len(home.notes) == 1


async def test_without_the_pass_the_household_still_hears_after_the_stay(hass: HomeAssistant, home) -> None:
    await home.hosting()
    await home.report(summary="Shower drips", area="Bathroom")
    # The next booking replaces the stay's dates; its record kept them.
    hass.config_entries.async_update_entry(
        home.entry, options={CONF_BOOKING_ID: "B2", CONF_CHECK_IN: "2026-11-20 15:00:00", CONF_CHECK_OUT: "2026-11-22 11:00:00"}
    )
    home.freezer.move_to("2026-11-19T12:09:00-07:00")  # the stay ended at 12:00: still waiting for a pass
    await home.issues._async_tick()  # noqa: SLF001
    assert not home.notes
    home.freezer.move_to("2026-11-19T12:11:00-07:00")
    await home.issues._async_tick()  # noqa: SLF001
    assert home.notes == [("What the guests reported", "From the Nov 17–19 stay: Shower drips (Bathroom). They're on the Home Issues list.")]
    await home.issues._async_tick()  # noqa: SLF001
    assert len(home.notes) == 1

    # A pass that comes later (the database was down) tells only what it found.
    home.api.answer = {"issues": [{"summary": "Kettle missing", "area": "Kitchen", "details": ""}], "listed_again": []}
    await home.issues.async_before_guest_erase(FakeStore("where is the kettle"), {"stay": "booking:B1"})
    assert home.notes[-1] == ("What the guests reported", "From the Nov 17–19 stay, also: Kettle missing (Kitchen). They're on the Home Issues list.")


async def test_a_quiet_stay_sends_nothing_and_a_failed_pass_is_skipped(hass: HomeAssistant, home) -> None:
    await home.hosting()
    await home.issues.async_before_guest_erase(FakeStore("thanks for everything"), {"stay": "booking:B1"})
    assert not home.notes

    async def unreachable(**_fields):
        from custom_components.hey_auri_client.memory.api import MemoryApiError  # noqa: PLC0415

        raise MemoryApiError("Hey Auri can't be reached", status_code=503)

    home.api.stay_issues = unreachable
    await home.report(summary="Fridge light out", area="Kitchen")
    hass.config_entries.async_update_entry(home.entry, options={CONF_BOOKING_ID: "B2", CONF_CHECK_IN: "2026-11-20 15:00:00", CONF_CHECK_OUT: "2026-11-22 11:00:00"})
    await home.issues.async_before_guest_erase(FakeStore("bye"), {"stay": "booking:B2"})  # no report, failed pass: nothing to tell
    assert not home.notes
    assert list(_items(home)) == ["Fridge light out"]


# ── the Home issues page (administrators only) ─────────────────────────────


def _jpeg(size: tuple[int, int] = (1200, 900)) -> bytes:
    from PIL import Image  # noqa: PLC0415

    out = io.BytesIO()
    Image.new("RGB", size, (200, 120, 60)).save(out, "JPEG")
    return out.getvalue()


def _clip(path: Path, seconds: int, size: str = "320x240") -> bytes:
    """A short test video with sound, as a phone's would have."""
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10", "-f", "lavfi",
         "-i", "sine=frequency=440", "-t", str(seconds), "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture
async def page(hass: HomeAssistant, home):
    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "websocket_api", {})
    issues_panel.async_register(hass)
    return home


async def _ws(client, message_id: int, **message) -> tuple[dict, list[dict]]:
    """A command's answer, and the subscription's events that came first (a change goes out before its answer)."""
    await client.send_json({"id": message_id, **message})
    events: list[dict] = []
    while True:
        answer = await client.receive_json()
        if answer["id"] == message_id and answer["type"] == "result":
            return answer, events
        events.append(answer["event"])


async def test_only_administrators_reach_home_issues(
    hass: HomeAssistant, page, hass_ws_client, hass_read_only_access_token
) -> None:
    other = await hass_ws_client(hass, hass_read_only_access_token)
    refused, _ = await _ws(other, 1, type=f"{WS}/subscribe")
    assert not refused["success"] and refused["error"]["code"] == "unauthorized"
    assert not (await _ws(other, 2, type=f"{WS}/add", summary="Broken chair"))[0]["success"]

    admin = await hass_ws_client(hass)
    assert (await _ws(admin, 1, type=f"{WS}/subscribe"))[0]["success"]
    first = (await admin.receive_json())["event"]
    assert first["items"] == [] and first["limits"]["chunk_bytes"] == 8 * 1024 * 1024

    added, events = await _ws(admin, 2, type=f"{WS}/add", summary="Broken chair", room="Kitchen", note="The back leg")
    item_id = added["result"]["item_id"]
    assert events[-1]["items"][0]["summary"] == "Broken chair"
    assert events[-1]["items"][0]["notes"] == ["Added by the household", "The back leg"]

    changed, events = await _ws(admin, 3, type=f"{WS}/update", item_id=item_id, room="Dining room", note="Glued", done=True)
    assert changed["success"]
    item = events[-1]["items"][0]
    assert (item["room"], item["done"], item["notes"][-1]) == ("Dining room", True, "Glued")
    assert not (await _ws(admin, 4, type=f"{WS}/update", item_id="nope", done=True))[0]["success"]
    deleted, events = await _ws(admin, 5, type=f"{WS}/delete", item_id=item_id)
    assert deleted["success"] and events[-1]["items"] == []


async def test_photos_go_on_an_item_and_their_links_never_answer_401(
    hass: HomeAssistant, page, hass_client, hass_client_no_auth, hass_read_only_access_token
) -> None:
    item = page.issues.items.add("Stain on the sofa", "Living room", ["Added by the household"])
    admin = await hass_client()
    response = await admin.post(f"/api/hey_auri_client/issues/photo?item={item.id}", data=_jpeg((3000, 2000)))
    assert response.status == 200
    (attachment,) = item.attachments
    assert (attachment.kind, attachment.width, attachment.height) == ("photo", 2048, 1365)

    anonymous = await hass_client_no_auth()
    full = await anonymous.get(f"/api/hey_auri_client/issue_media/{attachment.key}")
    thumb = await anonymous.get(f"/api/hey_auri_client/issue_media/{attachment.key}/thumb")
    assert (full.status, full.headers["Content-Type"], thumb.status) == (200, "image/jpeg", 200)
    assert (await anonymous.get("/api/hey_auri_client/issue_media/not-a-key")).status == 404

    # Only administrators add; anyone else gets 403 (never 401, which Home Assistant counts as a failed login).
    reader = await hass_client(hass_read_only_access_token)
    assert (await reader.post(f"/api/hey_auri_client/issues/photo?item={item.id}", data=_jpeg())).status == 403
    assert (await anonymous.post(f"/api/hey_auri_client/issues/photo?item={item.id}", data=_jpeg())).status == 403
    assert (await admin.post(f"/api/hey_auri_client/issues/photo?item={item.id}", data=b"not a photo")).status == 400
    assert (await admin.post("/api/hey_auri_client/issues/photo?item=nope", data=_jpeg())).status == 404

    assert await page.issues.items.async_delete_attachment(item.id, attachment.id)
    assert (await anonymous.get(f"/api/hey_auri_client/issue_media/{attachment.key}")).status == 404


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg, as Home Assistant has")
async def test_a_video_goes_up_in_pieces_and_plays_in_every_browser(
    hass: HomeAssistant, page, hass_client, hass_client_no_auth, hass_ws_client
) -> None:
    item = page.issues.items.add("Faucet won't turn on", "Kitchen", ["Added by the household"])
    data = _clip(page.tmp_path / "clip.mp4", 3)
    ws = await hass_ws_client(hass)
    started = (await _ws(ws, 1, type=f"{WS}/video_start", item_id=item.id, size=len(data)))[0]["result"]
    admin = await hass_client()
    half = len(data) // 2
    url = f"/api/hey_auri_client/issues/video?upload={started['upload_id']}"
    assert (await admin.post(f"{url}&offset=0&last=0", data=data[:half])).status == 200
    assert (await admin.post(f"{url}&offset=5&last=0", data=data[half:])).status == 409  # not where it left off
    done = await (await admin.post(f"{url}&offset={half}&last=1", data=data[half:])).json()
    (attachment,) = item.attachments
    assert done["attachment_id"] == attachment.id
    await hass.async_block_till_done(wait_background_tasks=True)

    assert (attachment.state, attachment.cut) == ("ready", False)
    assert 2.5 <= attachment.seconds <= 3.5
    anonymous = await hass_client_no_auth()
    video = await anonymous.get(f"/api/hey_auri_client/issue_media/{attachment.key}")
    poster = await anonymous.get(f"/api/hey_auri_client/issue_media/{attachment.key}/poster")
    assert (video.status, video.headers["Content-Type"], poster.status) == (200, "video/mp4", 200)
    assert not (page.tmp_path / "media" / "hey_auri" / "issues" / ".incoming").exists() or not any(
        (page.tmp_path / "media" / "hey_auri" / "issues" / ".incoming").iterdir()
    )

    # Too big, or for an item that isn't there: refused before anything is sent.
    assert not (await _ws(ws, 2, type=f"{WS}/video_start", item_id=item.id, size=2 * 1024**3))[0]["success"]
    assert not (await _ws(ws, 3, type=f"{WS}/video_start", item_id="nope", size=100))[0]["success"]
    # A file that isn't a video fails, and says so.
    broken = page.tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    failed = await page.issues.items.async_add_video_file(item.id, broken)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert failed.state == "failed" and failed.error


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg, as Home Assistant has")
async def test_a_long_video_is_cut_to_a_minute(hass: HomeAssistant, page) -> None:
    item = page.issues.items.add("Walls scuffed", "Hall", ["Added by the household"])
    clip = page.tmp_path / "long.mp4"
    _clip(clip, VIDEO_SECONDS + 4, size="160x120")
    attachment = await page.issues.items.async_add_video_file(item.id, clip)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert attachment.state == "ready" and attachment.cut and attachment.seconds == VIDEO_SECONDS
    assert not clip.exists()  # the original goes once it's re-encoded


async def test_items_and_their_attachments_survive_a_restart(hass: HomeAssistant, home) -> None:
    item = home.issues.items.add("Cracked tile", "Bathroom", ["Added by the household"])
    await home.issues.items.async_add_photo(item.id, _jpeg())
    home.issues.items.update(item.id, done=True)
    home.freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)  # the delayed save
    await hass.async_block_till_done()
    again = AuriIssues(hass, home.entry)
    await again.items.async_load()
    (kept,) = again.items.items()
    assert (kept.summary, kept.room, kept.done, len(kept.attachments)) == ("Cracked tile", "Bathroom", True, 1)
    assert again.items.file_path(kept, kept.attachments[0]).is_file()


# ── the same problem in other words ──────────────────────────────────────────


async def test_a_report_in_other_words_goes_on_the_open_item(hass: HomeAssistant, home) -> None:
    """The user's hub, Dec 23: "Bathroom fan is very loud" became a second item beside the earlier stay's "Bathroom
    fan makes a strange noise". Now the report is matched by meaning and goes on that item as a dated line."""
    await home.hosting()
    home.issues.items.add("Bathroom fan makes a strange noise", "bathroom", ["Reported by the guests during their stay (Nov 10–12, booking B0)"])
    home.api.answer = {"issues": [], "listed_again": [0]}

    assert await home.report(summary="Bathroom fan is very loud", area="bathroom") == {"success": True}
    await hass.async_block_till_done(wait_background_tasks=True)

    (call,) = home.api.calls
    assert call["listed"] == [{"id": 0, "summary": "Bathroom fan makes a strange noise"}]
    assert call["transcript"].endswith("Guest: Bathroom fan is very loud (bathroom)") and call["stay"] == "Nov 17–19"
    items = _items(home)
    assert set(items) == {"Bathroom fan makes a strange noise"}
    assert items["Bathroom fan makes a strange noise"].endswith(
        "\nAlso: Reported by the guests on Nov 18, during their stay (Nov 17–19, booking B1): Bathroom fan is very loud (bathroom)"
    )
    (record,) = home.issues._stays.values()  # noqa: SLF001
    assert record["added"] == ["Bathroom fan makes a strange noise (bathroom) (again)"]  # for the stay's summary


async def test_a_different_problem_stays_an_item_of_its_own(hass: HomeAssistant, home) -> None:
    await home.hosting()
    home.issues.items.add("Kitchen is leaking", "kitchen", ["Reported by the guests during their stay (Nov 10–12, booking B0)"])

    await home.report(summary="Shower is leaking", area="bathroom")
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(home.api.calls) == 1
    assert set(_items(home)) == {"Kitchen is leaking", "Shower is leaking"}
    (record,) = home.issues._stays.values()  # noqa: SLF001
    assert record["added"] == ["Shower is leaking (bathroom)"]


async def test_the_reply_never_waits_for_the_match_and_hey_auri_down_keeps_the_report(hass: HomeAssistant, home) -> None:
    await home.hosting()
    home.issues.items.add("Kitchen is leaking", "kitchen", ["Reported by the guests during their stay (Nov 10–12, booking B0)"])
    asked = asyncio.Event()
    release = asyncio.Event()

    async def slow_then_down(**fields):
        asked.set()
        await release.wait()
        from custom_components.hey_auri_client.memory.api import MemoryApiError  # noqa: PLC0415

        raise MemoryApiError("Hey Auri can't be reached", status_code=503)

    home.api.stay_issues = slow_then_down

    assert await home.report(summary="Kitchen sink is leaking", area="kitchen") == {"success": True}
    await asked.wait()
    assert "Kitchen sink is leaking" in _items(home)  # on the list while Hey Auri thinks

    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert set(_items(home)) == {"Kitchen is leaking", "Kitchen sink is leaking"}


async def test_nothing_is_asked_when_no_other_item_is_open(hass: HomeAssistant, home) -> None:
    await home.hosting()

    await home.report(summary="Shower drips", area="Bathroom")
    await home.report(summary="Shower drips", area="Bathroom")  # the same words: matched without asking
    await hass.async_block_till_done(wait_background_tasks=True)

    assert home.api.calls == [] and set(_items(home)) == {"Shower drips"}
