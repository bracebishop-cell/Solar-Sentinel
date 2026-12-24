"""Solar Sentinel. No appliance actions or notifications."""

from pathlib import Path
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store
from homeassistant.components.frontend import add_extra_js_url

DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass, entry):
    # Auto-register the dashboard card
    js_path = Path(__file__).parent / "www" / "solar-sentinel.js"
    if js_path.exists():
        url = "/homeassistant/custom_components/solar_sentinel/www/solar-sentinel.js?v=3.0.1"
        add_extra_js_url(hass, url)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
