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
with the key it already had, the same entities and all.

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
        # It has a key already (the satellite refuses the all-zeros one). If Home Assistant gave up on it
        # meanwhile (a reconfigure flow is open), reconnect it with the key it has.
        if _reconfigure_flows(hass, entry):
            await async_reconnect(hass, entry)
        return HAS_KEY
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


def _reconfigure_flows(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """The entry's open reauth or reconfigure flows (Home Assistant's "Reconfigure" notice)."""
    flows = []
    for flow in hass.config_entries.flow.async_progress_by_handler(ESPHOME_DOMAIN):
        context: dict[str, Any] = flow.get("context") or {}
        if context.get("entry_id") == entry.entry_id and context.get("source") in ("reauth", "reconfigure"):
            flows.append(str(flow["flow_id"]))
    return flows


async def async_reconnect(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Close the entry's reconfigure flow, if Home Assistant opened one, and reload the entry: it may have
    stopped reconnecting after the failed handshakes, and a reload connects with the key it already has."""
    for flow_id in _reconfigure_flows(hass, entry):
        try:
            hass.config_entries.flow.async_abort(flow_id)
        except Exception:  # noqa: BLE001 (it finished on its own)
            pass
    await hass.config_entries.async_reload(entry.entry_id)
