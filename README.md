# Solar Sentinel

Battery forecasting and energy insights for Home Assistant. Read-only, local-first.

## Features

- Interactive battery forecast graph with a cautious–optimistic scenario band, morning-target and grid-threshold lines, grid-hit marker, and hover/scrub tooltip (time, SOC, range, solar) (backend series + JS fallback)
- **Forecast surplus budget** (30 min / 1 h / 2 h / 3 h / 4 h / until sunset): forecast solar still to come, minus expected home use and battery top-up. Live PV does not limit it
- Forecast-based surplus gauges: **PV Surplus Now** (forecast PV now − load − geyser) and **Spare Solar Next Hour** (same as the 1 h forecast surplus budget)
- Real sensors: PV Surplus Now, Spare Solar Next Hour, Surplus Next Hour, Surplus Until Sunset, Time Until Grid
- Load banner for high load / reduction guidance, Tomorrow Outlook, Night base-load sparkline, and Best Load Windows
- Solar day shape overlay on the Solar view: learned hourly shape against the built-in default
- Learned hourly solar curve (excluding throttled hours when the battery is full)
- `solar_sentinel.can_run` event service
- Adaptive base load from recent nights

No notifications, no appliance switching.

## Installation (HACS)

1. **HACS → Custom repositories** → Add `https://github.com/bracebishop-cell/Solar-Sentinel` as **Integration**
2. Install **Solar Sentinel** and restart Home Assistant
3. **Settings → Devices & services → Add integration → Solar Sentinel**
4. The card registers automatically at `/solar_sentinel_static/solar-sentinel.js?v=3.7.3`

Add the card: `type: custom:solar-sentinel`

## Configuration

Assign sensors in the card Settings tab, then Sync:
- Household load, PV power (or PV1 + PV2 fallback), battery SOC, grid import
- Geyser (optional — forecast and training continue cleanly if unavailable)
- Forecast.Solar (or Solcast) remaining today, tomorrow, and current forecast power

Set battery capacity, morning target, and grid threshold.

## Services

`solar_sentinel.can_run` — fires the result on the `solar_sentinel_can_run` event.

## Sensors

- `sensor.solar_sentinel` — predicted overnight low (%)
- `sensor.pv_surplus_now` — forecast-based surplus now: forecast PV now (from remaining-today, scaled) − load − geyser (W)
- `sensor.spare_solar_next_hour` — forecast-based surplus for the next hour (W), same as Surplus Next Hour
- `sensor.surplus_next_hour` — forecast-based surplus budget, 1 h (W)
- `sensor.surplus_until_sunset` — forecast-based surplus budget, until sunset (W)
- `sensor.time_until_grid` — minutes until grid threshold

## Forecast surplus budget (3.7.2)

For each window (30 min, 1 h, 2 h, 3 h, 4 h, until sunset), clipped at sunset:

1. **Forecast solar**: Forecast.Solar *remaining today* (`sensor.energy_production_today_remaining`) × learned factor × weather adjustment, spread from now to sunset over the learned (or default) solar shape. This is the solar still to come. Remaining-today already excludes earlier hours, so generated energy is not subtracted again. The integration has no PV-energy-today sensor.
2. **Minus expected house load** and planned geyser over the window.
3. **Minus battery top-up**: the solar still needed to charge the battery from its current SOC to the maximum charge (ceiling), including charging losses. For windows shorter than the rest of the day, this is limited to the net solar expected in that window.
4. **Divided by the window length** to give the average W available. Negative results become 0. The result is capped at the inverter limit.

Live PV is shown for information only. It never limits the budget, because the MPPT throttles PV to the load when the battery is full or the load is low. At night, before sunrise and after sunset the budget is 0. If remaining-today is missing or zero during daylight, the budget is estimated from Forecast.Solar power-now instead. If that is missing too, the budget is 0 and `engine.surplus_detail.source` is `unavailable`.

The breakdown is in `sensor.solar_sentinel` → `engine.surplus_detail`.

## Card options

```yaml
type: custom:solar-sentinel
show_horizon: true       # Surplus budget bars (30 min / 1 h / 2 h / 3 h / 4 h / until sunset)
show_load_banner: true   # Power-now / heavy-load banner under the header
show_tomorrow: true      # Tomorrow outlook (hidden if tomorrow's forecast is unavailable)
show_windows: true       # Best windows for heavy loads on the Solar view
horizon_source: card     # kept for compatibility (no-op since 3.7.2): the card shows the engine surplus_table whenever the engine runs
entities: {}             # optional sensor mapping overrides
```

`show_whatif` is accepted but ignored since 3.7.3, because what-if was removed; existing YAML keeps working. `horizon_source` is accepted but ignored since 3.7.2. The card always uses the engine's forecast surplus budget when the engine is running, and only estimates it itself when the engine is unavailable.

Every `show_*` option defaults to `true`; set it to `false` to hide that section. The card has no visual editor, so set these in YAML. Each new section hides itself if the data it needs is missing.
