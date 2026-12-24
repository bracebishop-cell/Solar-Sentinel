"""Solar Sentinel. No appliance actions or notifications."""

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


async def async_setup_entry(hass, entry):
    """Set up Solar Sentinel and auto-register the dashboard card."""
    src = Path(__file__).parent / "www" / "solar-sentinel.js"
    www = Path(hass.config.path("www"))
    dest = www / "solar-sentinel.js"

    def _copy():
        www.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.copy2(src, dest)
            return True
        return False

    try:
        copied = await hass.async_add_executor_job(_copy)
        if copied:
            add_extra_js_url(hass, "/local/solar-sentinel.js")
            _LOGGER.info("Solar Sentinel card registered at /local/solar-sentinel.js")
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
