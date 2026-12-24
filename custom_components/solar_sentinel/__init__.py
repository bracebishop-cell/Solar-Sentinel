"""Solar Sentinel. No appliance actions or notifications."""

import json
import logging
from pathlib import Path
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig

_LOGGER = logging.getLogger(__name__)
DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PLATFORMS = [Platform.SENSOR]


def _version():
    try:
        manifest = Path(__file__).parent / "manifest.json"
        return json.loads(manifest.read_text()).get("version", "0")
    except Exception:
        return "0"


async def async_setup_entry(hass, entry):
    """Set up Solar Sentinel and register the card from the integration folder."""
    ver = _version()
    www_path = Path(__file__).parent / "www"

    # Register static path so the card is served directly from the integration
    try:
        await hass.http.async_register_static_paths([
            StaticPathConfig(
                f"/{DOMAIN}_static",
                str(www_path),
                cache_headers=False,
            )
        ])
        url = f"/{DOMAIN}_static/solar-sentinel.js?v={ver}"
        add_extra_js_url(hass, url)
        _LOGGER.info("Solar Sentinel card registered at %s", url)
    except Exception as err:
        _LOGGER.warning("Could not register card path: %s", err)
        # Fallback: still try the old method
        try:
            add_extra_js_url(hass, f"/local/solar-sentinel.js?v={ver}")
        except Exception:
            pass

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
