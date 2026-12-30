import asyncio
import json
import sys
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS


def mod(name, **attrs):
    obj = types.ModuleType(name)
    obj.__dict__.update(attrs)
    sys.modules[name] = obj
    return obj


class Clock(datetime):
    clock = datetime(2026, 12, 22, 7, tzinfo=UTC)

    @classmethod
    def now(cls, tz):
        return cls.clock.astimezone(tz)


class Entity:
    async def async_added_to_hass(self):
        pass

    def async_on_remove(self, fn):
        self.removers = getattr(self, "removers", []) + [fn]

    def async_write_ha_state(self):
        if not hasattr(self, "_attr_extra_state_attributes"):
            self.last = self._attr_native_value
            return
        self.last = json.loads(json.dumps(self._attr_extra_state_attributes["engine"]))

    async def async_will_remove_from_hass(self):
        for fn in self.removers:
            fn()


class Store:
    async def async_save(self, data):
        self.value = json.loads(json.dumps(data))

    def async_delay_save(self, cb, delay):
        self.value = json.loads(json.dumps(cb()))


class Error(Exception):
    pass


def reg(h, fn, delay):
    assert delay == timedelta(minutes=1)
    h.cb = fn
    return lambda: setattr(h, "cb", None)


def watch(h, ids, fn):
    assert h.listener is None
    h.listener = fn
    h.watched = ids
    return lambda: setattr(h, "listener", None)


def stat(h, start, end, ids, period, units, types):
    assert len(ids) == 5 and period == "hour" and units == {"power": "W"}
    result = {id: [] for id in ids}
    for i in range(360):
        t = datetime(2026, 12, 22, 4, tzinfo=UTC) - timedelta(hours=i + 1)
        for key, v in [
            ("pv", 2000),
            ("load", 840),
            ("heater", 3000 if t.hour == 11 else 0),
            ("forecastPower", 2500),
            ("soc", 60),
        ]:
            result[
                h.watched[1]
                if key == "load" and hasattr(h, "watched")
                else m.DEFAULT_IDS[key]
            ].append(dict(start=t.timestamp(), mean=v, min=max(0, v - 10), max=v + 10))
    return result


mod("homeassistant")
mod("homeassistant.helpers")
mod("homeassistant.components")
mod("homeassistant.const", Platform=NS(SENSOR="sensor"))

mod("homeassistant.helpers.storage", Store=Store)
mod("homeassistant.components.sensor", SensorEntity=Entity)
mod(
    "homeassistant.helpers.event",
    async_track_time_interval=reg,
    async_track_state_change_event=watch,
)
mod("homeassistant.exceptions", HomeAssistantError=Error)
mod(
    "homeassistant.components.recorder",
    get_instance=lambda h: h,
    history=NS(
        get_significant_states=lambda h, a, b, ids, **kw: {ids[0]: [h.states[ids[0]]]}
    ),
)
mod("homeassistant.components.recorder.statistics", statistics_during_period=stat)
pkg = mod(
    "solar_sentinel",
    DOMAIN="solar_sentinel",
    KEY="solar_sentinel.engine",
    VERSION="4.0.0",
)
pkg.__path__ = [str(Path("custom_components/solar_sentinel").absolute())]
mod("homeassistant.helpers.device_registry", DeviceInfo=dict)
mod(
    "homeassistant.components.sensor",
    SensorEntity=Entity,
    SensorDeviceClass=NS(DURATION="duration", POWER="power"),
    SensorStateClass=NS(MEASUREMENT="measurement"),
)
from solar_sentinel import sensor as m

m.datetime = Clock


class HA:
    def __init__(self):
        self.states = {}
        self.listener = None
        self.reg = {}
        self.auth = self
        self.services = self

    def has_service(self, domain, name):
        return (domain, name) in self.reg

    def async_register(self, domain, name, fn):
        self.reg[(domain, name)] = fn

    def async_remove(self, domain, name):
        self.reg.pop((domain, name))

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)

    def async_create_task(self, coro):
        self.task = asyncio.create_task(coro)

    async def async_get_user(self, uid):
        return NS(is_admin=uid == "owner")

    def sample(self):
        for k, v, u in [
            ("soc", 64, "%"),
            ("load", 0.85, "kW"),
            ("pv", 2450, "W"),
            ("heater", 0, "W"),
            ("energy", 401, "kWh"),
            ("remaining", 25, "kWh"),
            ("tomorrow", 21, "kWh"),
            ("rise", "2026-12-23T02:51:00Z", None),
            ("set", "2026-12-22T16:52:00Z", None),
            ("grid", 0, "W"),
        ]:
            self.states[m.DEFAULT_IDS[k]] = NS(
                state=str(v),
                attributes={"unit_of_measurement": u},
                last_updated=Clock.clock,
            )


async def fixtures():
    h = HA()
    h.data = {}
    store = Store()
    events = []
    h.bus = NS(async_fire=lambda k, v: events.append(v))
    s = m.Forecast(
        store, dict(settings=dict(goal=28, inverterLimit=5000, pvPeak=6000)), {}
    )
    s.hass = h
    records = []
    for minute in [290, 291, 292, 540, 1131, 1132, 1133, 1134]:
        day = datetime(2026, 12, 22, tzinfo=m.ZONE)
        Clock.clock = day + timedelta(minutes=minute)
        h.sample()

        def iso(n, day=day):
            return (day + timedelta(minutes=n)).isoformat()

        for k in ["heater", "energy"]:
            h.states.pop(s.ids[k], None)
        h.states[s.ids["rise"]].state = iso(291 if minute <= 291 else 1731)
        h.states[s.ids["set"]].state = iso(1132 if minute <= 1132 else 2572)
        h.states[s.ids["sun"]] = NS(
            state="above_horizon" if 292 < minute <= 1133 else "below_horizon",
            attributes={},
        )
        if minute >= 1132 or minute < 291:
            h.states[s.ids["pv"]].state = "0"
        if minute == 290:
            await s.async_added_to_hass()
            await h.task
        else:
            await s.tick()
        assert s.last["status"] == "Running", s.last["status"]
        assert s.last["inputs"]["heater_known"] is False
        assert s.last["series"]["soc"]["expected"]
        records.append(s.last)
    # Paired estimates are persisted across restarts, outside the HA sensor state.
    saved = s.durable()
    assert saved["solar_history"] and "solar_history" not in s.last
    restarted = m.Forecast(Store(), saved, {})
    assert restarted.durable()["solar_history"] == saved["solar_history"]
    assert s.last["profile"]["solarAccuracy"]["selected"] == "original"
    assert s.last["profile"]["factor"] == 1
    assert s.last["tomorrow"]["solar_kwh"] == 21
    # Simulate individual sensors returning unavailable, and no Sun history
    for offline in ("heater", "energy", "both"):
        h.sample()
        for key in ("heater", "energy"):
            if offline in (key, "both"):
                h.states[s.ids[key]].state = "unavailable"
        await s.tick()
        assert s.last["status"] == "Running" and s.last["series"]
    for k in ("sun", "rise", "set"):
        h.states.pop(s.ids[k], None)
    s.data.pop("sun_cache", None)
    await s.tick()
    assert s.last["status"] == "Running" and s.last["inputs"]["sun_missing"]
    assert all(w == 0 for w in s.last["series"]["pv_w"])
    h.sample()
    assert records[1]["inputs"]["predawn"] is False
    assert records[-3]["inputs"]["rise_ts"] < records[-3]["inputs"]["set_ts"]
    assert records[-3]["surplus_table"]["1h"] == 0
    call = NS(
        context=NS(user_id="other"),
        data={"entities": {}, "settings": {"goal": 31}, "revision": 0},
    )
    try:
        await s.configure(call)
        raise AssertionError()
    except Error:
        pass
    call.context.user_id = "owner"
    await s.configure(call)
    assert s.settings["goal"] == 31 and s.settings["inverterLimit"] == 5000
    assert m.Forecast(store, store.value, {}).settings["pvPeak"] == 6000
    records.append(s.last)
    try:
        await s.configure(call)
        raise AssertionError()
    except Error:
        pass
    del h.states[s.ids["soc"]]
    await s.tick()
    assert s.last["status"] == "Check Battery level" and not s.last["series"]
    await s.can_run_service(NS(data={"watts": 500, "minutes": 60, "request_id": "a"}))
    assert events[-1]["ok"] is False and events[-1]["request_id"] == "a"
    h.sample()
    await s.tick()
    assert s.active()

    for key in s.ids:
        for state in (None, "unknown", "unavailable"):
            h.sample()
            if state is None:
                h.states.pop(s.ids[key], None)
            else:
                h.states[s.ids[key]] = NS(
                    state=state, attributes={}, last_updated=Clock.clock
                )
            await s.tick()
            if key in ("soc", "load"):
                assert not s.active() and not s.last["series"]
            else:
                assert s.active() and s.last["series"], key
            h.sample()
            await s.tick()
            assert s.active()
    # 00:07 SAST, before the provider updates the prior evening's zero.
    Clock.clock = day + timedelta(hours=22)
    h.sample()
    h.states[s.ids["remaining"]].state = "0"
    h.states[s.ids["set"]].state = iso(2572)
    await s.tick()
    assert s.durable()["sun_cache"]["outlook"]["2026-12-23"] == 21000
    Clock.clock = day + timedelta(days=1, minutes=7)
    for k in ("soc", "load", "heater", "energy"):
        h.states[s.ids[k]].last_updated = Clock.clock
    await s.tick()
    x = s.last["inputs"]
    assert x["predawn"] and x["rem"] == 21000 and not x["tom_known"]
    assert any(s.last["series"]["pv_w"])
    assert any("last evening" in note for note in x["notes"])
    assert x["heater_known"] and not any("offline" in note for note in x["notes"])
    h.states[s.ids["tomorrow"]].state = "37"
    h.states[s.ids["tomorrow"]].last_updated = Clock.clock
    await s.tick()
    assert s.last["inputs"]["rem"] == 21000
    h.states[s.ids["remaining"]].last_updated = Clock.clock
    for wh in (0, 14):
        h.states[s.ids["remaining"]].state = str(wh)
        await s.tick()
        x = s.last["inputs"]
        assert x["rem"] == wh * 1000 and x["rem_known"]
        assert not any("forecast" in note for note in x["notes"])
    h.states[s.ids["remaining"]].state = "unavailable"
    s.data.pop("sun_cache")
    await s.tick()
    assert not s.last["inputs"]["rem_known"] and not any(s.last["series"]["pv_w"])

    async def fail():
        raise RuntimeError("injected")

    s.process = fail
    import logging

    logging.disable(logging.CRITICAL)
    try:
        await s.tick()
    finally:
        logging.disable(logging.NOTSET)
    assert (
        s.last["status"] == "Update failed"
        and s.active() is None
        and not s.last["series"]
    )
    assert not h.data["solar_sentinel"]["series_payload"]["series"]
    await s.async_will_remove_from_hass()
    assert not h.reg and not h.listener and not h.cb and not s._expiry
    return records


async def regressions():
    h = HA()
    h.data = {}
    Clock.clock = datetime(2026, 12, 22, 11, 48, tzinfo=m.ZONE)
    h.sample()
    s = m.Forecast(Store(), {}, {})
    s.hass = h

    def read(baseline=401000):
        return m.inputs(h, s.ids, Clock.clock, baseline)

    # The dashboard export shows 1,985 W grid import, 1,100 W household
    # demand and -795 W measured at the battery. Preserve that signed meter
    # reading rather than treating the full 885 W difference as charge.
    assert read()["battery_w"] is None and read()["grid_present"] is None
    h.states[s.ids["pv"]].state = "0"
    h.states[s.ids["load"]].state = "1.100"
    h.states[s.ids["grid"]].state = "1985"
    assert read()["grid_present"] is True
    h.states[s.ids["grid"]].last_updated -= timedelta(minutes=3)
    assert read()["grid_present"] is None
    h.states[s.ids["grid"]].last_updated = Clock.clock
    battery = h.states[s.ids["batteryPower"]] = NS(
        state="-0.795",
        attributes={"unit_of_measurement": "kW"},
        last_updated=Clock.clock,
    )
    voltage = h.states[s.ids["gridVoltage"]] = NS(
        state="235.7", attributes={"unit_of_measurement": "V"}, last_updated=Clock.clock
    )
    x = read()
    assert x["battery_w"] == -795 and x["raw"] == 1100
    assert x["grid_voltage"] == 235.7 and x["grid_present"] is True
    h.states[s.ids["grid"]].state = "0"
    battery.attributes["unit_of_measurement"] = "W"
    battery.state = "975"
    assert read()["grid_present"] is True and read()["battery_w"] == 975
    voltage.state = battery.state = "0"
    assert read()["grid_present"] is False and read()["battery_w"] == 0
    voltage.state = "45"
    assert read()["grid_present"] is None
    voltage.state = "230"
    voltage.last_updated = battery.last_updated = Clock.clock - timedelta(minutes=3)
    assert read()["battery_w"] is None and read()["grid_present"] is None
    voltage.last_reported = battery.last_reported = Clock.clock
    assert read()["battery_w"] == 0 and read()["grid_present"] is True
    voltage.attributes["unit_of_measurement"] = "A"
    battery.attributes["unit_of_measurement"] = "Wh"
    assert read()["battery_w"] is None and read()["grid_voltage"] is None
    h.sample()

    for key in ("heater", "energy"):
        h.states[s.ids[key]].last_updated -= timedelta(hours=20)
    breaker = NS(state="off", attributes={})
    h.states[s.ids["breaker"]] = breaker
    assert read()["notes"] == [] and read()["used"] == 0
    assert read(None)["notes"] == [] and read(None)["used"] is None
    assert read(400000)["used"] == 1000
    assert read(402000)["used"] is None and read(402000)["notes"]
    for status in ("on", "unavailable"):
        breaker.state = status
        x = read()
        assert not x["heater_known"] and not x["meter_known"]
        assert len(x["notes"]) == 2 and all("out of date" in n for n in x["notes"])
    breaker.state = "off"
    h.states[s.ids["heater"]].state = "800"
    assert not read()["heater_known"]
    h.states[s.ids["heater"]].state = "unavailable"
    assert "unavailable" in read()["notes"][0]
    h.sample()
    h.states[s.ids["energy"]].state = "unavailable"
    assert not read()["meter_known"] and read()["notes"]
    h.sample()
    await s.async_added_to_hass()
    await h.task
    # Switching sources reuses the cached corrections even when recorder
    # training is not due. Accuracy history survives selection and restart.
    minute = int(Clock.clock.timestamp() / 60)
    s.data["scores"] = [[minute - 1, 61, 60, False, False]]
    s.data["profile"]["solarAccuracy"].update(learned=0.8, automatic="original")
    for mode, kwh in [("adaptive", 16.8), ("original", 21), ("auto", 21)]:
        await s.apply_settings({}, {"solarMode": mode})
        assert s.last["status"] == "Running"
        assert s.last["tomorrow"]["solar_kwh"] == kwh
        assert s.last["scores"]["samples"] == 1
        assert m.Forecast(s.store, s.store.value, {}).settings["solarMode"] == mode
    children = [
        m.SurplusSensor(s, "next_hour", "test", "W", {}),
        m.SurplusSensor(s, "sunset", "test", "W", {}),
        m.GaugeSensor(s, "pv_surplus_now", "test", "pv", {}),
        m.GaugeSensor(s, "spare_1h", "test", "spare", {}),
        m.GridTimeSensor(s, {}),
    ]
    for child in children:
        await child.async_added_to_hass()
    assert len(s._children) == 5 and h.watched == [s.ids["soc"], s.ids["load"]]
    assert children[0].last == s.last["surplus_table"]["1h"]
    assert children[1].last == s.last["surplus_table"]["sunset"]
    assert children[2].last == s.last["gauges"]["pv_surplus_now"]["w"]
    assert children[3].last == s.last["gauges"]["spare_1h"]["w"]
    assert children[4]._attr_native_value == s.last["result"]["expected"]["grid"]
    h.states[s.ids["load"]].state = "unknown"
    await h.listener(None)
    assert not s.active() and all(c._attr_native_value is None for c in children)
    h.sample()
    await h.listener(None)
    assert s.active() and children[0].last is not None
    Clock.clock += timedelta(seconds=m.MAX_AGE + 2)
    s._expiry.cancel()
    s._expire()
    assert not s.active() and all(c._attr_native_value is None for c in children)
    h.states["sensor.new_load"] = h.states[s.ids["load"]]
    await s.apply_settings({"load": "sensor.new_load"}, {})
    assert s.active() and "sensor.new_load" in h.watched
    for child in children:
        await child.async_will_remove_from_hass()
    await s.async_will_remove_from_hass()
    assert (
        not s._children and not h.reg and not h.listener and not h.cb and not s._expiry
    )


async def active_cycle(stop=False):
    """At 13:20 an automatic 12:42 start has 52 minutes left."""
    Clock.clock = datetime(2026, 12, 27, 13, 20, tzinfo=m.ZONE)
    start = Clock.clock - timedelta(minutes=38)
    h = HA()
    h.data = {}
    h.sample()
    s = m.Forecast(
        Store(), dict(profile=m.train({}, m.DEFAULT_IDS, m.DEFAULTS, Clock.clock)), {}
    )
    s.hass = h
    s.next_train = Clock.clock.timestamp() + 3600
    for k, state in dict(
        load=3.85,
        heater=3000,
        remaining=14.15,
        tomorrow=31.87,
        rise="2026-12-28T02:53:00Z",
        set="2026-12-27T16:53:00Z",
    ).items():
        h.states[s.ids[k]].state = str(state)
    for k in ("breaker", "autoRun", "ranToday"):
        h.states[s.ids[k]] = NS(state="on", attributes={}, last_changed=start)
    power = h.states[s.ids["heater"]]
    power.last_updated = start
    await s.tick()
    saved = s.last
    x = saved["inputs"]
    assert x["heater_source"] == "cycle" and x["notes"] == [], x
    assert x["raw"] == 850 and x["heater"] == 3000
    assert saved["result"]["heat"]["activeMinutes"] == 52
    assert saved["series"]["load_w"][0] + saved["series"]["geyser_w"][0] == 3850
    if stop:
        Clock.clock = start + timedelta(minutes=79)
        for key in ("soc", "load", "energy", "pv", "grid"):
            h.states[s.ids[key]].last_updated = Clock.clock
        h.states[s.ids["load"]].state = "1.047"
        h.states[s.ids["breaker"]].state = "off"
        h.states[s.ids["breaker"]].last_changed = Clock.clock - timedelta(seconds=10)
        power.last_updated = Clock.clock - timedelta(seconds=20)
        await s.tick()
        assert s.last["inputs"]["raw"] == 1047
        assert s.last["result"]["heat"]["state"] == "Switched off"
        power.last_updated = Clock.clock
        power.state = "0"
        await s.tick()
        stopped = s.last
        heat = stopped["result"]["heat"]
        assert heat["state"] == "Switched off" and not heat["blocked"]
        assert not heat["scheduled"] and not heat["activeMinutes"]
        assert heat["remaining"] == 0 and not any(stopped["series"]["geyser_w"])
        assert not stopped["inputs"]["notes"]
        h.states[s.ids["autoRun"]].state = "off"
        await s.tick()
        assert s.last["result"]["heat"]["state"] == "Run recorded"
        return stopped
    power.last_updated = start - timedelta(minutes=4)
    old = m.inputs(h, s.ids, Clock.clock, 400000)
    assert old["heater"] == 0 and old["notes"]
    power.last_updated = start
    h.states[s.ids["load"]].state = "0.85"
    assert m.inputs(h, s.ids, Clock.clock, 400000)["heater_source"] == "household"
    h.states[s.ids["load"]].state = "3.85"
    power.state = "0"
    assert m.inputs(h, s.ids, Clock.clock, 400000)["heater_source"] == "cycle"
    power.state = "3000"
    h.states[s.ids["autoRun"]].state = "off"
    assert (
        m.inputs(h, s.ids, start + timedelta(minutes=46), 400000)["heater_source"]
        == "household"
    )
    h.states[s.ids["autoRun"]].state = "on"
    power.last_updated = start - timedelta(hours=1)
    Clock.clock += timedelta(minutes=1)
    energy = h.states[s.ids["energy"]]
    energy.state = "401.05"
    energy.last_updated = Clock.clock
    await s.tick()
    x = s.last["inputs"]
    assert x["heater_source"] == "energy" and not x["notes"], x
    assert x["heater"] == 3000 and x["raw"] == 850
    Clock.clock += timedelta(minutes=1)
    energy.state = "401.20"
    await s.tick()
    assert s.last["inputs"]["heater_source"] == "household"
    assert s.last["inputs"]["notes"]
    return saved


async def simulation_modes():
    """Use real shared saves, the full ensemble and a restored HA store."""
    Clock.clock = datetime(2026, 12, 27, 9, 0, tzinfo=m.ZONE)
    h = HA()
    h.data = {}
    h.sample()
    for k, state in dict(
        soc=48,
        load=3.561,
        pv=2803,
        remaining=20.884,
        tomorrow=24.693,
        rise="2026-12-28T02:53:00Z",
        set="2026-12-27T16:53:00Z",
    ).items():
        h.states[m.DEFAULT_IDS[k]].state = str(state)
    for k in ("breaker", "autoRun", "ranToday"):
        h.states[m.DEFAULT_IDS[k]] = NS(
            state="off", attributes={}, last_changed=Clock.clock
        )
    initial = m.train({}, m.DEFAULT_IDS, m.DEFAULTS, Clock.clock)
    store = Store()
    s = m.Forecast(store, dict(profile=initial, revision=4), {})
    s.hass = h
    s.next_train = Clock.clock.timestamp() + 3600
    await s.tick()
    assert s.last["settings"]["mcMode"] == "compare"
    mc = s.last["mc"]
    assert mc["status"] == "Ready" and mc["n"] == 1000 and not mc["applied"]
    assert mc["originalCut"] == s.last["result"]["reduce_in"] == 23
    assert len(mc["t"]) == len(s.last["series"]["t"])
    assert store.value["mc_history"]["pending"] and "mc" not in store.value
    Clock.clock += timedelta(minutes=1)
    await s.tick()
    assert s.last["mc"]["age"] == 1
    await s.apply_settings({}, dict(mcMode="active", mcTarget=99), 4)
    mc = s.last["mc"]
    assert mc["status"] == "Ready" and mc["applied"] and mc["age"] == 0
    assert s.last["result"]["reduce_in"] < mc["originalCut"]
    assert s.last["result"]["planned"]["ok"]
    assert s.last["series"]["soc"]["expected"] != s.last["series"]["soc"]["planned"]
    copy = m.Forecast(store, store.value, {})
    assert copy.settings["mcTarget"] == 99 and copy.settings["mcMode"] == "active"
    await s.apply_settings({}, dict(mcMode="off"), 5)
    assert s.last["mc"] == dict(status="Off", applied=False)
    assert s.last["result"]["reduce_in"] == mc["originalCut"]
    assert s.mc_cache is None and not store.value["mc_history"].get("pending")
    assert m.Forecast(store, store.value, {}).settings["mcMode"] == "off"


async def measured_heating():
    Clock.clock = datetime(2026, 12, 22, 15, 43, tzinfo=m.ZONE)
    h = HA()
    h.data = {}
    h.sample()
    s = m.Forecast(Store(), {}, {})
    s.hass = h
    for k in ("breaker", "autoRun", "ranToday"):
        h.states[s.ids[k]] = NS(state="off", attributes={}, last_changed=Clock.clock)
    await s.tick()
    assert s.last["result"]["heat"]["scheduled"]
    h.states[s.ids["energy"]].state = "403.25"
    await s.tick()
    assert s.last["result"]["heat"]["meteredWh"] == 2250
    assert s.last["result"]["heat"]["state"] == "Heating recorded"
    restored = m.Forecast(Store(), s.durable(), {})
    restored.hass = h
    h.states[s.ids["energy"]].state = "unavailable"
    await restored.tick()
    assert restored.last["result"]["heat"]["state"] == "Heating recorded"
    Clock.clock += timedelta(days=1)
    h.sample()
    await restored.tick()
    assert restored.last["result"]["heat"]["scheduled"]


if __name__ == "__main__":
    asyncio.run(measured_heating())
    asyncio.run(simulation_modes())
    asyncio.run(active_cycle())
    asyncio.run(active_cycle(stop=True))
    asyncio.run(regressions())
    asyncio.run(fixtures())
    print("Adapter checks passed")


async def heavy_load():
    """Real forecast payload for a sustained evening load with a later reduction."""
    h = HA()
    h.data = {}
    Clock.clock = datetime(2026, 12, 22, 19, 41, tzinfo=m.ZONE)
    h.sample()
    s = m.Forecast(Store(), dict(settings=dict(goal=21)), {})
    s.hass = h
    for key, value in {
        "soc": 76,
        "load": 2.512,
        "pv": 0,
        "rise": "2026-12-23T02:53:00Z",
        "set": "2026-12-23T16:53:00Z",
    }.items():
        h.states[s.ids[key]].state = str(value)
    h.states.pop(s.ids["energy"])
    await s.tick()
    result = s.last["result"]
    assert (
        result["reduce_in"] > 0 and result["planned"]["low"] > result["expected"]["low"]
    )
    return s.last


async def morning_load():
    """Use the real adapter with pre-upgrade ids and the household's two timers."""
    h = HA()
    h.data = {}
    Clock.clock = datetime(2026, 12, 27, 9, 0, tzinfo=m.ZONE)
    h.sample()
    old = {
        k: v
        for k, v in m.DEFAULT_IDS.items()
        if k not in ("breaker", "autoRun", "ranToday", "batteryPower", "gridVoltage")
    }
    profile = m.train({}, m.DEFAULT_IDS, m.DEFAULTS, Clock.clock)
    s = m.Forecast(Store(), dict(ids=old, profile=profile, revision=2), {})
    s.next_train = Clock.clock.timestamp() + 3600
    s.hass = h
    for k, state in dict(
        soc=48,
        load=3.561,
        pv=2803,
        remaining=20.884,
        tomorrow=24.693,
        rise="2026-12-28T02:53:00Z",
        set="2026-12-27T16:53:00Z",
    ).items():
        h.states[s.ids[k]].state = str(state)
    for k in ("breaker", "autoRun", "ranToday"):
        h.states[s.ids[k]] = NS(state="off", attributes={}, last_changed=Clock.clock)
    await s.tick()
    assert s.last["status"] == "Running"
    assert s.last["result"]["reduce_in"] == 23
    assert s.last["result"]["heat"]["plannedStart"] == 795
    saved = s.last
    h.states[s.ids["breaker"]].state = "on"
    h.states[s.ids["breaker"]].last_changed = Clock.clock - timedelta(minutes=20)
    await s.tick()
    assert s.last["result"]["heat"]["activeMinutes"] == 25
    for k in ("autoRun", "ranToday"):
        h.states[s.ids[k]].state = "on"
    await s.tick()
    assert s.last["result"]["heat"]["activeMinutes"] == 70
    assert s.durable()["meter"]["autoSeen"]
    return saved
