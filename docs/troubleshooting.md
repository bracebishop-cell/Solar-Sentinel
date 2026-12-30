# Troubleshooting Solar Sentinel

[Quick start](../README.md#quick-start) · [User guide](guide.md)

| Symptom | Check first |
| --- | --- |
| Solar Sentinel is missing from the sidebar | Confirm v5.1.0 or later is installed. Restart Home Assistant, refresh the app and open `/solar-sentinel`. Check whether your profile hides the sidebar item. If the route fails, check integration logs for an existing panel using that URL. |
| Home Assistant cannot find the custom card | Confirm the integration is loaded under Devices & services. Restart after installation, refresh the browser or fully reopen the app. Check that the YAML uses `custom:solar-sentinel`. |
| The card is waiting for readings | Open **Status**. Verify battery charge in percent and total demand in W or kW. Check that both sensors have numeric states. |
| Battery power appears reversed | Compare a known charging period with your inverter’s sign convention. Check the assigned battery power entity. |
| Forecast energy looks much too large | Check instantaneous power in W or kW and energy in Wh or kWh. Avoid counting both a solar total and its individual strings. |
| The forecast changes after a high load starts | Check live power and the projected low together. The forecast smooths short spikes. Review [morning planning](guide.md#morning-load-planning) for loads before heating. |
| The simulation chart is missing | Check the Monte Carlo mode and sensor availability. **Off** hides the chart. The standard forecast continues when simulations lack required readings. |

## Reporting a problem

Include the integration version shown at the bottom of Settings, Home Assistant version, local time, readings with units and what you expected. For a forecast discrepancy, include the predicted and actual charge at the same time. Remove location, private URLs, credentials and identifying details from screenshots.

[Open a report](https://github.com/bracebishop-cell/Solar-Sentinel/issues/new/choose)
