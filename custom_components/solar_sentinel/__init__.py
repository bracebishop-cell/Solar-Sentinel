"""Solar Sentinel. No appliance actions or notifications."""

import json
import logging
from pathlib import Path

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)
DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PANEL_PATH = "solar-sentinel"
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
    state = hass.data.get(DOMAIN, {})
    engine = state.get("forecast")
    payload = state.get("series_payload") if engine and engine.active() else None
    payload = payload or {"v": 5, "ts": None, "series": None}
    connection.send_result(msg["id"], payload)


@websocket_api.websocket_command(
    {vol.Required("type"): "solar_sentinel/preview", vol.Required("settings"): dict}
)
@websocket_api.async_response
async def _ws_preview(hass, connection, msg):
    """Evaluate a settings draft against the last accepted minute without saving."""
    from datetime import datetime

    from .model import ZONE, calculate, validate, with_solar_mode
    from .visuals import build_series

    engine = hass.data.get(DOMAIN, {}).get("forecast")
    snapshot = engine.active() if engine else None
    if not snapshot or not connection.user.is_admin:
        connection.send_error(
            msg["id"],
            "unavailable",
            "Administrator access and a current forecast are required",
        )
        return
    ts, x, settings, p = snapshot
    draft = {**settings, **msg["settings"]}
    try:
        validate(engine.ids, draft)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_settings", str(err))
        return

    def preview():
        tr = {}
        profile = with_solar_mode(p, draft)
        if not draft["adaptive"]:
            profile["nightAdjustment"] = 0
        result = calculate(x, draft, profile, trace=tr)
        return dict(
            result=result,
            series=build_series(
                x, draft, profile, datetime.fromtimestamp(ts, ZONE), result, tr
            ),
        )

    connection.send_result(msg["id"], await hass.async_add_executor_job(preview))


async def async_setup_entry(hass, entry):
    """Set up Solar Sentinel and register the card and WebSocket command."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("ws_registered"):
        websocket_api.async_register_command(hass, _ws_series)
        websocket_api.async_register_command(hass, _ws_preview)
        domain_data["ws_registered"] = True

    url = f"/{DOMAIN}_static/solar-sentinel.js?v={VERSION}"
    www_path = Path(__file__).parent / "www"
    if not domain_data.get("static_registered"):
        try:
            await hass.http.async_register_static_paths(
                [
                    StaticPathConfig(
                        f"/{DOMAIN}_static",
                        str(www_path),
                        cache_headers=False,
                    )
                ]
            )
            add_extra_js_url(hass, url)
            domain_data["static_registered"] = True
            _LOGGER.info("Solar Sentinel card registered at %s", url)
        except Exception as err:
            from homeassistant.exceptions import ConfigEntryNotReady

            raise ConfigEntryNotReady(
                "Cannot register Solar Sentinel dashboard"
            ) from err

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if not domain_data.get("panel_registered"):
        try:
            await panel_custom.async_register_panel(
                hass,
                PANEL_PATH,
                "solar-sentinel-panel",
                sidebar_title="Solar Sentinel",
                sidebar_icon="solar-sentinel:sunrise",
                module_url=url,
                embed_iframe=False,
                require_admin=False,
            )
        except Exception:
            # Keep the existing card and forecast available on a route conflict.
            _LOGGER.exception("Cannot add the /solar-sentinel sidebar panel")
        else:
            domain_data["panel_registered"] = True
    return True


async def async_unload_entry(hass, entry):
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        if hass.data.get(DOMAIN, {}).pop("panel_registered", False):
            frontend.async_remove_panel(hass, PANEL_PATH)
        hass.data.get(DOMAIN, {}).pop("series_payload", None)
        hass.data.get(DOMAIN, {}).pop("forecast", None)
    return ok


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
