# Solar Sentinel

Battery forecasting and energy insights for Home Assistant. Read-only, local-first.

## Features

- Battery forecast graph with morning target and cautious/optimistic range (backend series + JS fallback)
- Surplus gauges: live **PV Surplus Now** (uncurtailed forecast PV − load − geyser), **Spare Solar Next Hour**, and **Morning-target budget** (30 min / 1 h / 2 h / 4 h / until sunset)
- Real sensors: PV Surplus Now, Spare Solar Next Hour, Surplus Next Hour, Surplus Until Sunset, Time Until Grid
- Load banner for high load / reduction guidance, Tomorrow Outlook, and Best Load Windows
- Learned hourly solar curve (excluding throttled hours when the battery is full)
- `solar_sentinel.what_if` response service and `solar_sentinel.can_run` event service
- Adaptive base load from recent nights

No notifications, no appliance switching.

## Installation (HACS)

1. **HACS → Custom repositories** → Add `https://github.com/bracebishop-cell/Solar-Sentinel` as **Integration**
2. Install **Solar Sentinel** and restart Home Assistant
3. **Settings → Devices & services → Add integration → Solar Sentinel**
4. The card registers automatically at `/solar_sentinel_static/solar-sentinel.js?v=3.7.0`

Add the card: `type: custom:solar-sentinel`

## Configuration

Assign sensors in the card Settings tab, then Sync:
- Household load, PV power (or PV1 + PV2 fallback), battery SOC, grid import
- Geyser (optional — forecast and training continue cleanly if unavailable)
- Forecast.Solar (or Solcast) remaining today, tomorrow, and current forecast power

Set battery capacity, morning target, and grid threshold.

## Services

`solar_sentinel.what_if` — simulate an extra load and get the response directly:
```yaml
action: solar_sentinel.what_if
data:
  watts: 2000
  minutes: 90
  start_in: 0
response_variable: result
```

`solar_sentinel.can_run` — fires the result on the `solar_sentinel_can_run` event.

## Sensors

- `sensor.solar_sentinel` — predicted overnight low (%)
- `sensor.pv_surplus_now` — live uncurtailed PV surplus (W)
- `sensor.spare_solar_next_hour` — spare solar next hour after battery charging (W)
- `sensor.surplus_next_hour` — morning-target budget, 1 h (W)
- `sensor.surplus_until_sunset` — morning-target budget, until sunset (W)
- `sensor.time_until_grid` — minutes until grid threshold

## Card options

```yaml
type: custom:solar-sentinel
show_horizon: true       # Surplus budget bars (30 min / 1 h / 2 h / 3 h / 4 h / until sunset)
show_load_banner: true   # Power-now / heavy-load banner under the header
show_tomorrow: true      # Tomorrow outlook (hidden if tomorrow's forecast is unavailable)
show_whatif: true        # What-if sliders for an extra load
show_windows: true       # Best windows for heavy loads on the Solar view
horizon_source: card     # card (default): card's own forecast at the expected load; engine: engine surplus_table
entities: {}             # optional sensor mapping overrides
```

Every `show_*` option defaults to `true`; set it to `false` to hide that section. The card has no visual editor, so set these in YAML. Each new section hides itself if the data it needs is missing.
