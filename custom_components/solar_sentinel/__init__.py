"""Solar Sentinel. No appliance actions or notifications."""

import json
import logging
import shutil
from pathlib import Path
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store
from homeassistant.components.frontend import add_extra_js_url

_LOGGER = logging.getLogger(__name__)
DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PLATFORMS = [Platform.SENSOR]


def _version():
    """Read version from manifest for cache-busting."""
    try:
        manifest = Path(__file__).parent / "manifest.json"
        return json.loads(manifest.read_text()).get("version", "0")
    except Exception:
        return "0"


async def async_setup_entry(hass, entry):
    """Set up Solar Sentinel and auto-register the dashboard card."""
    src = Path(__file__).parent / "www" / "solar-sentinel.js"
    www = Path(hass.config.path("www"))
    dest = www / "solar-sentinel.js"
    ver = _version()

    def _copy():
        www.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.copy2(src, dest)
            return True
        return False

    try:
        copied = await hass.async_add_executor_job(_copy)
        if copied:
            # Versioned URL so browsers always fetch the new file after an update
            url = f"/local/solar-sentinel.js?v={ver}"
            add_extra_js_url(hass, url)
            _LOGGER.info("Solar Sentinel card registered at %s", url)
        else:
            _LOGGER.warning("Solar Sentinel card JS not found in component")
    except Exception as err:
        _LOGGER.warning("Could not auto-register Solar Sentinel card: %s", err)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
