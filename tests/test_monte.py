"""Regression and timing checks for the optional Monte Carlo engine."""

import importlib
from copy import deepcopy
from time import perf_counter

from test_model import M, CFG, IDS, NOW, morning

mc = importlib.import_module(M.__package__ + ".monte")


def forecast(x, scale=1.0, n=40, settings=None, profile=None):
    c = {**CFG, **(settings or {})}
    p = profile or M.train({}, IDS, c, NOW)
    traces = {}
    fc = M.calculate(x, c, p, trace=traces)
    before = deepcopy((x, c, p, fc, traces))
    result = mc.simulate(x, c, p, fc, traces, seed=357, paths=n, scale=scale)
    assert before == (x, c, p, fc, traces)
    return fc, traces, result


def test_zero_noise_tracks_minute_model_even_at_threshold_crossings():
    for x in (
        morning(),
        morning(rem=28000),
        morning(minute=720, soc=89.5),
        morning(minute=720, soc=89),
        morning(minute=721, soc=90, raw=750, steady=750, pv=7000),
        morning(minute=930, soc=90),
        morning(minute=1403, soc=64, autoSeen=True),
        morning(minute=180, predawn=True, soc=36),
    ):
        fc, traces, r = forecast(x, 0, 2)
        assert r["cut"] == fc["reduce_in"]
        assert r["feasible"] == fc["planned"]["ok"]
        assert r["success"] == 100 * fc["expected"]["ok"]
        assert r["low"] == r["median"] == r["high"]
        if fc["heat"]["scheduled"]:
            assert r["heating"] == 100 * fc["expected"]["geyser_ok"]
        for t, v in zip(r["t"][1:], r["median"][1:], strict=True):
            assert abs(v - max(0, traces["expected"][t - r["start"] - 1][1])) < 0.051


def test_reproducibility_partial_interval_and_joint_event():
    x = morning(minute=1212, soc=78, raw=930, steady=930, ranToday=True, autoSeen=True)
    fc, _, r = forecast(x)
    assert r == forecast(x)[2]
    assert r["full"] is None and r["heating"] is None
    assert r["success"] <= min(r["reserve"], r["gridFree"])
    assert r["start"] == r["t"][0] == 1212 and r["t"][-1] == 2160
    assert r["low"][0] == r["median"][0] == r["high"][0] == 78
    assert all(
        0 <= lo <= mid <= hi <= 90
        for lo, mid, hi in zip(r["low"], r["median"], r["high"], strict=True)
    )
    assert max(r["high"][i] - v for i, v in enumerate(r["low"])) > 1
    assert r["options"][-1] == [948, r["success"]]
    assert (
        dict(r["options"])[r["cut"] if r["cut"] is not None else 948]
        == r["planSuccess"]
    )
    assert r["cut"] is not None and r["cut"] <= (fc["reduce_in"] if fc["reduce_in"] is not None else 948)


def test_target_and_inverter_limits():
    x = morning(
        minute=1212, soc=83, raw=1100, steady=1100, ranToday=True, autoSeen=True
    )
    fc, _, r = forecast(x, settings={"mcTarget": 70})
    _, _, strict = forecast(x, settings={"mcTarget": 99})
    assert r["feasible"] and r["planSuccess"] >= 70
    assert 0 <= strict["cut"] <= r["cut"] <= fc["reduce_in"]
    assert r["median"] == strict["median"]
    _, _, limited = forecast(
        morning(minute=720, soc=90, raw=920, steady=920),
        settings={"inverterLimit": 3200},
    )
    assert not limited["feasible"] and limited["success"] == 0
    assert limited["cut"] == 0 and limited["heating"] == 100


def test_charge_cap_and_schedule_limits():
    x = morning(minute=920, soc=88, pv=7500, rem=15000, raw=750, steady=750)
    for cap in (0, 100):
        fc, _, r = forecast(x, scale=0, n=2, settings={"chargeLimit": cap})
        assert (
            r["heating"]
            == 100 * fc["expected"]["geyser_ok"]
            == (100 if cap == 0 else 0)
        )
    x = morning(minute=155, predawn=True, soc=65, raw=750, steady=750)
    _, _, r = forecast(x)
    assert r["start"] == 1595 and r["t"][-1] == 2160
    assert r["cut"] is None and r["feasible"] and r["heating"] is None


def test_learned_heating_duration_only_after_three_days():
    x = morning(minute=720, soc=90)
    p = M.train({}, IDS, CFG, NOW)
    _, _, a = forecast(x, profile=p)
    _, _, b = forecast(x, profile=dict(p, cycle=1200, heatDays=2))
    fc, _, learned = forecast(x, profile=dict(p, cycle=1200, heatDays=3))
    assert a == b
    assert learned["median"][6] > a["median"][6]
    assert fc["heat"]["cycle"] == 4500


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(name, "passed")
    started = perf_counter()
    _, _, result = forecast(morning(), n=1000)
    print(
        result["n"], "morning paths in", round(perf_counter() - started, 3), "seconds"
    )


def test_load_noise_can_go_both_ways_without_removing_held_appliance():
    x = morning(minute=1200, raw=3600, steady=3600, ranToday=True)
    p = M.train({}, IDS, CFG, NOW)
    p["spread"] = 300
    fc = M.calculate(x, CFG, p)
    rows = [(1200, 1260, 0, 3600, 700, 0, 0), (1260, 1275, 0, 3600, 700, 0, 0)]
    samples = []
    for path, _, _ in mc._paths(rows, x, CFG, p, fc, 357, 1, 200):
        keep, cut = path[-1][-2:]
        assert abs(cut - keep - 2900) < 1e-6
        samples.append(CFG.get("inverterLimit", 12000) - keep)
    assert min(samples) < 3600 < max(samples)
    assert abs(sum(samples) / len(samples) - 3600) < 80
