"""Home Assistant adapter. Never writes to an input entity."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.sensor import SensorEntity
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from . import DOMAIN, KEY
from .model import (
    learn_shape,
    can_run,
    time_to_full,
    best_load_windows,
    daily_summary,
    night_load_avg,
    solar_vs_forecast,
    recommended_actions,
    surplus_table,
    load_banner,
    solar_waste_est,
    tomorrow_outlook,
    offgrid_score,
    battery_health_est,
    detect_load,
    solar_waste,
    battery_health,
    DEFAULT_IDS,
    DEFAULTS,
    ZONE,
    calculate,
    filtered,
    scores,
    track,
    train,
    valid,
    validate,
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
        hass, day, day + timedelta(minutes=1), [eid], include_start_time_state=True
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

    return {
        "raw": load - min(load, heater) if heater > 300 else load,
        "soc": soc,
        "pv": pv,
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


async def async_setup_entry(hass, entry, async_add_entities):
    store = Store(hass, 1, KEY)
    data = await store.async_load() or {}
    forecast = Forecast(store, data)
    async_add_entities([
        forecast,
        SurplusSensor(forecast, "next_hour", "Surplus Next Hour", "W"),
        SurplusSensor(forecast, "sunset", "Surplus Until Sunset", "W"),
        GridTimeSensor(forecast),
    ])


class Forecast(SensorEntity):
    _attr_name = "Solar Sentinel"
    _attr_unique_id = "solar_sentinel_predicted_low"
    _attr_should_poll = False
    _attr_native_unit_of_measurement = "%"
    _attr_icon = "mdi:chart-line"
    _unrecorded_attributes = frozenset({"engine"})

    def __init__(self, store, data):
        self.store = store
        self.data = data
        self.ids = data.get("ids", DEFAULT_IDS)
        self.settings = data.get("settings", DEFAULTS)
        self.lock = asyncio.Lock()
        self.samples = []
        self.closed = False
        self.next_train = self.next_meter = 0
        self.midnight = None
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.hass.services.async_register(DOMAIN, "configure", self.configure)
        self.hass.services.async_register(DOMAIN, "can_run", self.can_run_service)
        self.async_on_remove(
            async_track_time_interval(self.hass, self.tick, timedelta(minutes=1))
        )
        self.hass.async_create_task(self.tick())

    async def async_will_remove_from_hass(self):
        self.closed = True
        self.hass.services.async_remove(DOMAIN, "configure")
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
        async with self.lock:
            if self.closed:
                raise HomeAssistantError("Engine stopped")
            if self.ids != ids:
                # Preserve completed scores. A changed sensor selection starts a new forecast.
                self.data = {"scores": self.data.get("scores", [])}
                self.samples = []
                self.next_meter = 0
                self.midnight = None
            elif self.settings != settings:
                self.data.pop("pending", None)
                self.data.pop("next", None)
            self.ids = dict(ids)
            self.settings = dict(settings)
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
        x = getattr(self, "_last_inputs", None)
        if not x:
            return
        result = await self.hass.async_add_executor_job(
            can_run, x, self.settings, self.data.get("profile", {}), watts, minutes
        )
        self.hass.bus.async_fire("solar_sentinel_can_run", result)

    def publish(self, status, forecast, x):
        if self.closed:
            return
        engine = {
            "version": 2,
            "status": status,
            "ts": int(datetime.now(UTC).timestamp()),
            "settings": self.settings,
            "ids": self.ids,
            "profile": self.data.get("profile"),
            "training": self.data.get("training", "Waiting"),
            "scores": scores(self.data),
            "result": forecast,
            "surplus": self.data.get("surplus"),
            "load_detect": self.data.get("load_detect"),
            "waste": self.data.get("waste"),
            "surplus_table": self.data.get("surplus_table"),
            "load_banner": self.data.get("load_banner"),
            "tomorrow": self.data.get("tomorrow"),
            "offgrid": self.data.get("offgrid"),
            "health": self.data.get("health"),
            "time_to_full": self.data.get("time_to_full"),
            "best_windows": self.data.get("best_windows"),
            "daily": self.data.get("daily"),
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
            # Learn solar shape from history
            try:
                shape = learn_shape(self.data.get("profile", {}).get("rows", []), self.ids)
                if shape:
                    self.data.setdefault("profile", {})["shape"] = shape
            except Exception:
                _LOGGER.debug("Shape learning failed", exc_info=True)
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
            self.data.pop("pending", None)
            self.data.pop("next", None)
            self.store.async_delay_save(lambda: self.data, 15)
            self.publish("Check " + str(e), None, None)
            return
        self.samples, x["steady"] = filtered(self.samples, minute, x["raw"])
        forecast = await self.hass.async_add_executor_job(
            calculate, x, self.settings, self.data["profile"]
        )
        track(self.data, minute, x["soc"], x["grid"], forecast["expected"])
        # New v3 features
        try:
            self.data["load_detect"] = detect_load(x, self.data["profile"])
            self.data["waste"] = solar_waste(x, self.data["profile"], self.settings)
            self.data["health"] = battery_health(self.data, self.settings.get("capacity", 20.48))
        except Exception:
            _LOGGER.warning("Advanced features failed", exc_info=True)
        # Only accuracy snapshots, settings, and the learned profile are persisted.
        # A missed pending minute on restart invalidates that comparison.
        self.store.async_delay_save(lambda: self.data, 15)
        try:
            self.data["surplus_table"] = await self.hass.async_add_executor_job(
                surplus_table, x, self.settings, self.data.get("profile", {})
            )
            self.data["load_banner"] = load_banner(x, self.data.get("profile", {}))
            self.data["waste"] = solar_waste_est(x, self.data.get("profile", {}), self.settings)
            self.data["tomorrow"] = tomorrow_outlook(x, self.data.get("profile", {}), self.settings)
            self.data["offgrid"] = offgrid_score(self.data)
            self.data["time_to_full"] = time_to_full(x, self.settings)
            self.data["best_windows"] = best_load_windows(x, self.data.get("profile", {}))
            self.data["daily"] = daily_summary(x, self.data.get("profile", {}))
            self.data["night_load"] = night_load_avg(self.data.get("profile", {}))
            self.data["solar_compare"] = solar_vs_forecast(x, self.data.get("profile", {}))
            self.data["actions"] = recommended_actions(x, self.settings, self.data.get("profile", {}))
            self.data["health"] = battery_health_est(self.settings)
        except Exception:
            _LOGGER.warning("New features failed", exc_info=True)
        self.publish("Running", forecast, x)


class SurplusSensor(SensorEntity):
    """Expose a surplus horizon as its own sensor."""
    _attr_should_poll = False

    def __init__(self, parent, key, name, unit):
        self._parent = parent
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"solar_sentinel_surplus_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = "mdi:solar-power"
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


class GridTimeSensor(SensorEntity):
    """Minutes until grid is expected."""
    _attr_should_poll = False
    _attr_name = "Time Until Grid"
    _attr_unique_id = "solar_sentinel_time_until_grid"
    _attr_native_unit_of_measurement = "min"
    _attr_icon = "mdi:timer-outline"

    def __init__(self, parent):
        self._parent = parent
        self._attr_native_value = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._tick, timedelta(seconds=30))
        )

    async def _tick(self, _):
        engine = getattr(self._parent, "_attr_extra_state_attributes", {}).get("engine", {})
        result = engine.get("result") or {}
        expected = result.get("expected") or {}
        val = expected.get("grid")
        if val != self._attr_native_value:
            self._attr_native_value = val
            self.async_write_ha_state()
