# Solar Sentinel

Battery forecasting and energy insights for Home Assistant. Read-only.

## Features

- Battery forecast graph with morning target
- Surplus budget (30 min / 1 h / 2 h / 4 h / until sunset) based on forecast solar
- Real sensors: Surplus Next Hour, Surplus Until Sunset, Time Until Grid
- `can_run` service to check if a load fits the morning target
- Adaptive base load from recent nights

No notifications, no appliance switching.

## Installation

1. **Settings → Marketplace** → Add from link
2. Paste: `https://github.com/bracebishop-cell/Solar-Sentinel`
3. Install and restart
4. The card registers automatically at `/local/solar-sentinel.js`

Add the card: `type: custom:solar-sentinel`

## Configuration

Assign sensors in the card Settings tab, then Sync:
- Household load, PV power, battery SOC, grid import
- Geyser (optional — forecast continues if unavailable)
- Forecast.Solar remaining and tomorrow

Set battery capacity, morning target, and grid threshold.

## Services

`solar_sentinel.can_run` — check if a load keeps the morning target:
```yaml
service: solar_sentinel.can_run
data:
  watts: 2000
  minutes: 90
```
Result fires on `solar_sentinel_can_run` event.

## Sensors

- `sensor.solar_sentinel` — predicted low (%)
- `sensor.surplus_next_hour` — watts
- `sensor.surplus_until_sunset` — watts
- `sensor.time_until_grid` — minutes
