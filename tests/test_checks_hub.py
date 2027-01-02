"""Home checks on the hub (checks.py, checks_panel.py; plan auri-home-checks.md, Phase 3, 2026-12-30): the sync with
Hey Auri (what goes, the notices told to the phones, a home without checks sending nothing about itself), the copies
of a checked session's videos with a still and a clip per finding, the owner's decisions (onto Home issues, back to
Hey Auri, waiting when it can't be reached), what passes through (the owner's link, cleaners' links, references, the
testing switch), and the sessions leaving the hub.

Hey Auri (AuriService apis/checks) is played by aioclient_mock, through the real SaaSClient (signed requests).
Uses pytest-homeassistant-custom-component (Linux only: Home Assistant's test harness doesn't run on Windows).
"""
from __future__ import annotations

from datetime import date, time, timedelta
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import aiohttp
import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed  # noqa: E402

from homeassistant.core import HomeAssistant, ServiceCall  # noqa: E402
from homeassistant.helpers import area_registry as ar  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.hey_auri_client import checks as checks_module, checks_panel, issues as issues_module, issues_panel  # noqa: E402
from custom_components.hey_auri_client.bookings.calendar import Booking  # noqa: E402
from custom_components.hey_auri_client.bookings.schedule import stay_for  # noqa: E402
from custom_components.hey_auri_client.checks import AuriChecks, notice_text  # noqa: E402
from custom_components.hey_auri_client.const import (  # noqa: E402
    CONF_CHECK_IN,
    CONF_CHECK_OUT,
    CONF_CLIENT_ID,
    CONF_SHARED_SECRET,
    DOMAIN,
    RUNTIME_CHECKS,
    RUNTIME_ISSUES,
)
from custom_components.hey_auri_client.issue_repairs import shared_details  # noqa: E402
from custom_components.hey_auri_client.issues import AuriIssues  # noqa: E402
from custom_components.hey_auri_client.saas_client import SaaSClient  # noqa: E402

NOW = "2026-12-30T10:00:00-07:00"  # America/Phoenix (no daylight saving time): 17:00 UTC
WS = "hey_auri_client/checks"
API = "https://api.example"
MEDIA = "https://media.example/sessions/cli"
SID = "s20261230dana"
NEEDS_FFMPEG = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg, as Home Assistant has")


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
async def checking(hass: HomeAssistant, freezer, tmp_path, monkeypatch, aioclient_mock):
    hass.config.config_dir = str(tmp_path)
    hass.config.media_dirs = {"local": str(tmp_path / "media")}
    (tmp_path / ".storage").mkdir()
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("America/Phoenix")
    await async_setup_component(hass, "homeassistant", {})
    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "websocket_api", {})
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_CLIENT_ID: "client", CONF_SHARED_SECRET: "secret"},
                            options={CONF_CHECK_IN: "2026-12-31 15:00:00", CONF_CHECK_OUT: "2027-01-02 11:00:00"})
    entry.add_to_hass(hass)
    client = SaaSClient(hass, endpoint=API, timeout=5, client_id="c", shared_secret="s")
    issues = AuriIssues(hass, entry, client=lambda: client)
    booked: list = []
    checks = AuriChecks(hass, entry, issues=issues, client=lambda: client, stays=lambda: list(booked))
    runtime = hass.data.setdefault(DOMAIN, {}).setdefault("runtime", {})
    runtime[RUNTIME_ISSUES] = issues
    runtime[RUNTIME_CHECKS] = checks
    await issues.items.async_load()
    await issues.repairs.async_load()
    issues_panel.async_register(hass)
    checks_panel.async_register(hass)
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(
        issues_module.persistent_notification, "async_create", lambda _hass, message, title=None, **_: notes.append((title, message))
    )
    pushed: list[dict] = []

    async def host_notify(call: ServiceCall) -> None:
        pushed.append(dict(call.data))

    hass.services.async_register("notify", "notify", host_notify)
    yield SimpleNamespace(checks=checks, issues=issues, items=issues.items, http=aioclient_mock, notes=notes, pushed=pushed,
                          freezer=freezer, booked=booked, tmp_path=tmp_path, entry=entry)
    checks.async_stop()
    issues.async_stop()


async def _ws(client, message_id: int, **message) -> tuple[dict, list[dict]]:
    """A command's answer, and the subscription's events that came first."""
    await client.send_json({"id": message_id, **message})
    events: list[dict] = []
    while True:
        answer = await client.receive_json()
        if answer["id"] == message_id and answer["type"] == "result":
            return answer, events
        events.append(answer["event"])


def _answer(http, **paths) -> None:
    """Hey Auri's next answers, by its hub action (sync, media, review, link_create...): a JSON body, an (HTTP status,
    JSON body) pair, or an exception. Forgets the earlier answers and calls."""
    http.clear_requests()
    for name, answer in paths.items():
        url = f"{API}/hub/checks/{name.replace('_', '-')}"
        if isinstance(answer, Exception):
            http.post(url, exc=answer)
        elif isinstance(answer, tuple):
            http.post(url, status=answer[0], json=answer[1])
        else:
            http.post(url, json=answer)


def _sent(http, name: str) -> list[dict]:
    """What the hub sent to Hey Auri's hub action, each time."""
    return [json.loads(data) for method, url, data, _headers in http.mock_calls
            if method.lower() == "post" and str(url) == f"{API}/hub/checks/{name.replace('_', '-')}"]


def _findings() -> list[dict]:
    return [
        {"id": "f1", "group": 1, "room": "Kitchen", "kind": "stain", "object": "stain on the counter",
         "description": "A dark stain by the sink.", "confidence": "high", "time": "0:03", "video": 2,
         "box": [100, 120, 400, 360], "status": "open", "decision": None, "source": "check"},
        {"id": "f2", "group": 1, "room": "Living room", "kind": "missing", "object": "blue vase",
         "description": "The vase on the bookshelf is gone.", "confidence": "medium", "time": "0:07", "video": 1,
         "box": None, "status": "open", "decision": None, "source": "check"},
        {"id": "f3", "room": "Kitchen", "kind": "reported", "object": "Dishwasher leaks", "description": "Dishwasher leaks",
         "confidence": "high", "status": "open", "source": "said"},
    ]


def _session(*, groups: bool = True, **extra) -> dict:
    """A session as Hey Auri's sync sends it (AuriService check_service.review_view)."""
    layout = [{"room": "Kitchen", "start": 0.0, "end": 5.0}, {"room": "Living room", "start": 5.0, "end": 10.0}]
    session = {
        "session_id": SID, "kind": "check", "state": "followup", "who": "Dana", "role": "cleaner",
        "created_at": "2026-12-30T16:00:00Z", "done_at": None, "updated_at": "2026-12-30T16:30:00Z",
        "rooms": ["Kitchen", "Living room"], "findings": _findings(),
        "requests": [{"id": "r1", "ask": "A closer photo of the counter by the sink", "why": "", "room": "Kitchen",
                      "finding": "f1", "status": "answered"}],
        "known_again": [],
        "groups": [{"index": 1, "rooms": ["Kitchen", "Living room"], "layout_today": layout, "layout_reference": layout,
                    "error": None}] if groups else [],
        "uploads": [{"id": "u1", "kind": "clip", "room": "Kitchen", "state": "ready", "seconds": 5, "quick": []},
                    {"id": "u3", "kind": "photo", "room": "Kitchen", "state": "answered", "request_id": "r1"}] if groups else [],
        "missed": [], "astra_calls": 2, "cad": 0.61, "kept": False, "error": None,
    }
    session.update(extra)
    return session


def _sync(*, sessions=(), notices=(), enabled: bool = True, now: str = "2026-12-30T17:00:00Z") -> dict:
    return {"now": now, "enabled": enabled, "notices": list(notices), "sessions": list(sessions), "sessions_left": 14,
            "cad_left": 19.39, "keep_for_testing": False}


def _video(path: Path, seconds: int = 10) -> bytes:
    """A plain grey 1280x720 video with sound, as Hey Auri's joined videos are (so a drawn box stands out)."""
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:size=1280x720:rate=10", "-f", "lavfi",
         "-i", "sine=frequency=440", "-t", str(seconds), "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
         "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )
    return path.read_bytes()


def _jpeg() -> bytes:
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    out = io.BytesIO()
    Image.new("RGB", (1536, 1152), (40, 90, 160)).save(out, "JPEG")
    return out.getvalue()


async def _enabled(checking) -> None:
    """The home has checks (a sync said so)."""
    _answer(checking.http, sync=_sync())
    await checking.checks.async_sync()


# ── the sync ─────────────────────────────────────────────────────────────────


async def test_the_sync_sends_the_stays_issues_and_rooms_and_tells_the_phones(hass: HomeAssistant, checking) -> None:
    tz = dt_util.get_default_time_zone()
    checking.booked.extend([
        stay_for(Booking("B2", date(2027, 1, 5), date(2027, 1, 8)), check_in_time=time(15), check_out_time=time(11), tz=tz),
        stay_for(Booking("B0", date(2026, 12, 20), date(2026, 12, 23)), check_in_time=time(15), check_out_time=time(11), tz=tz),
    ])
    fan = checking.items.add("Bathroom fan is loud", "Bathroom", ["Added by the household"])
    fixed = checking.items.add("Loose door handle", "Hall", ["Added by the household"])
    checking.items.update(fixed.id, done=True)
    areas = ar.async_get(hass)
    areas.async_create("Living room")
    areas.async_create("Kitchen")

    # The first sync only asks whether the home has checks; told it has, the hub sends what Hey Auri needs at once.
    await _enabled(checking)
    first, second = _sent(checking.http, "sync")
    assert first == {"since": ""}
    assert second == {
        "stays": [{"check_in": "2026-12-31T15:00:00-07:00", "check_out": "2027-01-02T11:00:00-07:00"},
                  {"check_in": "2027-01-05T15:00:00-07:00", "check_out": "2027-01-08T11:00:00-07:00"}],
        "utc_offset_minutes": -420,
        "open_issues": [{"id": fan.id, "summary": "Bathroom fan is loud", "room": "Bathroom"}],
        "rooms": ["Kitchen", "Living room"],
        "since": "2026-12-30T16:59:00Z",  # Hey Auri's "now", a minute back: its times are to the second
    }
    assert checking.checks.status == {"enabled": True, "sessions_left": 14, "cad_left": 19.39, "keep_for_testing": False,
                                      "synced_at": checking.checks.status["synced_at"], "error": None, "error_code": None}

    notices = [
        {"event": "session_started", "at": "2026-12-30T16:00:00Z", "session_id": SID, "who": "Dana", "role": "cleaner", "kind": "check"},
        {"event": "session_started", "at": "2026-12-30T16:05:00Z", "session_id": "s-own", "who": "", "role": "owner", "kind": "check"},
        {"event": "findings_ready", "at": "2026-12-30T16:30:00Z", "session_id": SID, "who": "Dana", "findings": 2, "failed": False},
        {"event": "new_device", "at": "2026-12-30T16:40:00Z", "link_id": "l1", "name": "Dana"},
        {"event": "reference_saved", "at": "2026-12-30T16:50:00Z", "session_id": "s-ref", "rooms": ["Kitchen"]},
        {"event": "session_done", "at": "2026-12-30T16:55:00Z", "session_id": SID, "who": "Dana"},
        {"event": "session_started", "at": "2026-12-27T16:00:00Z", "session_id": "s-old", "who": "Sam", "role": "cleaner"},
    ]
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False)], notices=notices))
    await checking.checks.async_sync()
    told = [
        "Dana started a home check.",
        "Dana's home check found 2 things to review: stain on the counter (Kitchen), blue vase (Living room).",
        "Dana's home check link was opened on another phone, and refused. If it was Dana, allow the new phone in Home "
        "issues, Checks, Cleaners.",
        "The reference is saved for Kitchen.",
    ]
    # The owner's own start, the end of a session and a three-day-old notice (a hub that was off) aren't pushed.
    assert checking.pushed == [{"title": "Home checks", "message": text} for text in told]
    assert [title for title, _ in checking.notes] == ["Home checks"] * 4
    assert list(checking.checks.sessions) == [SID]


async def test_a_home_without_checks_only_asks_whether_it_has_them(hass: HomeAssistant, checking) -> None:
    checking.items.add("Bathroom fan is loud", "Bathroom", ["Added by the household"])
    _answer(checking.http, sync=_sync(enabled=False))
    await checking.checks.async_sync()
    assert _sent(checking.http, "sync") == [{"since": ""}]
    assert checking.checks.status["enabled"] is False

    # Asked again only after an hour (the panel opening asks too).
    checking.freezer.tick(timedelta(minutes=30))
    await checking.checks._async_tick()
    assert len(_sent(checking.http, "sync")) == 1
    checking.freezer.tick(timedelta(minutes=31))
    await checking.checks._async_tick()
    assert len(_sent(checking.http, "sync")) == 2
    assert all(set(body) == {"since"} for body in _sent(checking.http, "sync"))

    # Hey Auri without home checks yet (no route): said in the panel, asked hourly.
    _answer(checking.http, sync=(404, {"message": "Not Found"}))
    await checking.checks.async_sync()
    assert checking.checks.status["error"] == "Home checks aren't available from Hey Auri yet."
    assert checking.checks.status["enabled"] is False and checking.pushed == []


async def test_a_check_under_way_is_followed_every_minute(hass: HomeAssistant, checking) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False, state="checking", updated_at="2026-12-30T16:58:00Z")]))
    await checking.checks.async_sync()
    checking.freezer.tick(timedelta(seconds=61))
    await checking.checks._async_tick()
    assert len(_sent(checking.http, "sync")) == 2
    # Done: back to every five minutes.
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False)]))
    await checking.checks.async_sync()
    checking.freezer.tick(timedelta(seconds=61))
    await checking.checks._async_tick()
    assert len(_sent(checking.http, "sync")) == 1
    checking.freezer.tick(timedelta(minutes=4))
    await checking.checks._async_tick()
    assert len(_sent(checking.http, "sync")) == 2


# ── the copies ───────────────────────────────────────────────────────────────


@NEEDS_FFMPEG
async def test_a_checked_session_is_copied_with_a_still_and_a_clip_for_each_finding(
    hass: HomeAssistant, checking, hass_client_no_auth, hass_ws_client
) -> None:
    from PIL import Image  # noqa: PLC0415

    await _enabled(checking)
    today = _video(checking.tmp_path / "today.mp4")
    reference = _video(checking.tmp_path / "reference.mp4")
    photo = _jpeg()
    _answer(checking.http, sync=_sync(sessions=[_session()]), media={
        "files": [{"upload_id": "u1", "kind": "clip", "room": "Kitchen", "url": f"{MEDIA}/u1.mp4"},
                  {"upload_id": "u3", "kind": "photo", "room": "Kitchen", "url": f"{MEDIA}/u3.jpg?X-Amz-Signature=abc"}],
        "joined": [{"index": 1, "today": f"{MEDIA}/group1-today.mp4?X-Amz-Signature=abc",
                    "reference": f"{MEDIA}/group1-reference.mp4?X-Amz-Signature=def"}],
    })
    checking.http.get(f"{MEDIA}/group1-today.mp4?X-Amz-Signature=abc", content=today)
    checking.http.get(f"{MEDIA}/group1-reference.mp4?X-Amz-Signature=def", content=reference)
    checking.http.get(f"{MEDIA}/u3.jpg?X-Amz-Signature=abc", content=photo)
    await checking.checks.async_sync()
    await hass.async_block_till_done(wait_background_tasks=True)

    folder = checking.tmp_path / "media" / "hey_auri" / "checks" / SID
    assert sorted(p.name for p in folder.iterdir()) == [
        "f1.jpg", "f1.mp4", "f2.jpg", "f2.mp4", "group1-reference.mp4", "group1-today.mp4", "photo-u3.jpg"]
    assert (folder / "group1-today.mp4").read_bytes() == today  # the clips themselves aren't copied: the joined video has them
    assert _sent(checking.http, "media") == [{"session_id": SID}]
    # The still is the finding's frame with its box drawn in red; the said finding (no moment) has none.
    still = Image.open(folder / "f1.jpg").convert("RGB")
    assert still.size == (1280, 720)
    red, inside = still.getpixel((102, 240)), still.getpixel((250, 240))
    assert red[0] > 180 and red[1] < 90 and red[2] < 90 and abs(inside[0] - inside[1]) < 20
    local = checking.checks.local[SID]
    assert set(local["finding_media"]) == {"f1", "f2"} and local["copy"]["state"] == "done"

    ws = await hass_ws_client(hass)
    answer, _ = await _ws(ws, 1, type=f"{WS}/subscribe")
    assert answer["success"]
    shown = (await ws.receive_json())["event"]["sessions"][0]
    f1, f2, f3 = shown["findings"]
    assert f1["still"].startswith("/api/hey_auri_client/check_media/") and f1["clip"] and f2["still"] and f3["still"] is None
    assert shown["to_review"] == 3 and shown["title"] == "Dana's home check"
    assert shown["requests"][0]["photos"] and shown["groups"][0]["today"] and shown["groups"][0]["reference"]
    web = await hass_client_no_auth()
    response = await web.get(f1["still"])
    assert response.status == 200 and response.headers["Content-Type"] == "image/jpeg"
    assert (await web.get(f1["clip"])).status == 200
    assert (await web.get("/api/hey_auri_client/check_media/not-a-key-at-all-xxxx")).status == 404

    # Nothing new: the next sync copies nothing more.
    _answer(checking.http, sync=_sync(sessions=[_session()]))
    await checking.checks.async_sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _sent(checking.http, "media") == []

    # "New item": the still and the clip go on it (copies: the session keeps its own).
    _answer(checking.http, review={"ok": True})
    answer, _ = await _ws(ws, 2, type=f"{WS}/review", session_id=SID, finding_id="f1", decision="new")
    assert answer["success"]
    await hass.async_block_till_done(wait_background_tasks=True)
    item = checking.items.get(answer["result"]["item_id"])
    assert (item.summary, item.room) == ("Stain on the counter", "Kitchen")
    assert item.notes == ["Found in the home check on Dec 30, by Dana", "A dark stain by the sink."]
    assert [(a.kind, a.source, a.state) for a in item.attachments] == [("photo", "walkthrough", "ready"), ("video", "walkthrough", "ready")]
    assert (folder / "f1.mp4").is_file()
    assert _sent(checking.http, "review") == [{"session_id": SID, "finding_id": "f1", "decision": "new"}]
    # Fix for me sends the problem, not who found it.
    assert shared_details(item.notes) == ["A dark stain by the sink."]


async def test_videos_hey_auri_no_longer_has_are_not_asked_for(hass: HomeAssistant, checking) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(created_at="2026-12-20T16:00:00Z")]))
    await checking.checks.async_sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _sent(checking.http, "media") == []
    assert checking.checks.local[SID]["copy"]["state"] == "expired"


async def test_a_check_becomes_a_reference_only_while_hey_auri_has_its_videos(
        hass: HomeAssistant, checking, hass_ws_client) -> None:
    own = {"groups": False, "role": "owner", "who": ""}
    _answer(checking.http, sync=_sync(sessions=[_session(**own), _session(session_id="s-kept", kept=True, **own)]))
    await checking.checks.async_sync()
    until = {s["session_id"]: s["cloud_until"] for s in checking.checks.payload()["sessions"]}
    assert until == {SID: "2027-01-06T16:00:00+00:00", "s-kept": "2027-01-06T16:00:00+00:00"}  # the home doesn't keep
    _answer(checking.http, sync={**_sync(), "keep_for_testing": True})
    await checking.checks.async_sync()
    until = {s["session_id"]: s["cloud_until"] for s in checking.checks.payload()["sessions"]}
    assert until == {SID: "2027-01-06T16:00:00+00:00", "s-kept": "2027-12-30T16:00:00+00:00"}  # a year while it keeps

    # Hey Auri's refusal, when the videos are gone anyway, reaches the panel in its words.
    gone = "This check's videos are no longer in Hey Auri's cloud, so it can't become the reference now."
    _answer(checking.http, reference_set=(410, {"error": "videos_gone", "message": gone}))
    ws = await hass_ws_client(hass)
    answer, _ = await _ws(ws, 1, type=f"{WS}/reference_set", session_id=SID, room="Kitchen")
    assert answer["error"] == {"code": "videos_gone", "message": gone}


async def test_a_requests_video_is_copied_and_shown_under_the_request_and_its_finding(
    hass: HomeAssistant, checking, hass_client_no_auth, hass_ws_client
) -> None:
    await _enabled(checking)
    findings = _findings()
    findings[2].update(status="confirmed", video_id="u4", verdict_reason="The video shows it dripping.")
    session = _session(
        groups=False, findings=findings,
        requests=[{"id": "r1", "ask": "Film the dishwasher door while it runs", "why": "", "room": "Kitchen", "finding": "f3",
                   "status": "answered", "video_id": "u4"}],
        uploads=[{"id": "u2", "kind": "clip", "room": "Kitchen", "state": "ready", "seconds": 30, "quick": []},
                 {"id": "u4", "kind": "clip", "room": "Kitchen", "state": "answered", "seconds": 42, "quick": [],
                  "request_id": "r1"}])
    _answer(checking.http, sync=_sync(sessions=[session]), media={
        "files": [{"upload_id": "u2", "kind": "clip", "room": "Kitchen", "url": f"{MEDIA}/u2.cut.mp4"},
                  {"upload_id": "u4", "kind": "clip", "room": "Kitchen", "url": f"{MEDIA}/u4.cut.mp4?X-Amz-Signature=abc"}],
        "joined": []})
    checking.http.get(f"{MEDIA}/u4.cut.mp4?X-Amz-Signature=abc", content=b"the request's video")
    await checking.checks.async_sync()
    await hass.async_block_till_done(wait_background_tasks=True)

    folder = checking.tmp_path / "media" / "hey_auri" / "checks" / SID
    assert sorted(p.name for p in folder.iterdir()) == ["video-u4.mp4"]  # a room's own clip isn't copied
    assert (folder / "video-u4.mp4").read_bytes() == b"the request's video"
    ws = await hass_ws_client(hass)
    answer, _ = await _ws(ws, 1, type=f"{WS}/subscribe")
    assert answer["success"]
    shown = (await ws.receive_json())["event"]["sessions"][0]
    video = shown["requests"][0]["video"]
    assert video.startswith("/api/hey_auri_client/check_media/") and shown["requests"][0]["photos"] == []
    assert shown["findings"][2]["closer_video"] == video and shown["findings"][0]["closer_video"] is None
    response = await (await hass_client_no_auth()).get(video)
    assert response.status == 200 and await response.read() == b"the request's video"

    # Copied once: the next sync asks for nothing more.
    _answer(checking.http, sync=_sync(sessions=[session]))
    await checking.checks.async_sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _sent(checking.http, "media") == []


async def test_a_copy_that_fails_is_tried_three_times(hass: HomeAssistant, checking) -> None:
    await _enabled(checking)
    for _ in range(4):
        _answer(checking.http, sync=_sync(sessions=[_session()]), media=(500, {"error": "internal", "message": "Try again."}))
        await checking.checks.async_sync()
        await hass.async_block_till_done(wait_background_tasks=True)
    copy = checking.checks.local[SID]["copy"]
    assert copy["state"] == "failed" and copy["tries"] == 3 and copy["error"] == "Try again."
    assert _sent(checking.http, "media") == []  # the fourth sync didn't try


# ── the owner's decisions ────────────────────────────────────────────────────


async def test_the_owners_decisions_go_on_home_issues_and_back_to_hey_auri(hass: HomeAssistant, checking, hass_ws_client) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False)]))
    await checking.checks.async_sync()
    leak = checking.items.add("Kitchen counter stain", "Kitchen", ["Added by the household"])
    ws = await hass_ws_client(hass)
    _answer(checking.http, review={"ok": True})

    added, _ = await _ws(ws, 1, type=f"{WS}/review", session_id=SID, finding_id="f1", decision="add", item_id=leak.id)
    assert added["success"] and added["result"] == {"item_id": leak.id}
    assert leak.notes[-1] == "Also: Found in the home check on Dec 30, by Dana: A dark stain by the sink."
    said, _ = await _ws(ws, 2, type=f"{WS}/review", session_id=SID, finding_id="f3", decision="new")
    item = checking.items.get(said["result"]["item_id"])
    assert (item.summary, item.room, item.notes) == ("Dishwasher leaks", "Kitchen", ["Found in the home check on Dec 30, by Dana"])
    assert item.attachments == []  # nothing was filmed of it
    none, _ = await _ws(ws, 3, type=f"{WS}/review", session_id=SID, finding_id="f2", decision="not_an_issue")
    assert none["success"] and none["result"] == {"item_id": None}
    missing, _ = await _ws(ws, 4, type=f"{WS}/review", session_id=SID, finding_id="f2", decision="add", item_id="nope")
    assert missing["error"] == {"code": "no_item", "message": "That item isn't on the list."}
    assert [b["decision"] for b in _sent(checking.http, "review")] == ["add", "new", "not_an_issue"]

    # Put on the list once; "not an issue" can still change.
    again, _ = await _ws(ws, 5, type=f"{WS}/review", session_id=SID, finding_id="f1", decision="new")
    assert again["error"] == {"code": "decided", "message": "This one is on Home issues already."}
    changed, _ = await _ws(ws, 6, type=f"{WS}/review", session_id=SID, finding_id="f2", decision="new")
    assert changed["success"]
    unknown, _ = await _ws(ws, 7, type=f"{WS}/review", session_id=SID, finding_id="f9", decision="new")
    assert unknown["error"]["code"] == "unknown_finding"
    shown = checking.checks.payload()["sessions"][0]
    assert shown["to_review"] == 0
    assert [f["decided"]["decision"] for f in shown["findings"]] == ["add", "new", "new"]

    # The owner's own check says no name.
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False, session_id="s-own", who="", role="owner")]), review={"ok": True})
    await checking.checks.async_sync()
    own, _ = await _ws(ws, 8, type=f"{WS}/review", session_id="s-own", finding_id="f1", decision="new")
    assert checking.items.get(own["result"]["item_id"]).notes[0] == "Found in the home check on Dec 30"
    titles = {s["session_id"]: s["title"] for s in checking.checks.payload()["sessions"]}
    assert titles == {SID: "Dana's home check", "s-own": "Your home check"}


async def test_decisions_wait_when_hey_auri_cant_be_reached(hass: HomeAssistant, checking, hass_ws_client) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False)]))
    await checking.checks.async_sync()
    ws = await hass_ws_client(hass)
    _answer(checking.http, review=aiohttp.ClientError("down"), missed=aiohttp.ClientError("down"))
    answer, _ = await _ws(ws, 1, type=f"{WS}/review", session_id=SID, finding_id="f2", decision="not_an_issue")
    assert answer["success"]  # decided here all the same
    answer, _ = await _ws(ws, 2, type=f"{WS}/missed", session_id=SID, text="The vase in the hall is chipped", room="Hall",
                          add_item=True)
    assert answer["success"]
    item = checking.items.get(answer["result"]["item_id"])
    assert (item.summary, item.room, item.notes) == (
        "The vase in the hall is chipped", "Hall", ["Added by the household after the home check on Dec 30"])
    assert len(checking.checks._outbox) == 2

    # Back: the next sync sends them, in order.
    _answer(checking.http, sync=_sync(), review={"ok": True}, missed={"ok": True})
    await checking.checks.async_sync()
    assert _sent(checking.http, "review") == [{"session_id": SID, "finding_id": "f2", "decision": "not_an_issue"}]
    assert _sent(checking.http, "missed") == [{"session_id": SID, "text": "The vase in the hall is chipped", "room": "Hall"}]
    assert checking.checks._outbox == []
    assert checking.checks.payload()["sessions"][0]["missed"][0]["text"] == "The vase in the hall is chipped"

    # Refused for good (the session expired on Hey Auri's side): not kept to send again.
    _answer(checking.http, review=(404, {"error": "unknown_session", "message": "No such session."}))
    answer, _ = await _ws(ws, 3, type=f"{WS}/review", session_id=SID, finding_id="f3", decision="not_an_issue")
    assert answer["success"] and checking.checks._outbox == []


# ── passed through to Hey Auri ───────────────────────────────────────────────


async def test_links_references_and_the_switch_go_through_to_hey_auri(hass: HomeAssistant, checking, hass_ws_client) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False), _session(groups=False, session_id="s-own", who="", role="owner")]))
    await checking.checks.async_sync()
    ws = await hass_ws_client(hass)
    link = {"link_id": "l1", "name": "Dana", "language": "es", "allow_any_time": False, "bound": False,
            "created_at": "2026-12-30T17:00:00Z", "bound_at": None}
    _answer(checking.http, owner_link={"url": "https://hey-auri.com/c/owner-token", "expires_at": "2026-12-31T05:00:00Z"},
            link_create={"link": link, "url": "https://hey-auri.com/c/dana-token"}, links={"links": [link]},
            link_update={"link": {**link, "bound": False}, "url": "https://hey-auri.com/c/new-token"},
            link_revoke={"revoked": "l1"}, references={"references": [{"room": "Kitchen", "order": 0, "seconds": 48.2}]},
            reference_set={"queued": True}, reference_delete={"deleted": "Kitchen"}, keep_for_testing={"keep_for_testing": True})

    answer, _ = await _ws(ws, 1, type=f"{WS}/owner_link", language="zh-Hans")
    assert answer["result"] == {"url": "https://hey-auri.com/c/owner-token", "expires_at": "2026-12-31T05:00:00Z"}
    assert _sent(checking.http, "owner_link") == [{"language": "zh-Hans"}]
    answer, _ = await _ws(ws, 2, type=f"{WS}/link_create", name="Dana", language="es")
    assert answer["result"]["url"] == "https://hey-auri.com/c/dana-token"
    assert _sent(checking.http, "link_create") == [{"name": "Dana", "language": "es", "allow_any_time": False}]
    assert (await _ws(ws, 3, type=f"{WS}/links"))[0]["result"] == {"links": [link]}
    answer, _ = await _ws(ws, 4, type=f"{WS}/link_update", link_id="l1", rotate=True)
    assert answer["result"]["url"] == "https://hey-auri.com/c/new-token"
    assert _sent(checking.http, "link_update") == [{"link_id": "l1", "rotate": True}]
    assert (await _ws(ws, 5, type=f"{WS}/link_revoke", link_id="l1"))[0]["success"]
    assert (await _ws(ws, 6, type=f"{WS}/references"))[0]["result"]["references"][0]["room"] == "Kitchen"
    # Only the owner's own checks become a reference.
    refused, _ = await _ws(ws, 7, type=f"{WS}/reference_set", session_id=SID, room="Kitchen")
    assert refused["error"]["code"] == "owner_only" and _sent(checking.http, "reference_set") == []
    assert (await _ws(ws, 8, type=f"{WS}/reference_set", session_id="s-own", room="Kitchen"))[0]["success"]
    assert _sent(checking.http, "reference_set") == [{"session_id": "s-own", "room": "Kitchen"}]
    assert (await _ws(ws, 9, type=f"{WS}/reference_delete", room="Kitchen"))[0]["success"]
    answer, _ = await _ws(ws, 10, type=f"{WS}/keep_for_testing", enabled=True)
    assert answer["result"] == {"keep_for_testing": True} and checking.checks.status["keep_for_testing"] is True

    # Hey Auri's refusals come back as the page's sentence.
    _answer(checking.http, link_create=(429, {"error": "too_many_links", "message": "This home has all the cleaner links it can have."}),
            owner_link=(403, {"error": "checks_off", "message": "Home checks aren't available for this home."}),
            links=aiohttp.ClientError("down"))
    answer, _ = await _ws(ws, 11, type=f"{WS}/link_create", name="Sam")
    assert answer["error"] == {"code": "too_many_links", "message": "This home has all the cleaner links it can have."}
    answer, _ = await _ws(ws, 12, type=f"{WS}/owner_link")
    assert answer["error"] == {"code": "checks_off", "message": "Home checks aren't available for this home."}
    answer, _ = await _ws(ws, 13, type=f"{WS}/links")
    assert answer["error"] == {"code": "unreachable", "message": "Hey Auri can't be reached right now."}


async def test_the_commands_are_for_administrators_only(hass: HomeAssistant, checking, hass_ws_client, hass_admin_user) -> None:
    hass_admin_user.groups = []
    ws = await hass_ws_client(hass)
    for number, command in enumerate(("subscribe", "links", "references", "owner_link", "refresh"), 1):
        answer, _ = await _ws(ws, number, type=f"{WS}/{command}")
        assert answer["error"]["code"] == "unauthorized"


# ── leaving the hub ──────────────────────────────────────────────────────────


async def test_old_checks_leave_the_hub_and_deleted_ones_stay_gone(hass: HomeAssistant, checking, hass_ws_client) -> None:
    await _enabled(checking)
    old = _session(groups=False, session_id="s-old", created_at="2026-09-29T16:00:00Z")
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False), old]))
    await checking.checks.async_sync()
    folder = checking.tmp_path / "media" / "hey_auri" / "checks" / "s-old"
    folder.mkdir(parents=True)
    (folder / "group1-today.mp4").write_bytes(b"old")
    await checking.checks._async_tick()
    assert list(checking.checks.sessions) == [SID] and not folder.exists()

    ws = await hass_ws_client(hass)
    assert (await _ws(ws, 1, type=f"{WS}/delete", session_id=SID))[0]["success"]
    assert checking.checks.sessions == {}
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False), old]))
    await checking.checks.async_sync()
    assert checking.checks.sessions == {}


async def test_the_hub_remembers_across_restarts(hass: HomeAssistant, checking) -> None:
    await _enabled(checking)
    _answer(checking.http, sync=_sync(sessions=[_session(groups=False)]), review={"ok": True})
    await checking.checks.async_sync()
    await checking.checks.async_review(SID, "f2", "not_an_issue")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))  # the delayed save
    await hass.async_block_till_done()
    again = AuriChecks(hass, checking.entry, issues=checking.issues, client=lambda: None)
    await again.async_start()
    try:
        assert list(again.sessions) == [SID] and again.status["enabled"] is True
        assert again.local[SID]["decisions"]["f2"]["decision"] == "not_an_issue"
        assert again._since == "2026-12-30T16:59:00Z"
    finally:
        again.async_stop()


# ── words ────────────────────────────────────────────────────────────────────


def test_what_the_phones_say() -> None:
    session = _session()
    assert notice_text({"event": "findings_ready", "who": "Dana", "findings": 0}, session) == "Dana's home check found nothing to review."
    assert notice_text({"event": "findings_ready", "who": "Dana", "findings": 0, "failed": True}, session) == (
        "Dana's home check couldn't be compared with the reference. You can watch it in Home issues, Checks.")
    assert notice_text({"event": "findings_ready", "findings": 5}, {**session, "role": "owner", "who": ""}) == (
        "Your home check found 5 things to review: stain on the counter (Kitchen), blue vase (Living room), and 3 more.")
    assert notice_text({"event": "findings_ready", "who": "Sam", "findings": 1, "failed": True}, None) == (
        "Sam's home check found 1 thing to review. Part of it couldn't be compared.")
    assert notice_text({"event": "session_started", "who": "", "role": "cleaner"}, None) == "Your cleaner started a home check."
    assert notice_text({"event": "reference_saved", "rooms": []}, None) is None
    assert notice_text({"event": "reference_failed", "rooms": ["Kitchen"]}, None) == (
        "The new reference for Kitchen couldn't be saved: that check's videos are no longer in Hey Auri's cloud. Start a "
        "check and choose the reference to film it again.")
    assert notice_text({"event": "reference_failed", "rooms": []}, None) is None
    assert notice_text({"event": "something_new"}, None) is None
    assert checks_module.finding_seconds("1:05") == 65 and checks_module.finding_seconds("42.5") == 42.5
    assert checks_module.finding_seconds("1:75") is None and checks_module.finding_seconds("") is None
    assert checks_module._box([400, 360, 100, 120]) == (100, 120, 300, 240)  # given the wrong way round
    assert checks_module._box([5000, 5000, 6000, 6000]) is None and checks_module._box("x") is None
