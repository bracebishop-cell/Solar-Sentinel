"""Solar Sentinel. No appliance actions or notifications."""

import shutil
from pathlib import Path
from homeassistant.const import Platform
from homeassistant.helpers.storage import Store
from homeassistant.components.frontend import add_extra_js_url

DOMAIN = "solar_sentinel"
KEY = "solar_sentinel.engine"
PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass, entry):
    # Copy the card JS into www so Lovelace can load it, then register the URL
    src = Path(__file__).parent / "www" / "solar-sentinel.js"
    dest_dir = Path(hass.config.path("www"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "solar-sentinel.js"
    if src.exists():
        shutil.copy2(src, dest)
        add_extra_js_url(hass, "/local/solar-sentinel.js?v=3.0.3")

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass, entry):
    await Store(hass, 1, KEY).async_remove()
