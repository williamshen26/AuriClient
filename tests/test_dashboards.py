"""The Home and Sticky Notes dashboards the client keeps (dashboards.py, 2026-12-05)."""
from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components import frontend  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.hey_auri_client import dashboards  # noqa: E402

HOME = {"strategy": {"type": "custom:auri-home", "dashboard_path": "auri-home"}}
NOTES = {"strategy": {"type": "custom:auri-home-stick-note", "dashboard_path": "sticky-notes"}}


async def _call(client, message: dict[str, Any]) -> dict[str, Any]:
    await client.send_json_auto_id(message)
    return await client.receive_json()


async def _hand_made(client, url_path: str, title: str, config: dict[str, Any] | None) -> None:
    """A dashboard made as onboarding did: Settings → Dashboards → Add, then its raw configuration."""
    created = await _call(client, {"type": "lovelace/dashboards/create", "url_path": url_path, "title": title,
                                   "icon": "mdi:home", "require_admin": False, "show_in_sidebar": True})
    assert created["success"], created
    if config is not None:
        assert (await _call(client, {"type": "lovelace/config/save", "url_path": url_path, "config": config}))["success"]


def _panel(hass: HomeAssistant, url_path: str):
    return hass.data[frontend.DATA_PANELS].get(url_path)


async def test_a_new_hub_gets_both_dashboards(hass: HomeAssistant, hass_ws_client) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)

    await dashboards.async_setup_dashboards(hass)

    for url_path, title, config in (("auri-home", "Home", HOME), ("sticky-notes", "Sticky Notes", NOTES)):
        panel = _panel(hass, url_path)
        assert panel.component_name == "lovelace" and panel.sidebar_title == title and not panel.require_admin
        assert panel.config == {"mode": "yaml"}
        assert (await _call(client, {"type": "lovelace/config", "url_path": url_path}))["result"] == config
    # Read only: the strategy draws it.
    saved = await _call(client, {"type": "lovelace/config/save", "url_path": "auri-home", "config": {"views": []}})
    assert not saved["success"]
    # The next start finds them there.
    await dashboards.async_setup_dashboards(hass)
    assert _panel(hass, "auri-home").sidebar_title == "Home"


async def test_hand_made_dashboards_are_replaced_at_the_same_address(hass: HomeAssistant, hass_ws_client) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    await _hand_made(client, "auri-home", "Home", HOME)
    await _hand_made(client, "sticky-notes", "Sticky Notes", NOTES)

    await dashboards.async_setup_dashboards(hass)

    # The hand-made ones are deleted (as in Settings → Dashboards); ours are listed there instead, read only.
    listed = {item["url_path"]: item for item in (await _call(client, {"type": "lovelace/dashboards/list"}))["result"]}
    for url_path in ("auri-home", "sticky-notes"):
        assert listed[url_path]["mode"] == "yaml" and "id" not in listed[url_path]
    assert (await _call(client, {"type": "lovelace/config", "url_path": "auri-home"}))["result"] == HOME
    assert (await _call(client, {"type": "lovelace/config", "url_path": "sticky-notes"}))["result"] == NOTES
    assert _panel(hass, "auri-home").config == {"mode": "yaml"}


async def test_a_dashboard_of_the_households_own_is_left_alone(hass: HomeAssistant, hass_ws_client) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    mine = {"views": [{"title": "My notes", "cards": []}]}
    await _hand_made(client, "sticky-notes", "My notes", mine)
    await _hand_made(client, "auri-home", "Home", None)  # made, never filled in

    await dashboards.async_setup_dashboards(hass)

    listed = {item["url_path"]: item for item in (await _call(client, {"type": "lovelace/dashboards/list"}))["result"]}
    assert listed["auri-home"]["mode"] == listed["sticky-notes"]["mode"] == "storage"
    assert (await _call(client, {"type": "lovelace/config", "url_path": "sticky-notes"}))["result"] == mine
    assert _panel(hass, "sticky-notes").sidebar_title == "My notes"


async def test_a_replaced_dashboards_own_settings_are_kept(hass: HomeAssistant, hass_ws_client, hass_storage) -> None:
    assert await async_setup_component(hass, "lovelace", {})
    client = await hass_ws_client(hass)
    tuned = {"strategy": {**HOME["strategy"], "weather_entity": "weather.cabin", "todo_entity": "todo.groceries"}}
    await _hand_made(client, "auri-home", "Home", tuned)

    await dashboards.async_setup_dashboards(hass)

    assert (await _call(client, {"type": "lovelace/config", "url_path": "auri-home"}))["result"] == tuned
    # Kept for the next start, when the hand-made one is gone.
    assert hass_storage["hey_auri_client.dashboards"]["data"]["strategies"]["auri-home"] == tuned["strategy"]
