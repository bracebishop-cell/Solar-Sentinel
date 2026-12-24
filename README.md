# Solar Sentinel 3.0

Intelligent energy management dashboard for Home Assistant.  
Battery forecasting, live surplus budget, automatic load detection, solar waste estimation, battery health, and off-grid performance — all read-only.

## Features

- Live surplus power budget (30 min / 1 h / 2 h / 4 h / until sunset)
- Automatic detection of sustained extra load with remaining runtime
- Solar waste / curtailment estimate
- Enhanced forecast graph with shading, markers and zoom
- Yesterday’s prediction vs actual
- Battery health & degradation tracking
- Off-grid performance score
- Tomorrow’s energy outlook
- Adaptive prediction that learns household patterns

Everything remains read-only. No notifications, no appliance switching.

## Installation (Marketplace)

1. Go to **Settings → Marketplace**
2. Top-right → **Add from link**
3. Paste: `https://github.com/YOUR-USER/solar-sentinel`
4. Install → complete the config flow
5. Add the card to a dashboard: `type: custom:solar-sentinel`

## Manual installation

Copy `custom_components/solar_sentinel` to `/config/custom_components/`  
Copy `www/solar-sentinel/solar-sentinel.js` to `/config/www/solar-sentinel/`  
Restart Home Assistant, add the integration, then add the JS resource.

## Configuration

Assign your household load, PV, battery SOC, grid import, geyser, and Forecast.Solar entities.  
Set battery capacity, morning target, and charge ceiling.

South Africa / SAST defaults are included.

## Dashboard card resource

After installing the integration, add the Lovelace resource:

1. Settings → Dashboards → ⋮ → Resources → Add resource
2. URL: `/local/community/Solar-Sentinel/custom_components/solar_sentinel/www/solar-sentinel.js`
   (Marketplace path)  
   or  
   `/homeassistant/custom_components/solar_sentinel/www/solar-sentinel.js` if you serve it manually
3. Type: JavaScript Module
4. Hard-refresh the browser

Then use `type: custom:solar-sentinel` in a card.
