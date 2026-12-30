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
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store

from . import DOMAIN, KEY, VERSION
from .mc_control import evaluate
from .learning import adjustment, overnight, report
from .model import (
    AUTO_MIN,
    MANUAL_MIN,
    DEFAULT_IDS,
    DEFAULTS,
    ZONE,
    calculate,
    can_run,
    filtered,
    load_banner,
    night_load_avg,
    record_solar,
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
    with_solar_mode,
)
from .visuals import (
    best_windows,
    build_series,
    shape_payload,
    surplus_gauges,
)

_LOGGER = logging.getLogger(__name__)
MAX_AGE = 125


def read_stats(hass, ids, c, now, solar_history):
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
    return train(rows, ids, c, now, solar_history)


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


def fresh(state, now, minutes):
    """Prefer last_reported so repeated unchanged readings still count."""
    at = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
    return bool(at and at.tzinfo and -120 <= (now - at).total_seconds() <= minutes * 60)


def critical_inputs(hass, ids, now):
    values = []
    for key, unit, limit, label in (
        ("soc", "%", 100, "Battery level"),
        ("load", "W", 50000, "Household load"),
    ):
        state = hass.states.get(ids[key])
        n = value(state, unit)
        if not (valid(n) and 0 <= n <= limit and fresh(state, now, 10)):
            raise ValueError(label)
        values.append(n)
    return values


def inputs(hass, ids, now, baseline, cache=None):
    cache = cache if cache is not None else {}
    notes = []
    sun_missing = False

    def get(k):
        return hass.states.get(ids[k])

    def num(k, u="W"):
        return value(get(k), u)

    def recent(k, m):
        return fresh(get(k), now, m)

    def event(k, attr):
        nonlocal sun_missing
        # Sun state, attributes and standalone timestamp sensors can update in
        # different HA ticks. Determine day/night from the next two events.
        for iso in (
            get(k).state if get(k) else None,
            get("sun").attributes.get(attr) if get("sun") else None,
        ):
            try:
                d = datetime.fromisoformat(iso)
                if d.tzinfo is None:
                    continue
                d = d.astimezone(ZONE)
            except (ValueError, TypeError):
                continue
            if d and now < d < now + timedelta(hours=25):
                cache[k] = [d.timestamp(), now.timestamp()]
                return d
        saved = cache.get(k)
        if saved and now.timestamp() - saved[1] < 36 * 3600:
            d = datetime.fromtimestamp(saved[0], ZONE)
            while d <= now:
                d += timedelta(days=1)
            notes.append("Sun times updating · using the last available time.")
            return d
        # No initial timestamps. Keep a conservative battery-only trajectory.
        sun_missing = True
        notes.append("Sun events unavailable · solar excluded until readings return.")
        d = now.replace(
            hour=6 if k == "rise" else 18, minute=0, second=0, microsecond=0
        )
        return d if d > now else d + timedelta(days=1)

    def flag(k):
        entity = get(k)
        return {"on": True, "off": False}.get(entity.state) if entity else None

    soc, load = critical_inputs(hass, ids, now)
    heater = num("heater")
    breaker = get("breaker")
    off = flag("breaker") is False
    # Change-only meters can stay at zero all night. Never carry a positive
    # reading forward, or infer zero from a missing/unavailable entity.
    idle = off and heater == 0
    heater_known = (
        valid(heater)
        and 0 <= heater <= min(15000, load + 500)
        and (idle or recent("heater", 15))
    )
    heater_source = "power" if heater_known else "household"
    changed = getattr(breaker, "last_changed", None)
    auto = flag("autoRun")
    timer = MANUAL_MIN if auto is False else AUTO_MIN
    in_cycle = (
        flag("breaker") is True
        and auto is not None
        and changed is not None
        and changed.tzinfo is not None
        and timedelta(0) <= now - changed < timedelta(minutes=timer)
    )
    # A change-only plug can publish just once during a steady heating run.
    # Never extend a reading from before this switch-on or beyond the timer.
    power_at = getattr(get("heater"), "last_reported", None) or getattr(
        get("heater"), "last_updated", None
    )
    if (
        not heater_known
        and in_cycle
        and valid(heater)
        and (heater == 0 or 300 < heater <= min(15000, load))
        and power_at is not None
        and power_at.tzinfo is not None
        and changed <= power_at <= now
    ):
        heater_source = "cycle"
    # A positive reading from before the switch-off cannot establish continued
    # draw. Leave any newer conflicting reading for the normal breaker check.
    if (
        off
        and changed
        and changed.tzinfo
        and power_at
        and power_at.tzinfo
        and power_at < changed <= now
        and valid(heater)
        and heater > 300
    ):
        heater_source = "breaker"
        heater_known = False
        heater = 0
    if heater_source == "household":
        if heater is None:
            reason = "unavailable or wrong unit"
        elif not recent("heater", 15):
            reason = "out of date"
        else:
            reason = "outside the expected range"
        notes.append(f"Geyser power {reason} · using household load.")
        heater = 0
    rise = event("rise", "next_rising")
    sunset = event("set", "next_setting")
    daytime = sunset < rise
    pv = num("pv")
    pv_known = valid(pv) and 0 <= pv < 50000 and recent("pv", 15)
    if not pv_known:
        vals = [num(k) for k in ("pv1", "pv2")]
        pv = (
            sum(vals)
            if all(
                valid(v) and v >= 0 and recent(k, 15)
                for k, v in zip(("pv1", "pv2"), vals, strict=True)
            )
            else None
        )
        pv_known = valid(pv) and 0 <= pv < 50000
    if not daytime:
        pv = 0
        pv_known = True
    elif not pv_known:
        pv = 0
        notes.append("Solar power unavailable · using forecast only.")
    grid = num("grid") if recent("grid", 10) else None
    sg = num("signedGrid") if recent("signedGrid", 10) else None
    if grid is not None and grid < 0:
        grid = None
    grid_key = "grid"
    if grid is None and sg is not None:
        grid_key = "signedGrid"
        grid = max(0, -sg)
    if grid is None:
        notes.append("Grid import unknown.")
    # Optional telemetry is display-only. This inverter reports negative
    # battery power while charging and positive power while discharging.
    battery_w = num("batteryPower") if recent("batteryPower", 2) else None
    if not valid(battery_w) or abs(battery_w) > 50000:
        battery_w = None
    grid_voltage = num("gridVoltage", "V") if recent("gridVoltage", 2) else None
    if not valid(grid_voltage) or not 0 <= grid_voltage <= 300:
        grid_voltage = None
    # Zero import does not mean an outage. On this 230 V system, avoid
    # declaring the grid present or absent from ambiguous voltage readings.
    grid_present = None
    if grid_voltage is not None and grid_voltage >= 100:
        grid_present = True
    elif grid_voltage is not None and grid_voltage <= 10:
        if not grid or not recent(grid_key, 2):
            grid_present = False
    elif grid_voltage is None and grid is not None and grid > 0 and recent(grid_key, 2):
        grid_present = True

    # An idle cumulative meter may also report only when its total changes.
    meter = num("energy", "Wh")
    if not valid(meter) or meter < 0:
        notes.append("Geyser energy unavailable or wrong unit.")
        meter = None
    elif not idle and not recent("energy", 60):
        notes.append("Geyser energy out of date.")
        meter = None
    used = (
        meter - baseline
        if valid(baseline)
        and baseline >= 0
        and valid(meter)
        and 0 <= meter - baseline < 30000
        else None
    )

    def solar(k):
        n = num(k, "Wh")
        if not (valid(n) and 0 <= n < 200000 and recent(k, 1080)):
            return None, None
        state = get(k)
        reported = getattr(state, "last_reported", None) or state.last_updated
        return n, reported.astimezone(ZONE).date()

    # The provider can roll over later than midnight in South Africa.
    # Keep tomorrow's forecast keyed by its actual target date. A new
    # reading for today (including zero) always wins over an older estimate.
    predawn = not daytime and now.date() == rise.date()
    rem, rem_day = solar("remaining")
    tom, tom_day = solar("tomorrow")
    today = now.date()
    outlook = cache.setdefault("outlook", {})
    for key in list(outlook):
        if key < today.isoformat():
            del outlook[key]
    if tom_day is not None and tom_day <= today:
        target = (tom_day + timedelta(days=1)).isoformat()
        if tom_day == today or target not in outlook:
            outlook[target] = tom
    if tom_day != today:
        tom = None
    if rem_day != today:
        rem = None
    if predawn and not sun_missing and rem is None:
        rem = outlook.get(today.isoformat())
        if rem is not None:
            notes.append("Using last evening’s solar forecast until today’s update.")
    if sun_missing:
        rem = tom = None

    def clock(d):
        return d.hour * 60 + d.minute + d.second / 60

    fpow = num("forecastPower")
    if not (valid(fpow) and 0 <= fpow < 50000 and recent("forecastPower", 120)):
        fpow = None

    if meter is not None and used is None:
        if valid(baseline):
            notes.append("Geyser meter changed unexpectedly · daily energy estimated.")
        elif not idle:
            notes.append("No midnight reading · daily geyser energy estimated.")
    if sun_missing:
        fpow = None

    return {
        "heater_source": heater_source,
        "energy_wh": meter,
        "cycle_start": changed.timestamp() if in_cycle else None,
        "breaker": flag("breaker"),
        "autoRun": flag("autoRun"),
        "ranToday": flag("ranToday"),
        "breakerAge": max(0, int((now - changed).total_seconds() // 60))
        if changed and flag("breaker")
        else 0,
        "meter_known": meter is not None,
        "pv_known": pv_known,
        "heater_known": heater_known,
        "notes": list(dict.fromkeys(notes)),
        "sun_missing": sun_missing,
        "rise_ts": int(rise.timestamp()),
        "set_ts": int(sunset.timestamp()),
        "raw": load - min(load, heater) if heater > 300 else load,
        "soc": soc,
        "pv": pv,
        "fpow": fpow,
        "grid": grid,
        "battery_w": battery_w,
        "grid_voltage": grid_voltage,
        "grid_present": grid_present,
        "grid_live_w": grid if recent(grid_key, 2) else None,
        "heater": heater,
        "used": used,
        "minute": now.hour * 60 + now.minute,
        "predawn": predawn,
        "sunrise": clock(rise),
        "sunset": clock(sunset),
        "rem": rem or 0,
        "tom": tom or 0,
        "rem_known": rem is not None,
        "tom_known": tom is not None,
    }


def _device_info(entry_id):
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Solar Sentinel",
        manufacturer="Solar Sentinel",
        model="Haldex Engine",
        sw_version=VERSION,
    )


async def async_setup_entry(hass, entry, async_add_entities):
    store = Store(hass, 1, KEY)
    data = await store.async_load() or {}
    dev = _device_info(entry.entry_id)
    if not data.get("ids") and entry.options:
        candidate = {
            **DEFAULT_IDS,
            **{k: v for k, v in entry.options.items() if k in DEFAULT_IDS and v},
        }
        validate(candidate, DEFAULTS)
        data["ids"] = candidate
    forecast = Forecast(store, data, dev)
    hass.data[DOMAIN]["forecast"] = forecast
    async_add_entities(
        [
            forecast,
            SurplusSensor(forecast, "next_hour", "Surplus Next Hour", "W", dev),
            SurplusSensor(forecast, "sunset", "Surplus Until Sunset", "W", dev),
            GaugeSensor(
                forecast,
                "pv_surplus_now",
                "PV Surplus Now",
                "solar_sentinel_pv_surplus_now",
                dev,
            ),
            GaugeSensor(
                forecast,
                "spare_1h",
                "Spare Solar Next Hour",
                "solar_sentinel_spare_next_hour",
                dev,
            ),
            GridTimeSensor(forecast, dev),
        ]
    )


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
        self.ids = {**DEFAULT_IDS, **data.get("ids", {})}
        self.settings = {**DEFAULTS, **data.get("settings", {})}
        self.lock = asyncio.Lock()
        self.mc_cache = None
        self.samples = []
        self.closed = False
        self.next_train = self.next_meter = 0
        self.midnight = None
        self.baseline = None
        self._children = set()
        self._expiry = None
        self._unsubscribe = None
        self.snapshot = None
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.hass.services.async_register(DOMAIN, "configure", self.configure)
        self.hass.services.async_register(DOMAIN, "can_run", self.can_run_service)
        self.async_on_remove(
            async_track_time_interval(self.hass, self.tick, timedelta(minutes=1))
        )
        self._watch_inputs()
        self.hass.async_create_task(self.tick())

    def _watch_inputs(self):
        if self._unsubscribe:
            self._unsubscribe()
        self._unsubscribe = async_track_state_change_event(
            self.hass, [self.ids["soc"], self.ids["load"]], self._input_changed
        )

    async def _input_changed(self, event):
        # React to loss/recovery immediately. Other changes use the minute tick
        # so a fast power meter cannot perpetually restart the forecast.
        if self.closed:
            return
        try:
            critical_inputs(self.hass, self.ids, datetime.now(UTC))
        except ValueError as err:
            if self.snapshot:
                self.samples = []
                self.invalidate()
                self.publish("Check " + str(err), None, None)
            return
        if self.snapshot is None:
            await self.tick()

    def _cancel_expiry(self):
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None

    def _expire(self):
        self._expiry = None
        if not self.closed and self.snapshot and self.active() is None:
            self.invalidate()
            self.publish("Waiting for a fresh forecast", None, None)

    async def async_will_remove_from_hass(self):
        self.closed = True
        self._cancel_expiry()
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self.snapshot = None
        for svc in ("configure", "can_run"):
            if self.hass.services.has_service(DOMAIN, svc):
                self.hass.services.async_remove(DOMAIN, svc)
        async with self.lock:
            await self.store.async_save(self.durable())
        await super().async_will_remove_from_hass()

    async def configure(self, call):
        uid = call.context.user_id
        user = await self.hass.auth.async_get_user(uid) if uid else None
        if not user or not user.is_admin:
            raise HomeAssistantError("Administrator access required")
        await self.apply_settings(
            call.data.get("entities"),
            call.data.get("settings"),
            call.data.get("revision"),
        )

    def durable(self):
        return {
            k: self.data[k]
            for k in (
                "ids",
                "settings",
                "profile",
                "training",
                "scores",
                "pending",
                "next",
                "revision",
                "overnight",
                "nights",
                "meter",
                "sun_cache",
                "solar_history",
                "mc_history",
            )
            if k in self.data
        }

    async def apply_settings(self, ids, settings, revision=None):
        async with self.lock:
            if self.closed:
                raise HomeAssistantError("Engine stopped")
            current = self.data.get("revision", 0)
            if revision is not None and revision != current:
                raise HomeAssistantError(
                    "Settings changed on another device. Reload and try again."
                )
            try:
                if not isinstance(settings, dict) or not isinstance(ids, dict):
                    raise ValueError("Missing settings")
                merged = {**self.settings, **settings}
                ids = {**self.ids, **ids}
                validate(ids, merged)
            except ValueError as exc:
                raise HomeAssistantError(str(exc)) from exc
            if ids == self.ids and merged == self.settings and current:
                return
            data = dict(ids=ids, settings=merged, revision=current + 1)
            if all(
                ids[k] == self.ids[k]
                for k in ("heater", "energy", "autoRun", "ranToday", "breaker")
            ) and self.data.get("meter"):
                data["meter"] = self.data["meter"]
            # The two display-only inputs have no effect on learned history.
            same_inputs = all(
                ids[k] == self.ids[k]
                for k in ids
                if k not in ("batteryPower", "gridVoltage")
            )
            reuse = same_inputs and all(
                merged[k] == self.settings[k]
                for k in merged
                if k not in ("solarMode", "mcMode", "mcTarget")
            )
            # Changing the solar source reuses the current comparison and
            # completed observations, but drops in-flight scoring windows.
            if reuse:
                for key in ("scores", "nights", "training"):
                    if key in self.data:
                        data[key] = self.data[key]
            if (
                reuse
                and merged["solarMode"] == self.settings["solarMode"]
                and "mc_history" in self.data
            ):
                data["mc_history"] = dict(self.data["mc_history"])
                data["mc_history"].pop("pending", None)
            if same_inputs:
                if all(merged[k] == self.settings[k] for k in ("ceiling", "pvPeak")):
                    data["solar_history"] = self.data.get("solar_history", {})
                    if "profile" in self.data:
                        data["profile"] = self.data["profile"]
                if "sun_cache" in self.data:
                    data["sun_cache"] = self.data["sun_cache"]
            await self.store.async_save(data)
            reassigned = self.ids != ids
            self.ids, self.settings, self.data = ids, merged, data
            if reassigned and self._unsubscribe and not self.closed:
                self._watch_inputs()
            if not reuse:
                self.samples = []
                self.midnight = None
                self.next_meter = self.next_train = 0
            self.invalidate()
        await self.tick()

    def invalidate(self):
        self.mc_cache = None
        self.data.get("mc_history", {}).pop("pending", None)
        self._cancel_expiry()
        self.snapshot = None
        self.hass.data.setdefault(DOMAIN, {})["series_payload"] = {
            "v": 5,
            "ts": None,
            "series": None,
        }
        self.data = self.durable()
        for k in ("pending", "next", "overnight"):
            self.data.pop(k, None)

    def active(self):
        snap = self.snapshot
        now = datetime.now(UTC)
        if self.closed or not snap or not 0 <= now.timestamp() - snap[0] <= MAX_AGE:
            return None
        try:
            critical_inputs(self.hass, self.ids, now)
        except ValueError:
            return None
        return snap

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
                self.invalidate()
                self.publish("Update failed", None, None)

    async def can_run_service(self, call):
        """Check if a load can run without missing the morning target."""
        snap = self.active()
        result = {"ok": False, "message": "Forecast unavailable"}
        if snap:
            _, x, c, p = snap
            checked = await self.hass.async_add_executor_job(
                can_run, x, c, p, call.data.get("watts"), call.data.get("minutes", 60)
            )
            if self.active() is snap:
                result = checked
        result["request_id"] = call.data.get("request_id")
        self.hass.bus.async_fire("solar_sentinel_can_run", result)

    def publish(self, status, forecast, x):
        if self.closed:
            return
        profile = self.data.get("profile") or {}
        engine = {
            "version": 2,
            "v": 5,
            "revision": self.data.get("revision", 0),
            "inputs": x,
            "overnight": report(self.data),
            "status": status,
            "ts": self.snapshot[0] if forecast else int(datetime.now(UTC).timestamp()),
            "settings": self.settings,
            "ids": self.ids,
            "profile": profile,
            "training": self.data.get("training", "Waiting"),
            "scores": scores(self.data),
            "result": forecast,
            "mc": self.data.get("mc") if forecast else None,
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
            "raw": x["raw"] if x else None,
            "steady": x["steady"] if x else None,
            "used": x["used"] if x else None,
        }
        self._attr_native_value = forecast["expected"]["low"] if forecast else None
        self._attr_extra_state_attributes = {"engine": engine}
        self.async_write_ha_state()
        for child in tuple(self._children):
            child.update_from(engine)
        self._cancel_expiry()
        if forecast:
            delay = engine["ts"] + MAX_AGE + 1 - datetime.now(UTC).timestamp()
            self._expiry = asyncio.get_running_loop().call_later(
                max(0, delay), self._expire
            )

    async def process(self):
        now = datetime.now(ZONE)
        ts = int(now.timestamp())
        minute = ts // 60
        run = get_instance(self.hass).async_add_executor_job
        if ts >= self.next_train:
            try:
                stats = await run(
                    read_stats,
                    self.hass,
                    self.ids,
                    self.settings,
                    now,
                    self.data.get("solar_history", {}),
                )
                ok = any(stats["counts"])
                self.data["training"] = (
                    (
                        "Ready"
                        if all(n >= 5 for n in stats["counts"])
                        and stats["nights"] >= 5
                        and stats["solarDays"] >= 3
                        else "Building hourly profile"
                    )
                    if ok
                    else "Waiting for hourly statistics"
                )
                if (
                    ok
                    or stats["solarHours"]
                    or stats["solarAccuracy"]["days"]
                    or "profile" not in self.data
                ):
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
        # Recorder outages leave a cached profile. Re-apply the selected
        # source immediately when an administrator changes it.
        self.data["profile"] = with_solar_mode(self.data["profile"], self.settings)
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
            x = inputs(
                self.hass,
                self.ids,
                now,
                self.baseline,
                self.data.setdefault("sun_cache", {}),
            )
        except ValueError as e:
            self.samples = []
            self.invalidate()
            self.store.async_delay_save(self.durable, 15)
            self.publish("Check " + str(e), None, None)
            return
        meter = self.data.get("meter", {})
        if meter.get("date") != now.date().isoformat():
            meter = {}
        # Retain measured progress across restarts. Integrate observed power
        # only across consecutive samples while the cumulative meter is down.
        # Separate verified meter progress from estimated heater watts. A
        # same-day first reading is a lower bound if Recorder missed midnight.
        total_wh = x["energy_wh"]
        origin = meter.get("origin")
        if not valid(origin):
            origin = total_wh
        if valid(total_wh) and valid(origin) and total_wh < origin:
            origin = total_wh
        verified = x["used"]
        if verified is None and valid(total_wh) and valid(origin):
            delta = total_wh - origin
            if 0 <= delta < 30000:
                verified = delta
        x["metered_wh"] = max(meter.get("metered_wh") or 0, verified or 0)
        previous = meter.get("used")
        gap = minute - meter.get("minute", minute)
        # Only compare measured cumulative totals, never an integrated estimate
        # or a new midnight baseline. A positive delta can recover missing watts.
        total = x.pop("energy_wh")
        cycle_start = x.pop("cycle_start")
        old_total = meter.get("energy_wh")
        elapsed = ts - meter.get("sample_ts", ts)
        if (
            not x["heater_known"]
            and x["breaker"] is not False
            and valid(total)
            and valid(old_total)
            and 45 <= elapsed <= 90
            and (cycle_start is None or cycle_start == meter.get("cycle_start"))
        ):
            inferred = round((total - old_total) * 3600 / elapsed)
            gross = x["raw"] + x["heater"]
            # Batched meter reports can include several minutes of energy.
            if 300 < inferred <= min(15000, gross, self.settings["geyserWatts"] * 1.25):
                x["heater"] = inferred
                x["raw"] = gross - inferred
                x["heater_source"] = "energy"
                x["notes"] = [
                    note for note in x["notes"] if not note.startswith("Geyser power ")
                ]
        if x["used"] is None or (previous is not None and x["used"] < previous - 50):
            increment = meter.get("power", 0) * gap / 60 if 0 < gap <= 2 else 0
            if previous is not None or increment:
                x["used"] = (previous or 0) + increment
            x["meter_estimated"] = True
        x["autoSeen"] = bool(meter.get("autoSeen") or (x["autoRun"] and x["breaker"]))
        self.data["meter"] = dict(
            autoSeen=x["autoSeen"],
            origin=origin,
            metered_wh=x["metered_wh"],
            date=now.date().isoformat(),
            used=x["used"],
            minute=minute,
            power=x["heater"] if x["heater_known"] else 0,
            energy_wh=total,
            sample_ts=ts,
            cycle_start=cycle_start,
        )
        self.samples, x["steady"] = filtered(self.samples, minute, x["raw"])
        profile = dict(
            self.data["profile"], nightAdjustment=adjustment(self.data, self.settings)
        )
        self.data["profile"] = profile
        record_solar(
            self.data.setdefault("solar_history", {}), now, x, profile, self.settings
        )
        x["heating_unbounded"] = (
            not x["heater_known"]
            and not profile["cycle"]
            and not x["meter_known"]
            and x["used"] is None
        )
        if x["heating_unbounded"]:
            x["notes"].append("No heating history · extra load checks unavailable.")
        if not x["sun_missing"]:
            if not x["tom_known"] and not x["predawn"]:
                x["notes"].append("No solar assumed tomorrow.")
            if not x["rem_known"]:
                if x["predawn"]:
                    x["notes"].append(
                        "Waiting for today’s forecast · solar excluded for now."
                    )
                elif x["set_ts"] < x["rise_ts"]:
                    x["notes"].append(
                        "Using current forecast power."
                        if x["fpow"]
                        else "Solar forecast unavailable."
                    )

        night_data = {k: self.data[k] for k in ("revision", "nights") if k in self.data}
        if "overnight" in self.data:
            night_data["overnight"] = dict(self.data["overnight"])

        history = self.data.get("mc_history", {})
        cache = self.mc_cache

        def _compute_all():
            traces = {}
            fc = calculate(x, self.settings, profile, trace=traces)
            # Snapshot the deterministic forecast for independent scoring.
            overnight(night_data, minute, x, fc, traces, profile)
            fc, traces, mc, updated, cached = evaluate(
                minute, x, self.settings, profile, fc, traces, history, cache
            )
            budget, surplus_info = surplus_detail(
                x, self.settings, profile, trace=traces
            )
            gauges = surplus_gauges(
                x,
                self.settings,
                profile,
                budget,
                res=fc,
                traces=traces,
                detail=surplus_info,
            )
            windows = best_windows(x, self.settings, profile, now=now, traces=traces)
            s15 = build_series(
                x, self.settings, profile, now, res=fc, traces=traces, step=15
            )
            s10 = build_series(
                x, self.settings, profile, now, res=fc, traces=traces, step=10
            )
            return (
                fc,
                budget,
                gauges,
                windows,
                s15,
                s10,
                surplus_info,
                mc,
                updated,
                cached,
            )

        (
            forecast,
            budget,
            gauges,
            windows,
            s15,
            s10,
            surplus_info,
            mc,
            updated,
            cached,
        ) = await self.hass.async_add_executor_job(_compute_all)
        # A sensor may disappear or the entry may unload while the executor
        # works. Never bring a stale forecast back to life on completion.
        if self.closed:
            return
        finished = datetime.now(UTC)
        try:
            critical_inputs(self.hass, self.ids, finished)
            if not 0 <= finished.timestamp() - ts <= MAX_AGE:
                raise ValueError("forecast age")
        except ValueError as err:
            self.invalidate()
            self.publish("Check " + str(err), None, None)
            return
        self.data.pop("overnight", None)
        self.mc_cache = cached
        self.data.update(mc=mc, mc_history=updated)
        self.data.update(night_data)
        track(self.data, minute, x["soc"], x["grid"], forecast["expected"])

        self.data["surplus_table"] = budget
        self.data["surplus_detail"] = surplus_info
        self.data["gauges"] = {k: v for k, v in gauges.items() if k != "budget"}
        self.data["windows"] = windows
        self.data["series_compact"] = s15
        self.data.update(
            load_banner=load_banner(x, profile),
            waste=solar_waste_est(x, profile, self.settings),
            tomorrow=tomorrow_outlook(x, profile, self.settings, forecast),
            time_to_full=time_to_full(x, self.settings, forecast),
            night_load=night_load_avg(profile),
            solar_compare=solar_vs_forecast(x, profile, self.settings),
        )
        self.snapshot = (ts, x, self.settings, profile)
        self.hass.data.setdefault(DOMAIN, {})["series_payload"] = {
            "v": 5,
            "ts": ts,
            "series": s10,
        }
        self.store.async_delay_save(self.durable, 15)
        self.publish("Running", forecast, x)


class DerivedSensor(SensorEntity):
    """Update the five public sensors atomically with every engine publication."""

    _attr_should_poll = False

    def __init__(self, parent, device_info):
        self._parent = parent
        self._attr_device_info = device_info
        self._attr_native_value = None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._parent._children.add(self)
        self.async_on_remove(lambda: self._parent._children.discard(self))
        if self._parent.active():
            self.update_from(self._parent._attr_extra_state_attributes["engine"])

    def update_from(self, engine):
        value = self.measurement(engine) if engine.get("status") == "Running" else None
        if value != self._attr_native_value:
            self._attr_native_value = value
            self.async_write_ha_state()


class SurplusSensor(DerivedSensor):
    """Retain existing entity IDs used in external dashboards and automations."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:solar-power"

    def __init__(self, parent, key, name, unit, device_info):
        super().__init__(parent, device_info)
        self._key = "1h" if key == "next_hour" else key
        self._attr_name = name
        self._attr_unique_id = f"solar_sentinel_surplus_{key}"
        self._attr_native_unit_of_measurement = unit

    def measurement(self, engine):
        return (engine.get("surplus_table") or {}).get(self._key)


class GaugeSensor(DerivedSensor):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "W"
    _attr_icon = "mdi:solar-power-variant"

    def __init__(self, parent, gauge_key, name, unique_id, device_info):
        super().__init__(parent, device_info)
        self._key = gauge_key
        self._attr_name = name
        self._attr_unique_id = unique_id

    def measurement(self, engine):
        return ((engine.get("gauges") or {}).get(self._key) or {}).get("w")


class GridTimeSensor(DerivedSensor):
    _attr_name = "Time Until Grid"
    _attr_unique_id = "solar_sentinel_time_until_grid"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = "min"
    _attr_icon = "mdi:timer-outline"

    def measurement(self, engine):
        return ((engine.get("result") or {}).get("expected") or {}).get("grid")
