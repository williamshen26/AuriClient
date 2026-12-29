"""Give a Hey Auri satellite back the API key Home Assistant already has for it (plan auri-satellite-fleet-firmware).

The fleet firmware has no key built in: a satellite gets its key over the network and keeps it in
flash, through any later firmware. Two moments leave a satellite without one while Home Assistant's
ESPHome entry still has a key:
- its first install of the fleet firmware (its old builds had the key compiled in, never saved);
- a factory reset (it erases Wi-Fi and the key).

Home Assistant's own key provisioning covers only devices it adds without a key, so this sends the
entry's key over the all-zeros Noise channel the satellite accepts while it has none (Home Assistant's
`_async_provision_key_over_noise` does the same for new devices). The satellite accepts it only for
its provisioning window after boot, and restarts to reopen the window while it still has no key.

After a few failed handshakes Home Assistant stops reconnecting and asks to reconfigure. So once the
key is set, a reconfigure flow for the entry is closed and the entry is reloaded: it connects again
with the key it already had, the same entities and all. The satellite drops every connection 100 ms
after saving a key (ESPHome's "Disconnecting all clients to reset PSK"), so the reload waits a few
seconds, and is tried again if Home Assistant still isn't connected a minute later.

A satellite that refuses the all-zeros key has a key. If it refuses Home Assistant's too, the key it has
is stale: one left in its flash from before the fleet firmware (its earlier builds had a key compiled
in, which hid it). Nobody can reach it then; fleet firmware 1.1.2 and later clears such a key by itself
after 10 minutes, and a factory reset clears it at once (STALE_KEY). If it takes Home Assistant's key
but Home Assistant isn't connected, the entry is reloaded.

The key is never logged.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

ESPHOME_DOMAIN = "esphome"
DEFAULT_PORT = 6053
CONNECT_TIMEOUT_SECONDS = 10

# What async_resend_key found
KEY_SET = "key_set"
HAS_KEY = "has_key"
UNREACHABLE = "unreachable"
NO_KEY_IN_ENTRY = "no_key_in_entry"
REFUSED = "refused"
# It refuses Home Assistant's key too: an old key left in its flash
STALE_KEY = "stale_key"

# The satellite drops every connection 100 ms after saving a key: reload after that.
RELOAD_DELAY_SECONDS = 3
# How long Home Assistant gets to connect after a reload, and how many reloads.
CONNECT_WAIT_SECONDS = 60
RELOAD_ATTEMPTS = 3
CONNECT_POLL_SECONDS = 2


async def async_resend_key(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Send the entry's key to its satellite if the satellite has none. Never raises."""
    key = str(entry.data.get("noise_psk") or "")
    host = str(entry.data.get("host") or "")
    if not key or not host:
        return NO_KEY_IN_ENTRY
    try:
        from aioesphomeapi import APIClient, InvalidEncryptionKeyAPIError, ZERO_NOISE_PSK  # pylint: disable=import-outside-toplevel
    except ImportError:  # pragma: no cover (Home Assistant always has it with ESPHome)
        return UNREACHABLE
    client = APIClient(host, int(entry.data.get("port") or DEFAULT_PORT), None, noise_psk=ZERO_NOISE_PSK,
                       client_info="Hey Auri Client")
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_SECONDS):
            await client.connect(login=True)
    except InvalidEncryptionKeyAPIError:
        # It has a key already (the satellite refuses the all-zeros one): Home Assistant's, or a stale one
        return await _async_has_key(hass, entry, host, key)
    except Exception as err:  # noqa: BLE001 (offline, restarting, or its window closed)
        _LOGGER.debug("Couldn't reach %s with the all-zeros key: %s", entry.title, type(err).__name__)
        return UNREACHABLE
    try:
        accepted = await client.noise_encryption_set_key(key.encode("ascii"))
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Couldn't give %s its key back: %s", entry.title, type(err).__name__)
        return REFUSED
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    if not accepted:
        _LOGGER.warning("%s refused its key", entry.title)
        return REFUSED
    _LOGGER.info("Gave %s its key back", entry.title)
    await async_reconnect(hass, entry)
    return KEY_SET


async def _async_has_key(hass: HomeAssistant, entry: ConfigEntry, host: str, key: str) -> str:
    """The satellite has a key: Home Assistant's (reconnect it if it isn't connected), or a stale one."""
    from aioesphomeapi import APIClient, InvalidEncryptionKeyAPIError  # pylint: disable=import-outside-toplevel

    client = APIClient(host, int(entry.data.get("port") or DEFAULT_PORT), None, noise_psk=key, client_info="Hey Auri Client")
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_SECONDS):
            await client.connect(login=True)
    except InvalidEncryptionKeyAPIError:
        _LOGGER.warning(
            "%s has an old API key left in its flash and refuses Home Assistant's: it clears it by itself within "
            "10 minutes on firmware 1.1.2 or later; otherwise factory-reset it and set its Wi-Fi again by Bluetooth",
            entry.title,
        )
        return STALE_KEY
    except Exception as err:  # noqa: BLE001 (it went away meanwhile, or takes one connection at a time)
        _LOGGER.debug("Couldn't reach %s with its key: %s", entry.title, type(err).__name__)
        return HAS_KEY
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    # It takes Home Assistant's key: if Home Assistant gave up on it (a reconfigure flow, or no connection), reload
    if _reconfigure_flows(hass, entry) or connected(entry) is False:
        await async_reconnect(hass, entry)
    return HAS_KEY


def connected(entry: ConfigEntry) -> bool | None:
    """Whether Home Assistant's ESPHome entry is connected to its device (None: can't tell)."""
    available = getattr(getattr(entry, "runtime_data", None), "available", None)
    return available if isinstance(available, bool) else None


def _reconfigure_flows(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """The entry's open reauth or reconfigure flows (Home Assistant's "Reconfigure" notice)."""
    flows = []
    for flow in hass.config_entries.flow.async_progress_by_handler(ESPHOME_DOMAIN):
        context: dict[str, Any] = flow.get("context") or {}
        if context.get("entry_id") == entry.entry_id and context.get("source") in ("reauth", "reconfigure"):
            flows.append(str(flow["flow_id"]))
    return flows


async def async_reconnect(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Close the entry's reconfigure flow, if Home Assistant opened one, and reload the entry: it may have
    stopped reconnecting after the failed handshakes, and a reload connects with the key it already has.

    Waits first (the satellite drops connections just after saving a key), then up to a minute for Home
    Assistant to connect, reloading again if it doesn't. Whether it connected (True when it can't tell)."""
    for flow_id in _reconfigure_flows(hass, entry):
        try:
            hass.config_entries.flow.async_abort(flow_id)
        except Exception:  # noqa: BLE001 (it finished on its own)
            pass
    for attempt in range(1, RELOAD_ATTEMPTS + 1):
        await asyncio.sleep(RELOAD_DELAY_SECONDS)
        await hass.config_entries.async_reload(entry.entry_id)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + CONNECT_WAIT_SECONDS
        while True:
            state = connected(entry)
            if state is not False:
                return True
            if loop.time() >= deadline:
                break
            await asyncio.sleep(CONNECT_POLL_SECONDS)
        _LOGGER.info("Home Assistant isn't connected to %s after reload %s of %s", entry.title, attempt, RELOAD_ATTEMPTS)
    _LOGGER.warning("Home Assistant didn't connect to %s after %s reloads", entry.title, RELOAD_ATTEMPTS)
    return False
