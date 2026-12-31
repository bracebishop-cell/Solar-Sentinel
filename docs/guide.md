# Solar Sentinel user guide

[Home](../README.md) · [Installation](#install-or-upgrade) · [Inputs](#inputs-and-learning) · [Forecast settings](#solar-forecast-selection) · [Dashboard and services](#dashboard-and-services)

A local Home Assistant battery forecast for South Africa. See when to reduce the current load, how much more solar power you can use and how much charge to expect the next morning. Solar Sentinel never operates your geyser, battery or inverter.

## Install or upgrade

1. In HACS, add `https://github.com/bracebishop-cell/Solar-Sentinel` as an **Integration** custom repository. Install Solar Sentinel or update an existing installation.
2. Restart Home Assistant. On a first installation add **Solar Sentinel** under **Settings → Devices & services**. Existing installations should keep their config entry.
3. Refresh the browser or reopen the companion app and open **Solar Sentinel** in the sidebar. Verify **v5.1.2** at the bottom of Settings.
4. An administrator can edit **Settings → Change assigned entities** and **Save to HA**. Verify battery capacity, maximum charge, morning target, grid threshold and power limits. Changes affect the forecast on every device.

The integration registers `/solar-sentinel` automatically. On wide screens, the forecast and power flow sit side by side. On phones, the forecast appears first. Use the menu button to open the Home Assistant sidebar. The panel and optional card share the same engine and administrator-managed settings.

To keep a shortcut on another dashboard, add a button with a Navigate action pointing to `/solar-sentinel`. To embed the full card instead, use this YAML.

```yaml
type: custom:solar-sentinel
```

The manual installation alternative is to copy the entire `custom_components/solar_sentinel` directory into the Home Assistant config directory under `custom_components`, then restart. Use one installation method.

## Monte Carlo in Haldex Engine 2.0

An administrator can open **Settings → Monte Carlo**, choose a mode and target, then save to Home Assistant. All dashboards share the choice. No appliance controls are changed.

| Mode | Effect |
| --- | --- |
| Off | Stops simulations and hides their chart and probabilities. Standard load advice continues. |
| Compare only (default) | Runs simulations alongside the standard prediction. The existing cutoff and plan stay unchanged. |
| Use for guidance | Can move the deadline earlier. The minute model verifies the revised plan before displaying it. The standard cutoff remains the upper limit. |

The target defaults to 95%. You can select 70, 80, 90, 95 or 99%. A higher value asks more simulated paths to meet the constraints together. If no tested duration qualifies, the card says so. An immediate reduction may still help. No probability guarantees a particular outcome.

### Reading the chart

The blue band spans the 5th to 95th percentiles at each point for continued demand. Tap or move along the graph for the median. The band is pointwise, so a single path may leave it during the day. The green line shows the separate reduction plan when one is available.

Expand the probability dial to compare continued use with different reduction times. The grid measure estimates staying above the battery switchover threshold through the end of the forecast. Actual grid imports can happen earlier for other reasons. A successful plan stays above that threshold, protects the overnight battery target, respects the inverter limit and allows any pending daily heating to start in time. Reaching maximum charge is a separate statistic. Before sunrise the horizon ends at today's noon. Recheck after sunrise for the afternoon schedule.

### How it runs

Home Assistant runs 1,000 local simulations on a background worker. It refreshes on five-minute boundaries and after significant changes in power, charge or schedule. The standard forecast and the countdown update every minute. Missing key readings or a simulation error keep the standard model in charge. The settings draft, spare-power sensors and can_run service retain their standard calculations.

Paths share the same starting measurements and use the historical solar and household variability available to the integration. Correlated changes persist across adjacent periods. The model samples battery capacity, conversion efficiency and charge-reading uncertainty using bounded assumptions. It estimates equivalent heating time when suitable history exists. These are estimates, not measurements of battery health or thermostat state. The standard plan still allows the full scheduled duration.

### Checking accuracy

Accuracy compares recorded predictions with later readings. The integration issues checks in the first 15 minutes of 09:00, 15:00 and 22:00 SAST. It scores one-hour and sunrise charge, band coverage and overnight threshold outcomes on eligible observations. Interruptions, missing readings, changed demand and grid support can disqualify a comparison. The rolling history covers 60 days and stores summaries in Home Assistant, without retaining individual simulations.

After seven usable days, the model can widen uncertainty up to 1.75 times its initial spread. Readiness requires at least 14 usable days and 14 eligible nights, adequate band coverage, one-hour error no worse than the baseline and a small overnight probability bias. This comparison does not validate every runtime probability. Early estimates are provisional. You can switch modes without losing completed comparisons.

## Morning load planning

The Haldex Engine estimates when to reduce household demand so the geyser can start and the battery can still cover the night. If running a heavy load delays the earliest start, the Solar tab shows when to reduce to avoid that delay. A missed or late start is flagged even if battery charge looks good.

The model uses the supplied schedule in SAST. It does not read changes to automation YAML. It follows the noon check and an upward crossing above 89% before 16:00. It plans for a full 90 minutes by 17:00, so 15:30 is the latest recommended start. Measured energy equal to five minutes at the configured element power counts toward the daily check. The 45-minute manual timer and the automatic schedule remain independent, so the forecast still accounts for another possible automatic start. The forecast is recalculated each minute. Conditions can change.

The engine projects the battery minute by minute. It tests each candidate load duration with the usual hourly household demand after the cutoff. It simulates the scheduled load only when eligible and checks grid use, the morning reserve and the inverter limit. An integer SOC sensor is projected to reach 90% for the above-89 trigger. A battery already high after a missed noon check needs another crossing. The spare power budgets and load checks apply the same start and finish limits.

When an observed automatic run stops while the timer helper remains on, Solar shows **Switched off** and the forecast releases the remaining heating reserve. This does not confirm water temperature. A failed start, conflicting newer power reading or expired timer with the breaker still on still warrants a check.

The breaker and two input booleans are optional read-only assignments. The default 3,000 W element reserves up to 4.5 kWh per full automatic cycle. Switch age estimates time left. Missing helper readings are flagged. A run flag alone cannot prove that water heated. Before sunrise the forecast stops at noon, so recheck the geyser window after sunrise.

Solar Sentinel only reads these entities. It cannot start the geyser, confirm water temperature or guarantee daily heating. Neither supplied automation forces a start on a low-solar day. The existing single-mode schedule can skip its 17:00 trigger if the 90-minute delay is still running.

## Solar forecast selection

Overview shows current demand, the reduction deadline and the battery graph. **Power flow and forecast** stays visible below the graph. Tomorrow’s outlook gives daily energy in kWh and estimated peak power in kW using the hourly production curve and configured panel limit. The three battery lows assume the current load continues with different solar and household demand. Grid times indicate when the battery would reach the configured threshold. Solar shows schedule guidance, energy left today and tomorrow’s full-day estimate in kWh. Accuracy shows the selected method, both error rates and the sample size. Settings holds the manual output adjustment.

In **Accuracy → Solar forecast source**, administrators can choose **Automatic**, **Home Assistant** or **Adaptive** for all devices. Automatic is the default. Home Assistant uses the provider forecast. Adaptive uses the learned correction once there are three suitable days and falls back to Home Assistant until then. Switching keeps completed comparisons. This setting is independent of adaptive household demand.

Solar Sentinel compares the Home Assistant forecast with an adaptive version. The correction uses the median actual-to-forecast ratio from at least three suitable days in the last 14 days. It needs hourly history for solar power, forecast power and battery charge. If these readings are missing, the original forecast is used.

- The integration saves paired estimates before the measured hour. It uses the latest available forecast after sunset for tomorrow and a next-hour forecast saved 10 to 20 minutes ahead. Both use the same solar shape and panel limit.
- On the last 14 completed local days, it checks both against measured hourly solar production. Missing hours and hours that reached within two percentage points of the charge ceiling are excluded. Each day needs at least three usable hours.
- Error is the sum of absolute errors divided by total measured production, shown as a percentage. When both horizons cover an hour, their errors are averaged for that hour. Smaller is better.
- In Automatic mode, Home Assistant is used until five qualifying days have been scored. Adaptive takes over only when its error is lower. Ties, insufficient data and zero total production favour Home Assistant. Comparison history starts when scoring is first enabled. Restarting preserves comparisons. Changing assignments, maximum charge or panel capacity resets them.
- Expected solar output is applied after selection. Leave it at 100% for the unmodified winner. Battery estimates also account for physical limits and short-term measured power. Safety margins and personal settings are excluded from the accuracy comparison.

## Changes from 3.7

- The Haldex Engine runs in Home Assistant. The overview, accuracy page, solar charts, settings preview and load check use that model. The integration must be running. Standalone card-only predictions have been retired.
- Shared HA settings take precedence. Existing settings saved to the engine are retained. Old browser-only edits need to be entered once in HA. YAML `entities` are available as an explicit import via **Change assigned entities → Reset to card → Save to HA**. The integration Options form uses the same assignments. A stale draft from another device cannot overwrite newer settings.
- Missing geyser power or energy never blocks the card. An off breaker and a valid 0 W reading allow unchanged idle readings. During an active timer, an unchanged power reading from that run may be used as an estimate if it fits the household load. A plausible change in cumulative energy takes priority over an older reading. The Solar tab and Status identify the source. It keeps measured heating progress, accounts for partial cycles and uses recent observations when possible. With no trustworthy heating history or readings, load recommendations are withheld while the graph remains available. Daily heating is an estimate. Nothing changes its schedule.
- The next rising and setting events determine daylight. The Sun state can lag at the horizon. Valid times are cached for up to 36 hours and rolled forward during brief outages. With no valid times the model excludes solar and waits for the integration to recover. If battery level or household load is missing, all tabs stay open. Missing readings show a dash. Any previous graph is labelled historical and load advice returns automatically with a fresh forecast.
- Before sunrise, Solar Sentinel can use the previous evening’s forecast for the current date until the provider updates. A new zero reading is valid. If no estimate is available, the forecast excludes solar.
- The next-hour sensor reports zero if less than an hour remains before sunset. The overview shows a separate until-sunset value for the actual duration. Any extra watts offered must fit the total inverter power, battery top-up and overnight reserve. Set maximum charging power in watts if known. Zero leaves that separate cap disabled.
- The graph shows the current load and a reduction plan when needed and feasible. Threshold crossing is a prediction. Measured grid imports are shown separately. The curves simulate battery demand without grid support, so the inverter can hold a higher charge after switching to grid.

## Live power and status

The **Status** button opens checks for the Haldex Engine, input readings, solar prediction, learning, scheduled load and spare power. Learning can continue while the main forecast runs. Waiting or error states suppress live advice until the forecast recovers.

- **Battery power** uses the assigned battery sensor. Negative means charging and positive means discharging. A missing value shows as unavailable. Solar minus household demand is not a battery measurement.
- **Grid voltage** uses the assigned voltage sensor. For 230 V systems, 100–300 V indicates supply and 0–10 V without import indicates an outage. Import is measured separately. A connected grid can supply 0 W.
- Both assignments are optional and editable in Settings. The live display uses a two-minute freshness window. The existing forecast still accepts grid readings up to ten minutes old.

## Inputs and learning

Battery percentage and total household demand including heating are essential. Power sensors accept W or kW. Forecast and cumulative energy sensors accept Wh or kWh. Solar production can come from a total or a pair of string sensors. Grid import uses a positive import reading or a signed fallback with negative imports. The Sun integration supplies event times. All times use SAST.

The learned base is a floor based on quiet hours over 14 completed nights. The forecast smooths brief spikes and uses hourly demand profiles. Daylight shape learning requires coverage across the day with usable battery readings. The system distinguishes throttled measured output from forecast potential. Without remaining energy it can estimate daylight power from forecast power now. Missing forecasts lower confidence.

The Accuracy tab replaces the old fixed example with live scores. At 22:00 the integration saves forecasts for 04:00, sunrise and the low through noon. It checks results at noon and retains up to 30 completed nights. Gaps, unknown grid status, grid help and uncertain heating limit the usable sample. A detected reduction excludes subsequent held-load observations from charge scoring. After seven usable nights, adaptive mode can adjust typical overnight demand between 22:00 and 04:00 by up to 150 W. This never discounts the measured continuous-load scenario. Changing forecast inputs or prediction parameters starts a new scoring period. Display meter changes and source selection preserve completed scores. A good data quality rating does not guarantee the forecast.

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
python -m pytest tests
python tests/adapter_checks.py
node --check custom_components/solar_sentinel/www/solar-sentinel.js
python tests/browser_checks.py
```

The adapter and browser checks use synthetic local states. Verify actual sensor units, sunrise and sunset, shared settings after a restart and the first overnight score on your installation.
