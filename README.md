<div align="center">

<img src="https://raw.githubusercontent.com/bracebishop-cell/Solar-Sentinel/main/custom_components/solar_sentinel/brand/icon@2x.png?v=5.1.2" width="88" height="88" alt="Solar Sentinel icon">

# Solar Sentinel

**Forecast how long your battery will last and when to reduce household demand.**

[![Latest release](https://img.shields.io/github/v/release/bracebishop-cell/Solar-Sentinel?color=e9b531&label=release)](https://github.com/bracebishop-cell/Solar-Sentinel/releases/latest)
[![Home Assistant](https://img.shields.io/badge/Home_Assistant-2026.11%2B-168abb)](https://www.home-assistant.io/)
[![Integration checks](https://github.com/bracebishop-cell/Solar-Sentinel/actions/workflows/release.yml/badge.svg?branch=main)](https://github.com/bracebishop-cell/Solar-Sentinel/actions/workflows/release.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-228666)](LICENSE)

[![Install via Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=bracebishop-cell&repository=Solar-Sentinel&category=integration)
[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=bracebishop-cell&repository=Solar-Sentinel&category=integration)

[Quick start](#quick-start) · [Setup](docs/setup.md) · [Updates](docs/updates.md) · [Troubleshooting](docs/troubleshooting.md) · [Releases](https://github.com/bracebishop-cell/Solar-Sentinel/releases)

</div>

![Solar Sentinel showing a heavy morning load and two battery forecasts, with a recommended reduction by 09:23](https://raw.githubusercontent.com/bracebishop-cell/Solar-Sentinel/main/docs/overview.jpg)

*Dashboard preview with simulated readings. At 09:00 the battery is at 48%. Reducing demand to 761 W by 09:23 brings the projected overnight low to 25.1%. The dashed line marks the grid threshold.*

## Quick start

1. Use the HACS link above or add `https://github.com/bracebishop-cell/Solar-Sentinel` under **HACS → Custom repositories → Integration**.
2. Download **Solar Sentinel**, restart Home Assistant and [add the integration](https://my.home-assistant.io/redirect/config_flow_start/?domain=solar_sentinel). If upgrading, keep your existing entry.
3. Refresh the browser or reopen the companion app. Select **Solar Sentinel** in the Home Assistant sidebar or open `/solar-sentinel`. No dashboard YAML is needed.
4. Open **Settings → Change assigned entities** as an administrator. Start with battery percentage and total household demand including heating. Check solar production, forecast readings, battery capacity, charge limit, grid threshold, morning reserve and inverter limits. Select **Save to HA**.
5. Check the live readings against your inverter before relying on the countdown. Settings are shared across dashboards.

Existing cards still work. To embed an optional card on another dashboard, choose **Add card → Manual** and enter `type: custom:solar-sentinel`.

[Manual installation and upgrades](docs/guide.md#install-or-upgrade) · [Sensor units and learning](docs/guide.md#inputs-and-learning) · [Dashboard options and services](docs/guide.md#dashboard-and-services)

## Plan around your battery

Solar Sentinel runs in Home Assistant and uses South African Standard Time. The Haldex Engine combines live household demand, battery charge and solar forecasts. Your existing automations keep control of your geyser, inverter and other loads.

| Question | Where to look |
| --- | --- |
| How long can I keep the air conditioner running? | **Overview** shows the deadline and suggested demand after reducing load. |
| How much solar energy is left today? | **Solar** compares the remaining forecast with tomorrow’s outlook. |
| How reliable have the predictions been? | **Accuracy** shows past results and lets you review the forecast source. |
| Which reading is missing? | **Status** shows diagnostics. An administrator can correct assignments in **Settings**. |


## Explore forecast uncertainty

Under **Settings → Monte Carlo**, the default **Compare only** mode runs 1,000 local simulations alongside the standard forecast. The blue band shows the middle 90% of simulated charge levels at each point in time.

Choose **Use for guidance** to allow an earlier reduction deadline, or **Off** to stop simulations. The default 95% target describes simulated outcomes. Real conditions can change.

[Read the forecast guide](docs/guide.md#monte-carlo-in-haldex-engine-20) · [Review the checks](docs/guide.md#verification) · [Report an issue](https://github.com/bracebishop-cell/Solar-Sentinel/issues/new/choose)

## Installation and support

For a manual install, open [Releases](https://github.com/bracebishop-cell/Solar-Sentinel/releases) and follow the [installation and rollback guide](docs/updates.md). To register the repository manually, use `https://github.com/bracebishop-cell/Solar-Sentinel` with category **Integration**.

[Add Solar Sentinel to Home Assistant](https://my.home-assistant.io/redirect/config_flow_start/?domain=solar_sentinel) · [Report a problem](https://github.com/bracebishop-cell/Solar-Sentinel/issues/new/choose) · [Development checks](AGENTS.md)

## License

[MIT](LICENSE) covers the original project code. Third-party components retain their own licences.
