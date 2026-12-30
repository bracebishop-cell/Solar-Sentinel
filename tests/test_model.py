"""Unit tests for Solar Sentinel pure-Python model and visuals builders."""

import importlib.util
import json
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "solar_sentinel"


def _load_pkg():
    pkg = types.ModuleType("solar_sentinel_testpkg")
    pkg.__path__ = [str(ROOT)]
    sys.modules["solar_sentinel_testpkg"] = pkg
    out = {}
    for name in ("model", "visuals"):
        spec = importlib.util.spec_from_file_location(
            f"solar_sentinel_testpkg.{name}", ROOT / f"{name}.py"
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"solar_sentinel_testpkg.{name}"] = mod
        spec.loader.exec_module(mod)
        out[name] = mod
    return out["model"], out["visuals"]


M, V = _load_pkg()

IDS = dict(M.DEFAULT_IDS)
CFG = dict(M.DEFAULTS)
NOW = datetime(2026, 12, 24, 14, 0, tzinfo=M.ZONE)


def make_x(
    minute=840,
    soc=90,
    pv=2500,
    raw=700,
    rem=6000,
    tom=20000,
    heater=0,
    used=4500,
    predawn=False,
    sunrise=300,
    sunset=1140,
    fpow=None,
):
    return {
        "minute": minute,
        "soc": soc,
        "pv": pv,
        "raw": raw,
        "steady": raw,
        "rem": rem,
        "tom": tom,
        "heater": heater,
        "used": used,
        "predawn": predawn,
        "sunrise": sunrise,
        "sunset": sunset,
        "grid": 0,
        "fpow": fpow,
    }


def test_cold_start():
    p = M.train({}, IDS, CFG, NOW)
    assert p["counts"] == [0] * 24
    assert p["base"] is None
    assert p["factor"] == 1
    assert p["shape"] is None
    assert p["shapeSource"] == "default"
    assert p["cycle"] == 0  # no heater history -> don't assume 4.5 kWh geyser
    res = M.calculate(make_x(), CFG, p)
    assert res["expected"]["ok"] is True
    assert 0 <= res["expected"]["low"] <= 100


def test_predawn():
    p = M.train({}, IDS, CFG, NOW)
    x = make_x(minute=180, soc=40, pv=0, rem=18000, tom=20000, predawn=True)
    res = M.calculate(x, CFG, p)
    assert res["expected"]["ok"] is True
    assert res["expected"]["low"] > CFG["goal"]
    st = M.surplus_table(x, CFG, p)
    assert all(v == 0 for v in st.values())


def test_missing_forecast():
    p = M.train({}, IDS, CFG, NOW)
    x = make_x(minute=840, soc=60, pv=1500, rem=0, tom=0, fpow=None)
    res = M.calculate(x, CFG, p)
    assert res["expected"]["low"] >= 0
    st = M.surplus_table(x, CFG, p)
    assert isinstance(st["1h"], int) and st["1h"] >= 0


def test_throttled_pv_surplus_and_gauges():
    p = M.train({}, IDS, CFG, NOW)
    x_full = make_x(minute=720, soc=95, pv=3200, rem=12000, fpow=3300)
    x_curt = make_x(minute=720, soc=95, pv=900, rem=12000, fpow=3300)

    tr_full, tr_curt = {}, {}
    r_full = M.calculate(x_full, CFG, p, trace=tr_full)
    r_curt = M.calculate(x_curt, CFG, p, trace=tr_curt)

    st_full = M.surplus_table(x_full, CFG, p, trace=tr_full)
    st_curt = M.surplus_table(x_curt, CFG, p, trace=tr_curt)
    # Curtailed PV must NOT collapse the 1h/2h/4h budget to 0
    assert st_curt["1h"] >= 1000
    assert abs(st_curt["1h"] - st_full["1h"]) <= 300

    g_curt = V.surplus_gauges(x_curt, CFG, p, st_curt, res=r_curt, traces=tr_curt)
    assert (
        g_curt["pv_surplus_now"]["pv_expected_w"] > 3300
    )  # from the remaining-today curve, not fpow/live PV
    assert g_curt["pv_surplus_now"]["pv_live_w"] == 900
    assert g_curt["budget"]["label"] == "Forecast surplus budget"
    # PV Surplus Now is forecast-based too: same with throttled or unthrottled live PV
    g_full = V.surplus_gauges(x_full, CFG, p, st_full, res=r_full, traces=tr_full)
    assert g_curt["pv_surplus_now"]["w"] == g_full["pv_surplus_now"]["w"] > 2000
    assert g_curt["pv_surplus_now"]["pv_live_w"] == 900
    assert g_curt["spare_1h"]["w"] == st_curt["1h"]


def test_flat_load_and_no_geyser_training():
    day0 = datetime(2026, 12, 24, 0, 0, tzinfo=M.ZONE)
    load_rows = []
    for d in range(1, 15):
        for h in range(24):
            t = (day0 - timedelta(days=d) + timedelta(hours=h)).timestamp()
            load_rows.append({"start": t, "min": 700, "max": 700, "mean": 700})
    p = M.train({IDS["load"]: load_rows}, IDS, CFG, NOW)
    assert all(c == 14 for c in p["counts"])
    assert p["base"] == 700
    assert p["nights"] >= 10
    assert p["cycle"] == 0


def test_learned_shape_excludes_throttled_hours():
    day0 = datetime(2026, 12, 24, 0, 0, tzinfo=M.ZONE)
    rows = {IDS["pv"]: [], IDS["soc"]: []}
    for d in range(1, 15):
        for h in range(24):
            t = (day0 - timedelta(days=d) + timedelta(hours=h)).timestamp()
            base_pv = M.DEFAULT_SHAPE[h] * 1.2
            throttled = h in (11, 12, 13) and d % 3 == 0
            pv = base_pv * 0.3 if throttled else base_pv
            rows[IDS["pv"]].append({"start": t, "mean": pv, "min": pv, "max": pv})
            rows[IDS["soc"]].append(
                {"start": t, "mean": 80, "min": 70, "max": 89 if throttled else 80}
            )
    p = M.train(rows, IDS, CFG, NOW)
    assert p["shapeSource"] == "learned"
    assert p["shape"] is not None
    assert p["shapeCounts"][12] == 10  # 4 of 14 days throttled -> excluded
    assert abs(p["shape"][12] - round(M.DEFAULT_SHAPE[12] * 1.2)) <= 2
    sp = V.shape_payload(p)
    assert sp["source"] == "learned" and len(sp["learned"]) == 24


def test_series_size_and_scenario_parity():
    p = M.train({}, IDS, CFG, NOW)
    x = make_x(minute=840, soc=90, pv=2500, rem=6000)
    traces = {}
    res = M.calculate(x, CFG, p, trace=traces)
    s15 = V.build_series(x, CFG, p, NOW, res=res, traces=traces, step=15)
    assert s15 is not None
    assert (
        len(s15["t"])
        == len(s15["soc"]["expected"])
        == len(s15["soc"]["cautious"])
        == len(s15["soc"]["optimistic"])
    )
    assert abs(min(s15["soc"]["cautious"]) - res["cautious"]["low"]) < 1.0
    assert abs(min(s15["soc"]["optimistic"]) - res["optimistic"]["low"]) < 1.0
    payload_bytes = len(json.dumps(s15, separators=(",", ":")))
    assert payload_bytes < 4500


def test_best_windows():
    p = M.train({}, IDS, CFG, NOW)
    x = make_x(minute=840, soc=90, pv=2500, rem=6000)

    wins = V.best_windows(x, CFG, p, now=NOW)
    assert len(wins) >= 1
    assert wins[0]["avg_surplus_w"] >= 500
    assert wins[0]["end"] > wins[0]["start"]


def test_validate_backwards_compat():
    legacy = {k: v for k, v in CFG.items() if k not in M.OPTIONAL_SETTINGS}
    M.validate(IDS, legacy)  # must not raise
    M.validate(IDS, CFG)


def test_predawn_series_timestamps_match_today():
    pre_now = datetime(2026, 12, 24, 3, 0, tzinfo=M.ZONE)
    p = M.train({}, IDS, CFG, pre_now)
    x = make_x(minute=180, soc=40, pv=0, rem=18000, tom=20000, predawn=True)
    s = V.build_series(x, CFG, p, pre_now, step=15)
    assert s is not None
    assert s["t"][0] == int(pre_now.timestamp())
    assert s["marks"]["sunrise"] == int(
        datetime(2026, 12, 24, 5, 0, tzinfo=M.ZONE).timestamp()
    )


# ---- v3.7.2 forecast-based surplus ----


def test_surplus_battery_full_low_load_throttled_pv_large_surplus():
    p = M.train({}, IDS, CFG, NOW)
    throttled = make_x(minute=720, soc=95, pv=300, raw=400, rem=12000, fpow=3300)
    unthrottled = make_x(minute=720, soc=95, pv=3400, raw=400, rem=12000, fpow=3300)
    st_t = M.surplus_table(throttled, CFG, p)
    st_u = M.surplus_table(unthrottled, CFG, p)
    assert st_t == st_u  # live PV never changes the budget
    assert set(st_t) == {"30m", "1h", "2h", "3h", "4h", "sunset"}
    assert st_t["30m"] >= 2000 and st_t["1h"] >= 2000
    assert st_t["sunset"] > 0
    assert all(v % 10 == 0 and v >= 0 for v in st_t.values())
    _, d = M.surplus_detail(throttled, CFG, p)
    assert d["source"] == "remaining_today" and d["battery_topup_wh"] == 0
    assert abs(d["curve_remaining_wh"] - 12000) <= 50


def test_surplus_late_afternoon_little_forecast_small():
    p = M.train({}, IDS, CFG, NOW)
    noon = M.surplus_table(make_x(minute=720, soc=95, pv=300, rem=12000), CFG, p)
    late = M.surplus_table(
        make_x(minute=990, soc=95, pv=500, rem=1500, fpow=900), CFG, p
    )
    assert late["sunset"] == 0
    assert late["1h"] < noon["1h"]
    assert late["30m"] < noon["30m"]


def test_surplus_night_and_predawn_zero():
    p = M.train({}, IDS, CFG, NOW)
    for x in (
        make_x(minute=1260, soc=80, pv=0, rem=0),
        make_x(minute=180, soc=40, pv=0, rem=18000, predawn=True),
        make_x(minute=1140, soc=80, pv=0, rem=0),
    ):
        st, d = M.surplus_detail(x, CFG, p)
        assert all(v == 0 for v in st.values())
        assert d["source"] == "night"
        g = V.surplus_gauges(x, CFG, p, st)
        assert g["pv_surplus_now"]["w"] == 0 and g["spare_1h"]["w"] == 0


def test_surplus_missing_forecast_graceful():
    p = M.train({}, IDS, CFG, NOW)
    x = make_x(minute=720, soc=95, pv=3000, rem=0, fpow=None)
    st, d = M.surplus_detail(x, CFG, p)
    assert all(v == 0 for v in st.values())
    assert d["source"] == "unavailable" and d["available"] is False
    g = V.surplus_gauges(x, CFG, p, st)
    assert g["budget"]["detail"]["source"] == "unavailable"
    # Remaining-today missing but forecast power now present: degrade to that forecast
    st2, d2 = M.surplus_detail(
        make_x(minute=720, soc=95, pv=300, rem=0, fpow=3000), CFG, p
    )
    assert d2["source"] == "forecast_power_now" and st2["1h"] > 0


def test_surplus_reserves_battery_topup_and_learned_factor():
    p = M.train({}, IDS, CFG, NOW)
    low = M.surplus_table(make_x(minute=720, soc=50, pv=3000, rem=12000), CFG, p)
    full = M.surplus_table(make_x(minute=720, soc=95, pv=3000, rem=12000), CFG, p)
    assert low["sunset"] < full["sunset"]
    assert low["30m"] == 0  # near-term net solar goes to charging the battery
    p2 = dict(p, factor=0.8)
    scaled = M.surplus_table(make_x(minute=720, soc=95, pv=3000, rem=12000), CFG, p2)
    assert scaled["1h"] < full["1h"]
    _, d = M.surplus_detail(make_x(minute=720, soc=95, pv=3000, rem=12000), CFG, p2)
    assert d["scaled_remaining_wh"] == 9600


def test_surplus_units_average_watts():
    p = M.train({}, IDS, CFG, NOW)
    _, d = M.surplus_detail(make_x(minute=720, soc=95, pv=3000, rem=12000), CFG, p)
    for row in d["horizons"].values():
        if row["minutes"]:
            avg = row["surplus_wh"] * 60 / row["minutes"]
            assert 0 <= avg - row["w"] < 10.5 or row["w"] == CFG["inverterLimit"]


def test_what_if_removed():
    import inspect

    assert not hasattr(V, "what_if")
    params = inspect.signature(M.calculate).parameters
    assert "extra_at" not in params and "soc0" not in params
    root = ROOT
    for name in ("sensor.py", "services.yaml", "visuals.py", "www/solar-sentinel.js"):
        text = (root / name).read_text().lower()
        assert "what_if" not in text and "whatif" not in text.replace(
            "show_whatif", ""
        ), name


def test_partial_shape_marked_default_uses_default_shape():
    p = M.train({}, IDS, CFG, NOW)
    part = [0, 0, 0, 0, 0, 0, 0, 500, 0, 0, 0, 0, 4000, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    x = make_x(minute=720, soc=95, pv=300, raw=400, rem=12000, fpow=3300)
    base, _ = M.surplus_detail(x, CFG, dict(p, shape=None, shapeSource="default"), {})
    partial, _ = M.surplus_detail(
        x, CFG, dict(p, shape=part, shapeSource="default"), {}
    )
    learned, _ = M.surplus_detail(
        x, CFG, dict(p, shape=part, shapeSource="learned"), {}
    )
    assert partial == base
    assert learned != base
    assert M.active_shape(dict(p, shape=part, shapeSource="default")) == list(
        M.DEFAULT_SHAPE
    )
    legacy = dict(p, shape=part)
    legacy.pop("shapeSource")
    assert M.active_shape(legacy) == part


def test_best_windows_ignore_throttled_live_pv():
    p = M.train({}, IDS, CFG, NOW)
    starts = []
    for pv in (300, 3500):
        x = make_x(minute=660, soc=95, pv=pv, raw=400, rem=14000, fpow=3300)
        tr = {}
        M.calculate(x, CFG, p, trace=tr)
        wins = V.best_windows(x, CFG, p, traces=tr)
        starts.append(wins[0]["start_min"] if wins else None)
    assert starts[0] == starts[1] == 660


def _learned():
    p = M.train({}, IDS, CFG, NOW)
    return dict(p, base=675, home=[675] * 24, cycle=4500, heatAt=780, heaterW=3000)


def test_v4_late_sunset_and_load_limits():
    p = _learned()
    x = make_x(minute=1070, sunset=1080, raw=1000, pv=1000, rem=500)
    table, d = M.surplus_detail(x, CFG, p)
    assert d["horizons"]["sunset"]["minutes"] == 10
    assert table["1h"] == table["30m"] == 0
    assert not M.can_run(x, CFG, p, 2000, 60)["ok"]
    c = dict(CFG, inverterLimit=3000)
    x = make_x(minute=780, raw=700, pv=5000, rem=20000, tom=30000)
    assert M.surplus_table(x, c, p)["1h"] == 2300
    assert not M.can_run(x, c, p, 2301, 60)["ok"]
    assert M.can_run(x, c, p, 2300, 60)["ok"]
    assert not M.can_run(x, c, p, -1, 60)["ok"]
    assert not M.can_run(x, c, p, 1, 0.5)["ok"]
    assert not M.can_run(make_x(minute=240, predawn=True), c, p, 200, 720)["ok"]


def test_v4_every_offer_fits():
    p = _learned()
    for x in [
        make_x(minute=840, raw=700, pv=700, rem=0, fpow=4000),
        make_x(minute=780, raw=700, pv=5000, rem=20000, tom=30000),
        make_x(minute=1070, sunset=1080, raw=1000, pv=1000, rem=500),
        make_x(minute=600, soc=88, raw=900, pv=3600, used=0, rem=29000),
        make_x(minute=850, raw=950, pv=4500, rem=12500, used=None),
    ]:
        table, d = M.surplus_detail(x, CFG, p)
        for k, w in table.items():
            if w:
                n = d["horizons"][k]["minutes"]
                assert M.can_run(x, CFG, p, w, n)["ok"]
        if x["fpow"]:
            tr = {}
            M.calculate(x, CFG, p, trace=tr)
            assert tr["expected"][15][2] == 4000 and table["1h"] > 0


def test_v4_heat_and_charge_limits():
    p = _learned()
    x = make_x(minute=1200, soc=80, pv=0, rem=0)
    done = M.calculate(x, CFG, p)
    unknown = M.calculate(dict(x, used=None), CFG, p)
    assert done["expected"]["low"] == unknown["expected"]["low"]
    assert (
        unknown["heat"]["uncertain"]
        and unknown["cautious"]["low"] < done["cautious"]["low"]
    )
    assert M.heating(dict(x, used=401), p)["remaining"] == 4099
    x = make_x(minute=780, raw=700, heater=3000, pv=3000, used=500, soc=80)
    assert not M.time_to_full(x, CFG, M.calculate(x, CFG, p))["charging"]
    x = make_x(minute=720, soc=50, raw=700, pv=5000, rem=25000)
    assert M.calculate(x, dict(CFG, chargeLimit=1000), p)["expected"]["one"] < 55


def test_v4_shape_coverage_and_window_consistency():
    midnight = NOW.replace(hour=0)
    rows = {IDS["pv"]: [], IDS["soc"]: []}
    for d in (1, 2, 3):
        for h in (0, 1, 2, 3, 4, 21, 22, 23, 12):
            start = (midnight - timedelta(days=d) + timedelta(hours=h)).timestamp()
            rows[IDS["pv"]].append(dict(start=start, mean=500 if h == 12 else 0))
            rows[IDS["soc"]].append(dict(start=start, max=60))
    assert M.train(rows, IDS, CFG, NOW)["shapeSource"] == "default"
    wins = V.best_windows(
        make_x(minute=940, sunset=1080, pv=700, rem=7000), CFG, _learned()
    )
    assert wins and all(w["min_surplus_w"] <= w["avg_surplus_w"] for w in wins)


def test_v4_night_scoring_and_bounded_calibration():
    import importlib

    learning = importlib.import_module("solar_sentinel_testpkg.learning")
    x = make_x(minute=1320, soc=80, pv=0, rem=0, raw=1500)
    tr = {}
    p = _learned()
    result = M.calculate(x, CFG, p, trace=tr)
    assert tr["typical"][359] > tr["expected"][359][1]
    data = {}
    for day in range(9):
        for offset in range(841):
            current = dict(
                x, minute=(1320 + offset) % 1440, soc=70, grid=150 if day == 0 else 0
            )
            learning.overnight(data, day * 1440 + offset, current, result, tr, p)
        if day == 6:
            assert learning.adjustment(data, CFG) == 0
    report = learning.report(data)
    assert report["total"] == 9 and report["samples"] == 8
    assert report["typicalRise"]["n"] == 8 and report["expectedLow"]["n"] == 8
    assert -150 <= learning.adjustment(data, CFG) < 0
    assert learning.adjustment(data, dict(CFG, adaptive=False)) == 0


def test_solar_selector_uses_only_completed_paired_days_and_switches_back():
    day = int(NOW.replace(hour=0).timestamp())
    rows = {k: [] for k in IDS.values()}
    history = {}
    for d in range(1, 6):
        for hour in (8, 9, 10, 11, 12):
            t = day - 86400 * d + 3600 * hour
            for k, v in [
                ("pv", 800),
                ("soc", 88 if hour == 11 else 60),
                ("forecastPower", 1000),
                ("load", 600),
            ]:
                if k == "pv" and hour == 12:
                    continue
                rows[IDS[k]].append(dict(start=t, min=v, max=v, mean=v))
            history[str(t)] = {"today": [1000, 800], "evening": [1000, 800]}
        p = M.train(rows, IDS, CFG, NOW, history)
        assert p["solarAccuracy"]["days"] == d and p["solarAccuracy"]["hours"] == 3 * d
        assert p["factor"] == (1 if d < 5 else 0.8)
    assert p["solarAccuracy"]["original"] == 25
    assert p["solarAccuracy"]["adaptive"] == 0
    assert p["solarAccuracy"]["selected"] == "adaptive"
    assert (
        M.train(rows, IDS, CFG, NOW + timedelta(days=14), history)["solarAccuracy"][
            "days"
        ]
        == 0
    )
    for v in history.values():
        v["today"] = [800, 640]
        v["evening"] = [800, 640]
    p = M.train(rows, IDS, CFG, NOW, history)
    assert p["factor"] == 1 and p["solarAccuracy"]["selected"] == "original"
    for v in history.values():
        v["today"] = [800, 800]
        v["evening"] = [800, 800]
    assert M.train(rows, IDS, CFG, NOW, history)["factor"] == 1


def test_predictions_frozen_in_advance_and_manual_margin_excluded():
    p = M.train({}, IDS, CFG, NOW)
    p["solarAccuracy"]["learned"] = 0.8
    saved = {"1": {}}
    now = NOW.replace(hour=8, minute=45)
    x = dict(make_x(minute=525, rem=15000), rem_known=True, tom_known=True)
    M.record_solar(saved, now, x, p, dict(CFG, weather=50))
    key = str(int(now.replace(hour=9, minute=0).timestamp()))
    assert list(saved) == [key]
    original, adaptive = saved[key]["today"]
    curve = M.forecast_daylight_curve(x, CFG, p)[0]
    assert original == round(sum(curve[15:75]) / 60, 2)
    assert abs(adaptive - original * 0.8) < 0.02
    M.record_solar(
        saved, now + timedelta(hours=1), dict(x, minute=585, rem=8000), p, CFG
    )
    assert saved[key]["today"] == [original, adaptive]
    evening = now.replace(hour=20, minute=0)
    M.record_solar(saved, evening, dict(x, minute=1200), p, CFG)
    pairs = [v["evening"] for k, v in saved.items() if "evening" in v]
    assert abs(sum(a for a, b in pairs) - x["tom"]) < 1
    assert abs(sum(b for a, b in pairs) - x["tom"] * 0.8) < 1
    assert all(int(k) > evening.timestamp() for k in saved if "evening" in saved[k])
    assert json.loads(json.dumps(saved)) == saved


def test_selected_forecast_applies_once_across_views_and_budgets():
    p = dict(M.train({}, IDS, CFG, NOW), factor=0.8)
    c = dict(CFG, weather=90)
    x = dict(make_x(minute=540, rem=15000), rem_known=True, tom_known=True)
    f = M.calculate(x, c, p)
    outlook = M.tomorrow_outlook(x, p, c, f)
    assert outlook["solar_kwh"] == 14.4 and outlook["remaining_kwh"] == 10.8
    assert M.surplus_detail(x, c, p)[1]["curve_remaining_wh"] == 10800
    raw = dict(p, factor=1)
    scaled = dict(x, rem=x["rem"] * 0.8, tom=x["tom"] * 0.8)
    assert M.calculate(scaled, c, raw)["expected"] == f["expected"]
    assert M.can_run(scaled, c, raw, 500, 60) == M.can_run(x, c, p, 500, 60)
    assert (
        M.tomorrow_outlook(dict(x, predawn=True, minute=10), p, c, f)["remaining_kwh"]
        == 10.8
    )
    assert M.tomorrow_outlook(dict(x, minute=1200), p, c, f)["remaining_kwh"] == 0
    zero = dict(x, rem=0, fpow=1500)
    assert not any(M.forecast_daylight_curve(zero, c, p)[0])
    assert M.tomorrow_outlook(dict(zero, rem_known=False), p, c, f)["remaining_kwh"] > 0
    assert M.tomorrow_outlook(dict(x, tom_known=False), p, c, f)["solar_kwh"] is None


def morning(**updates):
    x = make_x(
        minute=540,
        soc=48,
        pv=2803,
        raw=3561,
        rem=20884,
        tom=24693,
        used=0,
        sunrise=293,
        sunset=1133,
    )
    x.update(
        breaker=False, ranToday=False, autoRun=False, heater_known=True, pv_known=True
    )
    return dict(x, **updates)


def test_0900_aircon_cutoff_and_earliest_start():
    p = M.train({}, IDS, CFG, NOW)
    for steady in (761, 3561):
        trace = {}
        result = M.calculate(morning(steady=steady), CFG, p, trace=trace)
        assert result["reduce_in"] == 23
        assert result["next_w"] == 761
        assert result["heat"]["noDelayMinutes"] == 0
        assert result["heat"]["ifReducedNow"] == 767
        assert result["planned"]["ok"] and result["planned"]["low"] >= 25
        assert (
            result["planned"]["geyser_start"] == 795
            and result["planned"]["geyser_end"] == 885
        )
        assert not result["expected"]["geyser_ok"]
        assert not any(row[4] for row in trace["expected"])
        assert trace["planned"][795 - 541] >= 90 and trace["planned"][795 - 540] < 90
    sunny = M.calculate(morning(rem=28000), CFG, p)
    assert sunny["heat"]["noDelayMinutes"] == 21
    assert sunny["reduce_in"] == 173
    assert sunny["heat"]["ifReducedNow"] == 720
    assert sunny["planned"]["geyser_end"] <= 1020


def test_noon_check_and_exactly_one_cycle():
    p = M.train({}, IDS, CFG, NOW)
    for soc in (89.5, 90):
        tr = {}
        r = M.calculate(
            morning(minute=720, soc=soc, raw=750, steady=750), CFG, p, trace=tr
        )
        assert r["expected"]["geyser_start"] == 720
        assert [row[0] for row in tr["expected"] if row[4]] == list(range(720, 810))
        assert sum(row[4] for row in tr["expected"]) / 60 == 4500
    # No new crossing if the missing noon check is followed by a steady high reading.
    r = M.calculate(morning(minute=721, soc=90, raw=700, steady=700, pv=5000), CFG, p)
    assert r["expected"]["geyser_start"] is None and not r["planned"]["ok"]
    r = M.calculate(morning(minute=720, soc=89, raw=700, steady=700, pv=5000), CFG, p)
    assert r["expected"]["geyser_start"] > 720


def test_late_or_missing_start_cannot_approve_load_even_with_overnight_charge():
    p = M.train({}, IDS, CFG, NOW)
    c = dict(CFG, capacity=100, goal=21)
    x = morning(soc=55, raw=800, steady=800, rem=12000)
    r = M.calculate(x, c, p)
    assert r["expected"]["low"] > c["goal"] and not r["expected"]["ok"]
    assert r["reduce_in"] == 0 and not r["planned"]["geyser_ok"]
    assert not any(M.surplus_table(x, c, p).values())
    assert not M.can_run(x, c, p, 100, 15)["ok"]
    for minute in (929, 930, 958, 959):
        late = morning(minute=minute, soc=89.99, pv=5000, raw=700, steady=700, rem=9000)
        # The current level already exceeds 89. No crossing.
        assert M.calculate(late, c, p)["expected"]["geyser_start"] is None
        late.update(soc=88.99)
        e = M.calculate(late, c, p)["expected"]
        assert e["geyser_start"] == (minute + 1 if minute < 959 else None)
        assert e["geyser_ok"] == (minute == 929)
    assert (
        M.calculate(morning(minute=960), CFG, p)["heat"]["state"] == "No run recorded"
    )


def test_actual_helpers_manual_timer_and_reboot():
    p = M.train({}, IDS, CFG, NOW)
    x = morning(breaker=True, heater=3000, breakerAge=15, used=4500)
    tr = {}
    r = M.calculate(x, CFG, p, trace=tr)
    assert r["heat"]["scheduled"] and r["heat"]["activeMinutes"] == 30
    assert sum(row[4] for row in tr["expected"][:60]) / 60 == 1500
    x.update(minute=750, ranToday=True, autoRun=True, breakerAge=30)
    r = M.calculate(x, CFG, p, trace=tr)
    assert not r["heat"]["scheduled"] and r["heat"]["activeMinutes"] == 60
    assert sum(row[4] for row in tr["expected"]) / 60 == 3000
    assert M.calculate(dict(x, breakerAge=91), CFG, p)["heat"]["blocked"]
    assert M.calculate(dict(x, minute=1000), CFG, p)["heat"]["state"] == "Late run"
    x.update(breaker=False, heater=0, autoRun=False, used=0)
    assert M.calculate(x, CFG, p)["heat"]["state"] == "Check run"
    assert M.schedule(dict(x, autoRun=True), CFG, p)["blocked"]
    assert M.schedule(dict(x, autoRun=True, autoSeen=True, heater=3000), CFG, p)[
        "blocked"
    ]
    x.update(autoSeen=True, ranToday=False, minute=1030)
    assert M.calculate(x, CFG, p)["heat"]["state"] == "Run recorded"


def test_forecast_samples_capture_partial_daylight_without_night_hours():
    p = M.train({}, IDS, CFG, NOW)
    p["solarAccuracy"]["learned"] = 0.8
    saved = {}
    for hour in (2, 4, 17, 18):
        x = dict(
            make_x(minute=hour * 60 + 45, sunrise=325, sunset=1100, predawn=hour < 5),
            rem_known=True,
        )
        M.record_solar(saved, NOW.replace(hour=hour, minute=45), x, p, CFG)
    assert set(saved) == {str(int(NOW.replace(hour=h).timestamp())) for h in (5, 18)}
    for pair in saved.values():
        original, adaptive = pair["today"]
        assert 0 < adaptive <= original <= CFG["pvPeak"] * 35 / 60


def test_missing_helper_does_not_credit_manual_energy_as_daily_run():
    p = M.train({}, IDS, CFG, NOW)
    x = morning(minute=720, soc=90, used=4500, ranToday=None)
    heat = M.schedule(x, CFG, p)
    assert heat["unverified"] and heat["scheduled"]
    assert not M.schedule(dict(x, autoSeen=True), CFG, p)["scheduled"]


def test_load_service_does_not_approve_overnight_extension_into_daylight():
    p = M.train({}, IDS, CFG, NOW)
    for minute in (1380, 15):
        x = make_x(minute=minute, predawn=minute < 300, pv=0)
        until_rise = (300 - minute) % 1440
        assert M.can_run(x, CFG, p, 100, until_rise)["morning_soc"] is not None
        result = M.can_run(x, CFG, p, 100, until_rise + 1)
        assert not result["ok"] and "sunrise" in result["message"]


def test_chart_aligns_power_to_interval_start_and_charge_to_interval_end():
    x = morning()
    p = M.train({}, IDS, CFG, NOW)
    traces = {}
    res = M.calculate(x, CFG, p, trace=traces)
    tr = traces["expected"]
    for length, offsets in ((1, [0, 1]), (15, [0, 15]), (17, [0, 15, 17])):
        sample = {k: v[:length] for k, v in traces.items()}
        series = V.build_series(x, CFG, p, NOW.replace(hour=9), res, sample)
        assert [(t - series["t"][0]) // 60 for t in series["t"]] == offsets
        assert all(len(s) == len(offsets) for s in series["soc"].values())
        assert series["soc"]["expected"][-1] == round(tr[length - 1][1], 1)
        if length == 17:
            assert series["pv_w"][1] == round(tr[15][2])
            assert series["soc"]["expected"][1] == round(tr[14][1], 1)


def test_held_load_scoring_credits_observations_before_reduction_only():
    import importlib

    learning = importlib.import_module("solar_sentinel_testpkg.learning")
    row = dict(clean=True, imported=False, risk=False, rise=420)
    for label in ("expected", "typical"):
        for suffix in ("4", "Rise", "Low"):
            row[label + suffix] = 1.5
    nights = [dict(row, reduced=t) for t in (360, 400, 430, False)]
    report = learning.report({"nights": nights})
    assert report["expected4"]["n"] == 3
    assert report["expectedRise"]["n"] == 2
    assert report["expectedLow"]["n"] == 1
    assert report["typicalLow"]["n"] == 4


def test_solar_mode_is_shared_independent_of_adaptive_load_and_safe_before_training():
    for invalid in ("ha", "", True, 1, {}, None):
        try:
            M.validate(IDS, dict(CFG, solarMode=invalid))
        except ValueError as exc:
            assert "solarMode" in str(exc)
        else:
            raise AssertionError(f"Unexpected solar mode accepted {invalid!r}")

    adaptive = dict(CFG, solarMode="adaptive", adaptive=False)
    M.validate(IDS, adaptive)
    untrained = M.train({}, IDS, adaptive, NOW)
    assert untrained["solarAccuracy"]["mode"] == "adaptive"
    assert untrained["solarAccuracy"]["selected"] == "original"
    assert untrained["factor"] == 1
    start = int(NOW.replace(hour=0).timestamp())
    rows = {id_: [] for id_ in IDS.values()}
    for d in range(1, 6):
        for h in (10, 11, 12):
            ts = start - d * 86400 + h * 3600
            for k, v in (("pv", 800), ("soc", 65), ("forecastPower", 1000)):
                rows[IDS[k]].append(dict(start=ts, min=v, mean=v, max=v))
    trained = M.train(rows, IDS, adaptive, NOW)
    assert trained["factor"] == 0.8
    assert trained["solarAccuracy"]["selected"] == "adaptive"
    assert trained["solarAccuracy"]["automatic"] == "original"
    assert trained["solarSpread"] == 0.12
    # A preview or switch back to automatic must not mutate the shared snapshot.
    auto = M.with_solar_mode(trained, CFG)
    assert auto["factor"] == 1 and auto["solarSpread"] == 0.3
    assert trained["factor"] == 0.8
    assert trained["solarAccuracy"]["selected"] == "adaptive"
    history = {str(r["start"]): {"today": [1000, 800]} for r in rows[IDS["pv"]]}
    forced = M.train(rows, IDS, dict(CFG, solarMode="original"), NOW, history)
    assert forced["factor"] == 1
    assert forced["solarAccuracy"]["automatic"] == "adaptive"
    assert forced["solarAccuracy"]["selected"] == "original"
    assert forced["solarAccuracy"]["adaptive"] == 0
    assert M.with_solar_mode(forced, CFG)["factor"] == 0.8


def test_tomorrow_peak_uses_full_day_shape_even_before_sunrise():
    p = M.train({}, IDS, CFG, NOW)
    shape = [0] * 24
    shape[4], shape[9], shape[15] = 9000, 1000, 3000
    profile = dict(p, factor=0.8, shapeSource="learned", shape=shape)
    settings = dict(CFG, weather=50)
    result = {"expected": {"morning_full": None}}

    def outlook(**changes):
        x = dict(make_x(tom=10000), **changes)
        return M.tomorrow_outlook(x, profile, settings, result)

    assert outlook()["solar_kwh"] == 4
    assert outlook()["peak_kw"] == 3
    assert outlook(predawn=True, minute=30, rem=2500)["peak_kw"] == 3
    assert outlook(tom=0)["peak_kw"] == 0
    assert outlook(tom=None)["peak_kw"] is None
    assert outlook(tom_known=False)["peak_kw"] is None
    assert outlook(sun_missing=True)["peak_kw"] is None
    settings["pvPeak"] = 2400
    assert outlook()["peak_kw"] == 2.4


def test_manual_heating_counts_once_but_can_still_auto_start():
    p = M.train({}, IDS, CFG, NOW)
    x = morning(
        minute=943,
        raw=894,
        steady=894,
        soc=83,
        pv=2734,
        rem=6050,
        metered_wh=2250,
        used=2250,
    )
    fc = M.calculate(x, CFG, p)
    assert fc["heat"]["state"] == "Heating recorded"
    assert not fc["heat"]["scheduled"] and fc["expected"]["geyser_ok"]
    assert fc["heat"]["remaining"] == 0
    assert M.schedule(dict(x, metered_wh=249), CFG, p)["scheduled"]
    assert M.schedule(dict(x, metered_wh=0, meter_estimated=True), CFG, p)["scheduled"]
    assert M.schedule(dict(x, minute=1030), CFG, p)["state"] == "Heating recorded"
    noon = dict(x, minute=720, soc=90)
    assert M.calculate(noon, CFG, p)["expected"]["geyser_start"] == 720
    assert (
        M.calculate(dict(noon, ranToday=True), CFG, p)["expected"]["geyser_start"]
        is None
    )


def test_hourly_solar_ceiling_uses_sustained_generation():
    rows = {IDS["pv"]: [], IDS["soc"]: []}
    for d in range(1, 8):
        t = (
            NOW.replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=d)
        ).timestamp()
        rows[IDS["pv"]].append(dict(start=t, mean=4091 if d < 7 else 6100, max=7100))
        rows[IDS["soc"]].append(dict(start=t, max=70 if d < 7 else 90))
    p = M.train(rows, IDS, CFG, NOW)
    assert p["hourlyMax"][9] == 4091 and p["hourlyMax"][10] is None
    x = morning(minute=1091, tom=95000)
    tr = {}
    fc = M.calculate(x, CFG, p, trace=tr)
    assert all(row[2] == 4091 for row in tr["expected"] if 1980 <= row[0] < 2040)
    curve, _, wh = M.forecast_daylight_curve(dict(x, minute=540, rem=95000), CFG, p)
    assert max(curve[:60]) == 4091 and wh == sum(curve) / 60
    assert M.tomorrow_outlook(x, p, CFG, fc)["solar_kwh"] < 95
