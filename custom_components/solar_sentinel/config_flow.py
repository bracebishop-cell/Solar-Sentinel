"""Config and options flow for Solar Sentinel."""

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from . import DOMAIN


class Flow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Solar Sentinel", data={})

    @staticmethod
    def async_get_options_flow(config_entry):
        return OptionsFlowHandler()


class OptionsFlowHandler(OptionsFlow):
    """Handle options for sensor assignment."""

    async def async_step_init(self, user_input=None):
        engine = self.hass.data.get(DOMAIN, {}).get("forecast")
        if not engine:
            return self.async_abort(reason="unavailable")
        errors = {}
        if user_input is not None:
            try:
                await engine.apply_settings(user_input, {}, self.revision)
            except HomeAssistantError:
                errors["base"] = "invalid_mapping"
            else:
                return self.async_create_entry(title="", data=user_input)
        self.revision = engine.data.get("revision", 0)
        schema = vol.Schema(
            {
                vol.Required(k, default=v): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sun" if k == "sun" else "sensor"
                    )
                )
                for k, v in engine.ids.items()
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
