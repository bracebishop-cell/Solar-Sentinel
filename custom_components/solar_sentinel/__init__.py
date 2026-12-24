"""Solar Sentinel. No appliance actions or notifications."""

import json
import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PLATFORMS = [Platform.SENSOR]


def _load_version():
    """Read version once at import time (outside the event loop)."""
    try:
        manifest = Path(__file__).parent / "manifest.json"
        return json.loads(manifest.read_text()).get("version", "0")
    except Exception:
        return "0"


VERSION = _load_version()


@websocket_api.websocket_command({vol.Required("type"): "solar_sentinel/series"})
@websocket_api.async_response
async def _ws_series(hass, connection, msg):
    """Return cached high-resolution forecast series."""
    payload = hass.data.get(DOMAIN, {}).get(
        "series_payload", {"v": 4, "ts": None, "series": None}
    )
    connection.send_result(msg["id"], payload)


async def async_setup_entry(hass, entry):
    """Set up Solar Sentinel and register the card and WebSocket command."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("ws_registered"):
        websocket_api.async_register_command(hass, _ws_series)
        domain_data["ws_registered"] = True

    www_path = Path(__file__).parent / "www"
    if not domain_data.get("static_registered"):
        try:
            await hass.http.async_register_static_paths([
                StaticPathConfig(
                    f"/{DOMAIN}_static",
                    str(www_path),
                    cache_headers=False,
                )
            ])
            url = f"/{DOMAIN}_static/solar-sentinel.js?v={VERSION}"
            add_extra_js_url(hass, url)
            domain_data["static_registered"] = True
            _LOGGER.info("Solar Sentinel card registered at %s", url)
        except Exception as err:
            _LOGGER.warning("Could not register card path: %s", err)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.get(DOMAIN, {}).pop("series_payload", None)
    return ok


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
