"""Fix for me on the hub (issue_repairs.py, issues_panel.py; plan auri-home-issues-panel.md, Phase 2, 2026-12-21):
sending problems to Hey Auri with their photos and videos, the statuses coming back when an answer says they changed,
the owner's cancel / "it's fixed" / reopen, and the sentences the page shows when it can't be done.

Hey Auri (AuriService apis/repairs) is played by aioclient_mock, through the real SaaSClient (signed requests).
Uses pytest-homeassistant-custom-component (Linux only: Home Assistant's test harness doesn't run on Windows).
"""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

import aiohttp
import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.core import HomeAssistant, ServiceCall  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.hey_auri_client import issues as issues_module, issues_panel  # noqa: E402
from custom_components.hey_auri_client.const import CONF_CLIENT_ID, CONF_SHARED_SECRET, DOMAIN, RUNTIME_ISSUES  # noqa: E402
from custom_components.hey_auri_client.issue_repairs import change_text  # noqa: E402
from custom_components.hey_auri_client.issues import AuriIssues  # noqa: E402
from custom_components.hey_auri_client.saas_client import SaaSClient  # noqa: E402

NOW = "2026-11-18T10:00:00-07:00"  # America/Phoenix (no daylight saving time)
WS = "hey_auri_client/issues"
API = "https://api.example"
REQUEST_ID = "r-20261118170000-abc123"
UPLOAD = "https://repairs.example/upload"
CONTACT = {"name": "Sam Lee", "phone": "604-555-0100", "email": ""}
ADDRESS = "123 Example St, Vancouver"
GUEST_NOTE = "Reported by the guests during their stay (Nov 17–19, booking B1)"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def fixing(hass: HomeAssistant, freezer, tmp_path, monkeypatch, aioclient_mock):
    hass.config.config_dir = str(tmp_path)
    hass.config.media_dirs = {"local": str(tmp_path / "media")}
    (tmp_path / ".storage").mkdir()
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("America/Phoenix")
    await async_setup_component(hass, "homeassistant", {})
    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "websocket_api", {})
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "client", CONF_SHARED_SECRET: "secret"})
    entry.add_to_hass(hass)
    client = SaaSClient(hass, endpoint=API, timeout=5, client_id="c", shared_secret="s")
    connected = {"client": client}
    issues = AuriIssues(hass, entry, client=lambda: connected["client"])
    client.on_repairs_changed = issues.repairs.note_changed  # as __init__.py wires it
    hass.data.setdefault(DOMAIN, {}).setdefault("runtime", {})[RUNTIME_ISSUES] = issues
    await issues.items.async_load()
    await issues.repairs.async_load()
    issues_panel.async_register(hass)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        issues_module.persistent_notification, "async_create", lambda _hass, message, title=None, **_: notes.append((title, message))
    )
    pushed: list[dict] = []

    async def host_notify(call: ServiceCall) -> None:
        pushed.append(dict(call.data))

    hass.services.async_register("notify", "notify", host_notify)
    yield SimpleNamespace(issues=issues, client=client, connected=connected, http=aioclient_mock, notes=notes, pushed=pushed,
                          freezer=freezer)
    issues.async_stop()


def _jpeg(color: tuple[int, int, int] = (200, 120, 60)) -> bytes:
    from PIL import Image  # noqa: PLC0415

    out = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(out, "JPEG")
    return out.getvalue()


async def _ws(client, message_id: int, **message) -> tuple[dict, list[dict]]:
    """A command's answer, and the subscription's events that came first."""
    await client.send_json({"id": message_id, **message})
    events: list[dict] = []
    while True:
        answer = await client.receive_json()
        if answer["id"] == message_id and answer["type"] == "result":
            return answer, events
        events.append(answer["event"])


def _request(item_id: str, *changes: dict, status: str = "pending", company: dict | None = None,
             scheduled_for: str | None = None) -> dict:
    """A request as Hey Auri sends it to the hub (AuriService repair_service.hub_view)."""
    history = [{"at": "2026-11-18T17:00:00Z", "status": "pending", "by": "owner"}, *changes]
    return {"request_id": REQUEST_ID, "created_at": "2026-11-18T17:00:00Z", "status": "open", "items": [
        {"item_id": item_id, "status": status, "company": company, "scheduled_for": scheduled_for, "history": history}]}


def _answer(http, **paths) -> None:
    """Hey Auri's next answers, by its hub path (start, confirm, status, update, conversation): a JSON body, or an
    (HTTP status, JSON body) pair, or an exception. Forgets the earlier answers and calls."""
    http.clear_requests()
    for name, answer in paths.items():
        url = f"{API}/conversation" if name == "conversation" else f"{API}/hub/repairs/{name}"
        if isinstance(answer, Exception):
            http.post(url, exc=answer)
        elif isinstance(answer, tuple):
            http.post(url, status=answer[0], json=answer[1])
        else:
            http.post(url, json=answer)


def _sent(http, name: str) -> list[dict]:
    """What the hub sent to Hey Auri's hub path, each time."""
    return [json.loads(data) for method, url, data, _headers in http.mock_calls
            if method.lower() == "post" and str(url) == f"{API}/hub/repairs/{name}"]


async def _send(hass: HomeAssistant, fixing, item, ws, message_id: int = 1, *, skip=(), uploads=None) -> dict:
    _answer(fixing.http, start={"request_id": REQUEST_ID, "uploads": uploads or []},
            confirm={"request": _request(item.id)})
    answer, _ = await _ws(ws, message_id, type=f"{WS}/fix", item_ids=[item.id], skip=list(skip), contact=CONTACT, address=ADDRESS)
    await hass.async_block_till_done()
    return answer


async def test_fix_for_me_sends_the_problem_and_its_photos_but_not_who_reported_it(hass: HomeAssistant, fixing, hass_ws_client) -> None:
    item = fixing.issues.items.add("Water under the sink", "Kitchen", [GUEST_NOTE, "It drips when the tap runs", "Also: Added by the household"])
    first = await fixing.issues.items.async_add_photo(item.id, _jpeg())
    second = await fixing.issues.items.async_add_photo(item.id, _jpeg((60, 120, 200)))
    left_out = await fixing.issues.items.async_add_photo(item.id, _jpeg((10, 10, 10)))
    ws = await hass_ws_client(hass)
    assert (await _ws(ws, 1, type=f"{WS}/subscribe"))[0]["success"]
    shown = (await ws.receive_json())["event"]["items"][0]
    # The confirm screen shows the details that would go: not who reported it, nor when.
    assert shown["details"] == ["It drips when the tap runs"] and shown["repair"] is None

    _answer(fixing.http, start={"request_id": REQUEST_ID, "uploads": [
        {"item_id": item.id, "attachment_id": first.id, "url": f"{UPLOAD}/1", "headers": {"Content-Type": "image/jpeg"}},
        {"item_id": item.id, "attachment_id": second.id, "url": f"{UPLOAD}/2", "headers": {"Content-Type": "image/jpeg"}},
    ]}, confirm={"request": _request(item.id)})
    fixing.http.put(f"{UPLOAD}/1", status=200)
    fixing.http.put(f"{UPLOAD}/2", status=403)  # one doesn't go up: the request still goes, and the page says so
    answer, events = await _ws(ws, 2, type=f"{WS}/fix", item_ids=[item.id], skip=[left_out.id], contact=CONTACT, address=ADDRESS)
    assert answer["success"] and answer["result"] == {"request_id": REQUEST_ID, "sent": 1, "attachments": 2}

    (started,) = _sent(fixing.http, "start")
    sizes = {a.id: fixing.issues.items.file_path(item, a).stat().st_size for a in (first, second)}
    assert started == {"contact": CONTACT, "address": ADDRESS, "items": [{
        "item_id": item.id, "summary": "Water under the sink", "room": "Kitchen", "details": ["It drips when the tap runs"],
        "attachments": [{"id": first.id, "kind": "photo", "bytes": sizes[first.id]},
                        {"id": second.id, "kind": "photo", "bytes": sizes[second.id]}],
    }]}
    assert "B1" not in json.dumps(started) and "guests" not in json.dumps(started)
    put = next(call for call in fixing.http.mock_calls if call[0].lower() == "put" and str(call[1]) == f"{UPLOAD}/1")
    assert put[2] == fixing.issues.items.file_path(item, first).read_bytes() and put[3] == {"Content-Type": "image/jpeg"}
    assert _sent(fixing.http, "confirm") == [{"request_id": REQUEST_ID}]

    # The item shows its repair at once; nothing is told to the phones about what the owner did.
    assert events[-1]["items"][0]["repair"]["status"] == "pending"
    assert item.repair["request_id"] == REQUEST_ID and not item.done
    assert fixing.notes == [] and fixing.pushed == []
    # The confirm screen starts from these next time.
    defaults, _ = await _ws(ws, 3, type=f"{WS}/repair_defaults")
    assert defaults["result"] == {"contact": CONTACT, "address": ADDRESS}
    # Being fixed: it can't be sent again.
    again, _ = await _ws(ws, 4, type=f"{WS}/fix", item_ids=[item.id], contact=CONTACT, address=ADDRESS)
    assert again["error"] == {"code": "not_sent", "message": "A problem that's fixed, or already being fixed, can't be sent again."}


async def test_statuses_come_back_when_an_answer_says_they_changed(hass: HomeAssistant, fixing, hass_ws_client) -> None:
    item = fixing.issues.items.add("Fan rattles", "Bathroom", ["Added by the household"])
    ws = await hass_ws_client(hass)
    assert (await _send(hass, fixing, item, ws))["success"]

    company = {"name": "Coastal Electric", "phone": "604-555-0142"}
    approved = _request(item.id, {"at": "2026-11-18T18:00:00Z", "status": "approved", "by": "staff"}, status="approved", company=company)
    _answer(fixing.http, conversation={"type": "warm", "account_mode": "auto", "repairs_changed_at": "2026-11-18T18:00:00Z"},
            status={"requests": [approved]})
    await fixing.client.async_check_account()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert item.repair["status"] == "approved" and item.repair["company"] == company
    told = "Fan rattles: Coastal Electric will contact you to quote and book it (604-555-0142)."
    assert fixing.notes == [("Home issues", told)] and fixing.pushed == [{"title": "Home issues", "message": told}]

    # The same moment again: nothing to fetch.
    await fixing.client.async_check_account()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(_sent(fixing.http, "status")) == 1

    # The company says it's done: the item is ticked off, and the household hears it.
    done = _request(item.id, approved["items"][0]["history"][1],
                    {"at": "2026-11-20T19:00:00Z", "status": "resolved", "by": "company", "note": "New fan fitted."},
                    status="resolved", company=company)
    _answer(fixing.http, conversation={"type": "warm", "account_mode": "auto", "repairs_changed_at": "2026-11-20T19:00:00Z"},
            status={"requests": [done]})
    await fixing.client.async_check_account()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert item.done and item.repair["status"] == "resolved"
    assert fixing.notes[-1][1] == "Fan rattles: Coastal Electric says it's fixed. If it isn't, reopen it in Home issues. New fan fitted."

    # The owner reopens it: back with the company, open again, and no notification about what they did themselves.
    reopened = _request(item.id, *done["items"][0]["history"][1:], {"at": "2026-11-21T17:00:00Z", "status": "approved", "by": "owner"},
                        status="approved", company=company)
    _answer(fixing.http, update={"request": reopened})
    answer, _ = await _ws(ws, 5, type=f"{WS}/repair_update", item_id=item.id, action="reopen")
    assert answer["success"]
    assert _sent(fixing.http, "update") == [{"request_id": REQUEST_ID, "item_id": item.id, "action": "reopen"}]
    assert not item.done and item.repair["status"] == "approved" and len(fixing.notes) == 2


async def test_the_page_gets_a_sentence_when_it_cant_be_done(hass: HomeAssistant, fixing, hass_ws_client) -> None:
    item = fixing.issues.items.add("Door sticks", "Hall", ["Added by the household"])
    ws = await hass_ws_client(hass)

    async def fix(message_id: int, **changes) -> dict:
        message = {"item_ids": [item.id], "contact": CONTACT, "address": ADDRESS, **changes}
        answer, _ = await _ws(ws, message_id, type=f"{WS}/fix", **message)
        assert not answer["success"]
        return answer["error"]

    assert (await fix(1, address=" "))["message"] == "Your name, a phone or email, and the address are needed."
    assert (await fix(2, contact={"name": "Sam"}))["code"] == "invalid_format"  # a phone or an email is needed
    _answer(fixing.http, start=(404, {}))
    assert (await fix(3))["message"] == "Fix for me isn't available from Hey Auri yet."
    _answer(fixing.http, start=(429, {"error": "rate_limited"}))
    assert (await fix(4))["message"] == "Too many repair requests for now: try again later."
    _answer(fixing.http, start=(400, {"error": "bad_request", "message": "address is required: where the repair is."}))
    assert (await fix(5))["message"] == "address is required: where the repair is."
    _answer(fixing.http, start=aiohttp.ClientConnectionError("down"))
    assert (await fix(6))["message"] == "Hey Auri can't be reached right now."
    fixing.connected["client"] = None
    assert (await fix(7))["message"] == "Hey Auri isn't connected yet: try again in a moment."
    assert (await fix(8, item_ids=["nope"]))["message"] == "Pick the problems to fix."
    assert item.repair is None

    refused, _ = await _ws(ws, 9, type=f"{WS}/repair_update", item_id=item.id, action="cancel")
    assert refused["error"] == {"code": "not_changed", "message": "That problem hasn't been sent to be fixed."}

    # Hey Auri says no (booked already): its own words reach the page.
    fixing.connected["client"] = fixing.client
    assert (await _send(hass, fixing, item, ws, 10))["success"]
    _answer(fixing.http, update=(409, {"error": "not_now", "message": "An item that's scheduled can't be cancel now."}))
    refused, _ = await _ws(ws, 11, type=f"{WS}/repair_update", item_id=item.id, action="cancel")
    assert refused["error"]["message"] == "An item that's scheduled can't be cancel now."


async def test_only_administrators_send_or_change_repairs(
    hass: HomeAssistant, fixing, hass_ws_client, hass_read_only_access_token
) -> None:
    item = fixing.issues.items.add("Door sticks", "Hall", ["Added by the household"])
    other = await hass_ws_client(hass, hass_read_only_access_token)
    for message_id, message in enumerate([
        {"type": f"{WS}/repair_defaults"},
        {"type": f"{WS}/fix", "item_ids": [item.id], "contact": CONTACT, "address": ADDRESS},
        {"type": f"{WS}/repair_update", "item_id": item.id, "action": "resolved"},
    ], 1):
        answer, _ = await _ws(other, message_id, **message)
        assert answer["error"]["code"] == "unauthorized"
    assert _sent(fixing.http, "start") == []


async def test_what_the_phones_say_about_each_change(hass: HomeAssistant, fixing) -> None:
    company = {"name": "Coastal Electric", "phone": ""}
    history = [{"status": "scheduled", "by": "company", "note": "Bring the ladder in."}]
    assert change_text("Fan rattles", {"status": "approved", "company": company, "history": []}) == (
        "Fan rattles: Coastal Electric will contact you to quote and book it.")
    # In the home's time (America/Phoenix here, UTC-7).
    assert change_text("Fan rattles", {"status": "scheduled", "company": company, "scheduled_for": "2026-11-20T17:00:00Z",
                                       "history": history}) == "Fan rattles: Coastal Electric is booked for Fri Nov 20, 10:00 AM. Bring the ladder in."
    assert change_text("Fan rattles", {"status": "cancelled", "history": [{"status": "cancelled", "by": "staff", "note": "No one covers the area."}]}) == (
        "Fan rattles: Hey Auri couldn't arrange this repair. No one covers the area.")
    assert change_text("Fan rattles", {"status": "pending", "history": []}) is None
