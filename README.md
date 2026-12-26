# Solar Sentinel 4.0

A local Home Assistant battery forecast for South Africa. See when to reduce the current load, how much more solar power you can use and how much charge to expect the next morning. Solar Sentinel never operates your geyser, battery or inverter.

## Install or upgrade

1. In HACS, add `https://github.com/bracebishop-cell/Solar-Sentinel` as an **Integration** custom repository. Install Solar Sentinel or update an existing installation. Select the main branch if the tagged release is older than 4.0.
2. Restart Home Assistant. On a first installation add **Solar Sentinel** under **Settings → Devices & services**. Existing installations should keep their config entry.
3. Refresh the dashboard or completely reopen the companion app. Verify **v4.0.2** on the card. The integration adds the card automatically.
4. An administrator can edit **Settings → Change assigned entities** and **Save to HA**. Verify battery capacity, maximum charge, morning target, grid threshold and power limits. Changes affect the forecast on every device.

Add this card to a dashboard tab.

```yaml
type: custom:solar-sentinel
```

The manual installation alternative is to copy the entire `custom_components/solar_sentinel` directory into the Home Assistant config directory under `custom_components`, then restart. Use one installation method.

## Changes from 3.7

- The integration runs the only prediction model. The overview, accuracy page, solar charts, settings preview and load check use that model. A working v4 integration is required. Standalone card-only predictions have been retired.
- Shared HA settings take precedence. Existing settings saved to the engine are retained. Old browser-only edits need to be entered once in HA. YAML `entities` are available as an explicit import via **Change assigned entities → Reset to card → Save to HA**. The integration Options form uses the same assignments. A stale draft from another device cannot overwrite newer settings.
- Missing geyser power or energy never blocks the card. It keeps measured heating progress, accounts for partial cycles and uses recent observations when possible. With no trustworthy heating history or readings, load recommendations are withheld while the graph remains available. Daily heating is an estimate. Nothing changes its schedule.
- The next rising and setting events determine daylight. The Sun state can lag at the horizon. Valid times are cached for up to 36 hours and rolled forward during brief outages. With no valid times the model excludes solar and waits for the integration to recover. If battery level or household load is missing, all tabs stay open. Missing readings show a dash. Any previous graph is labelled historical and load advice returns automatically with a fresh forecast.
- Before sunrise, Solar Sentinel can use the previous evening’s forecast for the current date until the provider updates. A new zero reading is valid. If no estimate is available, the forecast excludes solar.
- The next-hour sensor reports zero if less than an hour remains before sunset. The overview shows a separate until-sunset value for the actual duration. Any extra watts offered must fit the total inverter power, battery top-up and overnight reserve. Set maximum charging power in watts if known. Zero leaves that separate cap disabled.
- The graph shows the current load held, a usual-night scenario, the suggested reduction when needed, and a cautious to optimistic range. Threshold crossing is a prediction. Measured grid imports are shown separately. The curves simulate battery demand without grid support, so the inverter can hold a higher charge after switching to grid.

## Inputs and learning

Battery percentage and total household demand including heating are essential. Power sensors accept W or kW. Forecast and cumulative energy sensors accept Wh or kWh. Solar production can come from a total or a pair of string sensors. Grid import uses a positive import reading or a signed fallback with negative imports. The Sun integration supplies event times. All times use SAST.

The learned base is a floor based on quiet hours over 14 completed nights. The forecast smooths brief spikes and uses hourly demand profiles. Daylight shape learning requires coverage across the day with usable battery readings. The system distinguishes throttled measured output from forecast potential. Without remaining energy it can estimate daylight power from forecast power now. Missing forecasts lower confidence.

The Accuracy tab replaces the old fixed example with live scores. At 22:00 the integration saves forecasts for 04:00, sunrise and the low through noon. It checks results at noon and retains up to 30 completed nights. Gaps, unknown grid status, grid help and uncertain heating limit the usable sample. A detected reduction excludes the held-load estimate from charge scoring. After seven usable nights, adaptive mode can adjust typical overnight demand between 22:00 and 04:00 by up to 150 W. This never discounts the measured continuous-load scenario. Changing assignments or prediction settings starts a new scoring period. A good data quality rating does not guarantee the forecast.

## Dashboard and services

```yaml
type: custom:solar-sentinel
show_horizon: true
show_load_banner: true
show_tomorrow: true
show_windows: true
```

The main forecast sensor publishes the low in percent. Additional sensors expose forecast PV surplus now, spare solar next hour, surplus next hour, surplus until sunset and minutes to the grid threshold. Both next-hour sensors use the same calculation. Solar windows show gross solar above demand before charging. Use the extra-power bars for sustainable loads.

`solar_sentinel.can_run` accepts watts and whole minutes (1–720). It emits `solar_sentinel_can_run` with the decision and optional request ID. A missing, failed or expired forecast returns an unavailable response. Durations beyond the modeled noon are rejected. A positive result depends on estimated conditions and cannot enforce equipment limits.

```yaml
action: solar_sentinel.can_run
data:
  watts: 1200
  minutes: 60
  request_id: test-1
```

`solar_sentinel.configure` is administrator-only. The card supplies the current revision and sends assignments or settings. Unspecified fields are preserved. The preview WebSocket command evaluates a draft without saving it.

## Verification

Run from the repository root with Python 3.12+, Node.js, pytest and Playwright with Chromium installed.

```sh
python -m pytest tests/test_model.py
python tests/adapter_checks.py
node --check custom_components/solar_sentinel/www/solar-sentinel.js
python tests/browser_checks.py
```

The adapter and browser checks use synthetic local states. Verify actual sensor units, sunrise and sunset, shared settings after a restart and the first overnight score on your installation.
