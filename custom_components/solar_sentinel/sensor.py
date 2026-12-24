"""Home Assistant adapter. Never writes to an input entity."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import DOMAIN, KEY, VERSION
from .model import (
    DEFAULT_IDS,
    DEFAULTS,
    ZONE,
    calculate,
    can_run,
    filtered,
    load_banner,
    night_load_avg,
    recommended_actions,
    scores,
    solar_vs_forecast,
    solar_waste_est,
    surplus_detail,
    time_to_full,
    tomorrow_outlook,
    track,
    train,
    valid,
    validate,
)
from .visuals import (
    best_windows,
    build_series,
    shape_payload,
    surplus_gauges,
    what_if,
)

_LOGGER = logging.getLogger(__name__)


def read_stats(hass, ids, c, now):
    start = (now - timedelta(days=16)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    selected = {ids[k] for k in ("load", "heater", "pv", "forecastPower", "soc")}
    rows = statistics_during_period(
        hass,
        start.astimezone(UTC),
        now.astimezone(UTC),
        selected,
        "hour",
        {"power": "W"},
        {"mean", "min", "max"},
    )
    return train(rows, ids, c, now)


def value(s, unit):
    if not s:
        return None
    try:
        n = float(s.state)
    except (ValueError, TypeError):
        return None
    if not valid(n):
        return None
    u = s.attributes.get("unit_of_measurement")
    if u == unit:
        return n
    if u == "k" + unit and unit in ("Wh", "W"):
        return n * 1000
    return None


def midnight_energy(hass, eid, now):
    day = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    rows = history.get_significant_states(
        hass,
        day,
        day + timedelta(minutes=1),
        [eid],
        include_start_time_state=True,
    )
    arr = rows.get(eid, [])
    return value(arr[0], "Wh") if arr else None


def inputs(hass, ids, now, baseline):
    def get(k):
        return hass.states.get(ids[k])

    def num(k, u="W"):
        return value(get(k), u)

    def fresh(k, m):
        s = get(k)
        return (
            s is not None
            and -120
            <= (
                now - (getattr(s, "last_reported", None) or s.last_updated)
            ).total_seconds()
            <= m * 60
        )

    def must(ok, name):
        if not ok:
            raise ValueError(name)

    def event(k, attr):
        for iso in (
            get(k).state if get(k) else None,
            get("sun").attributes.get(attr) if get("sun") else None,
        ):
            try:
                d = datetime.fromisoformat(iso)
            except (ValueError, TypeError):
                continue
            if d.tzinfo and now < d < now + timedelta(hours=25):
                return d.astimezone(ZONE)
        raise ValueError("Sun events")

    soc = num("soc", "%")
    load = num("load")
    heater = num("heater")
    must(valid(soc) and 0 <= soc <= 100 and fresh("soc", 10), "Battery level")
    must(valid(load) and 0 <= load <= 50000 and fresh("load", 10), "Household load")
    # Geyser is optional — use 0 if unavailable
    if not (valid(heater) and 0 <= heater <= min(15000, load + 500)):
        heater = 0
    rise = event("rise", "next_rising")
    sunset = event("set", "next_setting")
    daytime = sunset < rise
    pv = num("pv")
    if pv is None or pv < 0 or (daytime and pv > 0 and not fresh("pv", 15)):
        vals = [num(k) for k in ("pv1", "pv2")]
        pv = (
            sum(vals)
            if all(
                valid(v) and v >= 0 and (not v or fresh(k, 15))
                for k, v in zip(("pv1", "pv2"), vals)
            )
            else None
        )
    if not daytime and pv is None:
        pv = 0
    must(valid(pv) and 0 <= pv < 50000, "Solar power")
    grid = num("grid")
    sg = num("signedGrid")
    if grid is None and sg is not None:
        grid = max(0, -sg)
    meter = num("energy", "Wh")
    used = (
        meter - baseline
        if valid(baseline) and valid(meter) and 0 <= meter - baseline < 30000
        else None
    )

    def solar(k):
        n = num(k, "Wh")
        return n if valid(n) and 0 <= n < 200000 and fresh(k, 1080) else 0

    def clock(d):
        return d.hour * 60 + d.minute + d.second / 60

    fpow = num("forecastPower")
    if not (valid(fpow) and 0 <= fpow < 50000 and fresh("forecastPower", 120)):
        fpow = None

    return {
        "raw": load - min(load, heater) if heater > 300 else load,
        "soc": soc,
        "pv": pv,
        "fpow": fpow,
        "grid": grid,
        "heater": heater,
        "used": used,
        "minute": now.hour * 60 + now.minute,
        "predawn": not daytime and now.date() == rise.date(),
        "sunrise": clock(rise),
        "sunset": clock(sunset),
        "rem": solar("remaining"),
        "tom": solar("tomorrow"),
    }


def _device_info(entry_id):
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Solar Sentinel",
        manufacturer="Solar Sentinel",
        model="Local Battery Forecast Engine",
        sw_version=VERSION,
    )


async def async_setup_entry(hass, entry, async_add_entities):
    store = Store(hass, 1, KEY)
    data = await store.async_load() or {}
    dev = _device_info(entry.entry_id)
    forecast = Forecast(store, data, dev)
    async_add_entities([
        forecast,
        SurplusSensor(forecast, "next_hour", "Surplus Next Hour", "W", dev),
        SurplusSensor(forecast, "sunset", "Surplus Until Sunset", "W", dev),
        GaugeSensor(
            forecast, "pv_surplus_now", "PV Surplus Now", "solar_sentinel_pv_surplus_now", dev
        ),
        GaugeSensor(
            forecast, "spare_1h", "Spare Solar Next Hour", "solar_sentinel_spare_next_hour", dev
        ),
        GridTimeSensor(forecast, dev),
    ])


class Forecast(SensorEntity):
    _attr_name = "Solar Sentinel"
    _attr_unique_id = "solar_sentinel_predicted_low"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:chart-line"
    _unrecorded_attributes = frozenset({"engine"})

    def __init__(self, store, data, device_info):
        self.store = store
        self.data = data
        self._attr_device_info = device_info
        self.ids = data.get("ids", DEFAULT_IDS)
        self.settings = {**DEFAULTS, **data.get("settings", {})}
        self.lock = asyncio.Lock()
        self.samples = []
        self.closed = False
        self.next_train = self.next_meter = 0
        self.midnight = None
        self.baseline = None
        self._last_inputs = None
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.hass.services.async_register(DOMAIN, "configure", self.configure)
        self.hass.services.async_register(DOMAIN, "can_run", self.can_run_service)
        self.hass.services.async_register(
            DOMAIN,
            "what_if",
            self.what_if_service,
            supports_response=SupportsResponse.ONLY,
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self.tick, timedelta(minutes=1))
        )
        self.hass.async_create_task(self.tick())

    async def async_will_remove_from_hass(self):
        self.closed = True
        for svc in ("configure", "can_run", "what_if"):
            if self.hass.services.has_service(DOMAIN, svc):
                self.hass.services.async_remove(DOMAIN, svc)
        async with self.lock:
            await self.store.async_save(self.data)
        await super().async_will_remove_from_hass()

    async def configure(self, call):
        uid = call.context.user_id
        user = await self.hass.auth.async_get_user(uid) if uid else None
        if not user or not user.is_admin:
            raise HomeAssistantError("Administrator access required")
        ids = call.data.get("entities")
        settings = call.data.get("settings")
        try:
            validate(ids, settings)
        except ValueError as e:
            raise HomeAssistantError(str(e)) from e
        merged = {**DEFAULTS, **settings}
        async with self.lock:
            if self.closed:
                raise HomeAssistantError("Engine stopped")
            if self.ids != ids:
                # Preserve completed scores. A changed sensor selection starts a new forecast.
                self.data = {"scores": self.data.get("scores", [])}
                self.samples = []
                self.next_meter = 0
                self.midnight = None
            elif self.settings != merged:
                self.data.pop("pending", None)
                self.data.pop("next", None)
            self.ids = dict(ids)
            self.settings = merged
            self.data.update(ids=self.ids, settings=self.settings)
            self.next_train = 0
            await self.store.async_save(self.data)
        await self.tick()

    async def tick(self, _event=None):
        if self.lock.locked() or self.closed:
            return
        async with self.lock:
            if self.closed:
                return
            try:
                await self.process()
            except Exception:
                _LOGGER.exception("Forecast update failed")
                self.publish("Update failed", None, None)

    async def can_run_service(self, call):
        """Check if a load can run without missing the morning target."""
        watts = call.data.get("watts", 0)
        minutes = call.data.get("minutes", 60)
        x = self._last_inputs
        if not x:
            return
        result = await self.hass.async_add_executor_job(
            can_run, x, self.settings, self.data.get("profile", {}), watts, minutes
        )
        self.hass.bus.async_fire("solar_sentinel_can_run", result)

    async def what_if_service(self, call):
        """Simulate an extra load and return the result directly."""
        x = self._last_inputs
        if not x:
            raise HomeAssistantError("Solar Sentinel forecast is not running yet")
        now = datetime.now(ZONE)
        return await self.hass.async_add_executor_job(
            what_if,
            x,
            self.settings,
            self.data.get("profile", {}),
            call.data.get("watts", 0),
            call.data.get("minutes", 60),
            call.data.get("start_in", 0),
            call.data.get("soc"),
            bool(call.data.get("include_series", False)),
            now,
        )

    def publish(self, status, forecast, x):
        if self.closed:
            return
        profile = self.data.get("profile") or {}
        engine = {
            "version": 2,
            "v": 4,
            "status": status,
            "ts": int(datetime.now(UTC).timestamp()),
            "settings": self.settings,
            "ids": self.ids,
            "profile": profile,
            "training": self.data.get("training", "Waiting"),
            "scores": scores(self.data),
            "result": forecast,
            "gauges": self.data.get("gauges"),
            "shape": shape_payload(profile) if profile else None,
            "windows": self.data.get("windows"),
            "series": self.data.get("series_compact"),
            "series_available": self.data.get("series_compact") is not None,
            "surplus_table": self.data.get("surplus_table"),
            "surplus_detail": self.data.get("surplus_detail"),
            "load_banner": self.data.get("load_banner"),
            "waste": self.data.get("waste"),
            "tomorrow": self.data.get("tomorrow"),
            "time_to_full": self.data.get("time_to_full"),
            "night_load": self.data.get("night_load"),
            "solar_compare": self.data.get("solar_compare"),
            "actions": self.data.get("actions"),
            "raw": x["raw"] if x else None,
            "steady": x["steady"] if x else None,
            "used": x["used"] if x else None,
        }
        self._attr_native_value = forecast["expected"]["low"] if forecast else None
        self._attr_extra_state_attributes = {"engine": engine}
        self.async_write_ha_state()

    async def process(self):
        now = datetime.now(ZONE)
        ts = int(now.timestamp())
        minute = ts // 60
        run = get_instance(self.hass).async_add_executor_job
        if ts >= self.next_train:
            try:
                stats = await run(read_stats, self.hass, self.ids, self.settings, now)
                ok = any(stats["counts"])
                self.data["training"] = (
                    (
                        "Ready"
                        if any(n >= 5 for n in stats["counts"])
                        else "Building hourly profile"
                    )
                    if ok
                    else "Waiting for hourly statistics"
                )
                if ok or "profile" not in self.data:
                    self.data["profile"] = stats
                self.next_train = ts + (3600 if ok else 900)
                if now.hour == 6 and now.minute < 15:
                    self.next_train = ts + 60 * (15 - now.minute)
                self.next_train = min(
                    self.next_train,
                    int(
                        (
                            now.replace(hour=6, minute=15, second=0, microsecond=0)
                            + timedelta(days=int((now.hour, now.minute) >= (6, 15)))
                        ).timestamp()
                    ),
                )
            except Exception:
                self.data["training"] = "Recorder statistics unavailable"
                self.next_train = ts + 900
                _LOGGER.warning("Cannot load hourly statistics", exc_info=True)
            if ts - self.data.get("profile", {}).get("trained", 0) > 172800:
                self.data["profile"] = train({}, self.ids, self.settings, now)
        if self.midnight != now.date() or ts >= self.next_meter:
            self.midnight = now.date()
            try:
                baseline = await run(
                    midnight_energy, self.hass, self.ids["energy"], now
                )
            except Exception:
                _LOGGER.debug("Midnight meter unavailable", exc_info=True)
                baseline = None
            self.baseline = baseline
            self.next_meter = ts + (86400 if baseline is not None else 900)
        try:
            x = inputs(self.hass, self.ids, now, self.baseline)
        except ValueError as e:
            self.samples = []
            self._last_inputs = None
            self.hass.data.setdefault(DOMAIN, {})["series_payload"] = {
                "v": 4, "ts": None, "series": None
            }
            self.data.pop("pending", None)
            self.data.pop("next", None)
            self.store.async_delay_save(lambda: self.data, 15)
            self.publish("Check " + str(e), None, None)
            return
        self.samples, x["steady"] = filtered(self.samples, minute, x["raw"])
        self._last_inputs = x

        profile = self.data["profile"]

        def _compute_all():
            traces = {}
            fc = calculate(x, self.settings, profile, trace=traces)
            budget, surplus_info = surplus_detail(x, self.settings, profile, trace=traces)
            gauges = surplus_gauges(x, self.settings, profile, budget, res=fc, traces=traces, detail=surplus_info)
            windows = best_windows(x, self.settings, profile, now=now, traces=traces)
            s15 = build_series(x, self.settings, profile, now, res=fc, traces=traces, step=15)
            s10 = build_series(x, self.settings, profile, now, res=fc, traces=traces, step=10)
            return fc, budget, gauges, windows, s15, s10, surplus_info

        forecast, budget, gauges, windows, s15, s10, surplus_info = (
            await self.hass.async_add_executor_job(_compute_all)
        )
        track(self.data, minute, x["soc"], x["grid"], forecast["expected"])

        self.data["surplus_table"] = budget
        self.data["surplus_detail"] = surplus_info
        self.data["gauges"] = gauges
        self.data["windows"] = windows
        self.data["series_compact"] = s15
        self.hass.data.setdefault(DOMAIN, {})["series_payload"] = {
            "v": 4,
            "ts": int(datetime.now(UTC).timestamp()),
            "series": s10,
        }

        try:
            self.data["load_banner"] = load_banner(x, profile)
            self.data["waste"] = solar_waste_est(x, profile, self.settings)
            self.data["tomorrow"] = tomorrow_outlook(x, profile, self.settings)
            self.data["time_to_full"] = time_to_full(x, self.settings)
            self.data["night_load"] = night_load_avg(profile)
            self.data["solar_compare"] = solar_vs_forecast(x, profile)
            self.data["actions"] = recommended_actions(x, self.settings, profile)
        except Exception:
            _LOGGER.warning("Secondary analytics failed", exc_info=True)

        # Persist only durable state (not transient series/gauges)
        def _persist():
            return {
                k: self.data[k]
                for k in ("ids", "settings", "profile", "training", "scores", "pending", "next")
                if k in self.data
            }

        self.store.async_delay_save(_persist, 15)
        self.publish("Running", forecast, x)


class SurplusSensor(SensorEntity):
    """Expose a forecast-based surplus budget horizon as its own sensor."""

    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, parent, key, name, unit, device_info):
        self._parent = parent
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"solar_sentinel_surplus_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = "mdi:solar-power"
        self._attr_device_info = device_info
        self._attr_native_value = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=30))
        )
        self._update()

    async def _tick(self, _):
        self._update()

    def _update(self):
        engine = getattr(self._parent, "_attr_extra_state_attributes", {}).get("engine", {})
        if engine.get("status") != "Running":
            if self._attr_native_value is not None:
                self._attr_native_value = None
                self.async_write_ha_state()
            return
        table = engine.get("surplus_table") or {}
        key = {"next_hour": "1h", "sunset": "sunset"}.get(self._key, self._key)
        val = table.get(key)
        if val != self._attr_native_value:
            self._attr_native_value = val
            self.async_write_ha_state()


class GaugeSensor(SensorEntity):
    """Expose a gauge power metric (PV Surplus Now, Spare Solar Next Hour)."""

    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "W"
    _attr_icon = "mdi:solar-power-variant"

    def __init__(self, parent, gauge_key, name, unique_id, device_info):
        self._parent = parent
        self._gauge_key = gauge_key
        self._attr_name = name
        self._attr_unique_id = unique_id
        self._attr_device_info = device_info
        self._attr_native_value = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=30))
        )
        self._update()

    async def _tick(self, _):
        self._update()

    def _update(self):
        engine = getattr(self._parent, "_attr_extra_state_attributes", {}).get("engine", {})
        if engine.get("status") != "Running":
            if self._attr_native_value is not None:
                self._attr_native_value = None
                self.async_write_ha_state()
            return
        gauges = engine.get("gauges") or {}
        val = (gauges.get(self._gauge_key) or {}).get("w")
        if val != self._attr_native_value:
            self._attr_native_value = val
            self.async_write_ha_state()


class GridTimeSensor(SensorEntity):
    """Minutes until grid threshold is expected."""

    _attr_should_poll = False
    _attr_name = "Time Until Grid"
    _attr_unique_id = "solar_sentinel_time_until_grid"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = "min"
    _attr_icon = "mdi:timer-outline"

    def __init__(self, parent, device_info):
        self._parent = parent
        self._attr_device_info = device_info
        self._attr_native_value = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=30))
        )
        self._update()

    async def _tick(self, _):
        self._update()

    def _update(self):
        engine = getattr(self._parent, "_attr_extra_state_attributes", {}).get("engine", {})
        result = engine.get("result") or {}
        expected = result.get("expected") or {}
        val = expected.get("grid")
        if val != self._attr_native_value:
            self._attr_native_value = val
            self.async_write_ha_state()
