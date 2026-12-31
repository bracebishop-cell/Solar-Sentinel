"""Exercise panel registration, conflicts and reload without a live HA server."""

import asyncio
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch


def test_sidebar_lifecycle():
    async def check():
        frontend = NS(add_extra_js_url=Mock(), async_remove_panel=Mock())
        custom = NS(async_register_panel=AsyncMock())
        ws = NS(
            websocket_command=lambda _: lambda f: f,
            async_response=lambda f: f,
            async_register_command=Mock(),
        )
        modules = {
            "voluptuous": NS(Required=str),
            "homeassistant": NS(),
            "homeassistant.components": NS(
                frontend=frontend, panel_custom=custom, websocket_api=ws
            ),
            "homeassistant.components.frontend": frontend,
            "homeassistant.components.http": NS(StaticPathConfig=Mock()),
            "homeassistant.const": NS(Platform=NS(SENSOR="sensor")),
            "homeassistant.helpers.storage": NS(Store=Mock()),
        }
        with patch.dict(sys.modules, modules):
            api = runpy.run_path(
                str(Path("custom_components/solar_sentinel/__init__.py"))
            )
        setup, unload = api["async_setup_entry"], api["async_unload_entry"]
        entry = object()
        hass = NS(
            data={},
            http=NS(async_register_static_paths=AsyncMock()),
            config_entries=NS(
                async_forward_entry_setups=AsyncMock(),
                async_unload_platforms=AsyncMock(return_value=True),
            ),
        )
        assert await setup(hass, entry)
        url = frontend.add_extra_js_url.call_args.args[1]
        assert url.endswith("?v=" + api["VERSION"])
        custom.async_register_panel.assert_awaited_once_with(
            hass,
            "solar-sentinel",
            "solar-sentinel-panel",
            sidebar_title="Solar Sentinel",
            sidebar_icon="solar-sentinel:sunrise",
            module_url=url,
            embed_iframe=False,
            require_admin=False,
        )
        hass.config_entries.async_unload_platforms.return_value = False
        assert not await unload(hass, entry)
        frontend.async_remove_panel.assert_not_called()
        hass.config_entries.async_unload_platforms.return_value = True
        assert await unload(hass, entry)
        frontend.async_remove_panel.assert_called_once_with(hass, "solar-sentinel")
        assert await setup(hass, entry)
        assert custom.async_register_panel.await_count == 2
        frontend.add_extra_js_url.assert_called_once()
        assert await unload(hass, entry)
        custom.async_register_panel.side_effect = ValueError("URL already registered")
        assert await setup(hass, entry)
        assert await unload(hass, entry)
        assert frontend.async_remove_panel.call_count == 2

    asyncio.run(check())
