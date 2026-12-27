"""Exercise forward scoring independently of the HA recorder."""

import importlib
import json

from test_model import M

L = importlib.import_module(M.__package__ + ".mc_learning")
FIRST = 20000 * 1440 - 120  # SAST midnight, epoch minutes
CFG = {"gridLevel": 20}


def tick(history, when, start=1320, issue=False, **kwargs):
    minute = (start + when) % 1440
    x = dict(minute=minute, soc=50, steady=950, grid=0, sunrise=301)
    x.update(kwargs)
    fc = {
        "start": minute,
        "expected": {"one": 56, "rise": 41, "grid": None},
        "heat": {"state": "Run recorded", "manual": False, "blocked": False},
    }
    mc = None
    if issue:
        mc = {
            "start": minute,
            "gridFree": 80,
            "t": [minute, minute + 60, 1740, 1755, 2160],
            "low": [50, 44, 26, 23, 33],
            "median": [50, 49, 31, 28, 38],
            "high": [50, 54, 36, 33, 43],
        }
    return L.update(history, FIRST + start + when, x, fc, mc, CFG)


def test_issue_once_freeze_values_across_restart_and_match_horizons():
    h = {}
    assert not tick(h, 0, issue=True)["samples"]
    assert not tick(h, 0, issue=True)["ready"]
    assert len(h["pending"]) == 1
    for i in range(1, 840):
        if i == 30:
            h = json.loads(json.dumps(h))
        summary = tick(h, i, issue=i % 5 == 0, soc=33 if i == 421 else 50)
        if i == 60:
            assert summary["samples"] == 1 and summary["coverage"] == 100
            assert summary["mae"] == 1 and summary["baselineMae"] == 6
        if i == 421:
            assert summary["overnightSamples"] == 1
            assert summary["overnightMae"] == 2.2
            assert summary["overnightBaselineMae"] == 8
            assert summary["overnightCoverage"] == 100
        assert summary["observed"] is None
    summary = tick(h, 840)
    assert summary["samples"] == 2  # 22:00 and 09:00
    assert summary["days"] == 2 and summary["nights"] == 1
    assert summary["predicted"] == 80 and summary["observed"] == 100
    assert summary["gridError"] == 20 and summary["brier"] == 0.04
    assert summary["baselineBrier"] == 0
    assert len(json.dumps(summary)) < 1024


def test_threshold_crossing_scores_failure_before_grid_assists():
    h = {}
    tick(h, 0, issue=True)
    summary = tick(h, 1, soc=20, grid=2500)
    assert summary["observed"] == 0 and summary["brier"] == 0.64
    assert summary["baselineBrier"] == 1 and summary["samples"] == 0
    assert tick(h, 2, issue=True) == summary
    assert not h["pending"]


def test_censor_invalid_grid_and_reductions_without_rewriting_prior_scores():
    for observation in (
        dict(grid=None),
        dict(steady=500),
        dict(grid=101),
        dict(sun_missing=True),
    ):
        h = {}
        for i in range(61):
            tick(h, i, issue=i == 0)
        assert tick(h, 61, **observation)["samples"] == 1
        assert not h["pending"]
        assert tick(h, 840)["nights"] == 0
    h = {}
    tick(h, 0, issue=True)
    assert tick(h, 60)["samples"] == 0
    assert not h["pending"]


def test_calibration_uses_distinct_days_and_is_bounded():
    h = {}
    for d in range(7):
        for i in range(61):
            result = tick(h, i, start=d * 1440 + 540, issue=i == 0, soc=61)
        if d < 6:
            assert result["scale"] == 1
    assert result["coverage"] == 0
    assert result["scale"] == 1.75
    assert not result["ready"]
    assert L.report(h) == result
    result = tick(h, 0, start=70 * 1440 + 540)
    assert result["scale"] == 1 and result["samples"] == 0
    assert result["coverage"] is None


def test_learning_requires_both_sufficient_history_and_accuracy():
    h = {"rows": []}
    for d in range(14):
        at = FIRST + 1320 + 1440 * d
        h["rows"].append(
            dict(at=at, kind="hour", error=1, baseline=2, scale=1, covered=True)
        )
        h["rows"].append(dict(at=at, kind="grid", p=0.95, actual=1, baseline=1))
    assert L.report(h)["ready"]
    h["rows"][0]["error"] = 20
    assert not L.report(h)["ready"]


def test_real_ensemble_uses_frozen_scale_and_shared_absolute_minutes():
    from test_model import CFG as config, IDS, NOW, make_x

    monte = importlib.import_module(M.__package__ + ".monte")
    h = {}
    x = make_x(minute=1320, pv=0, rem=0, soc=75)
    x.update(autoSeen=True, autoRun=False, breaker=False, ranToday=True)
    profile = M.train({}, IDS, config, NOW)
    traces = {}
    fc = M.calculate(x, config, profile, trace=traces)
    mc = monte.simulate(x, config, profile, fc, traces, seed=1, paths=10, scale=1.25)
    summary = L.update(h, FIRST + 1320, x, fc, mc, config)
    assert summary["samples"] == 0
    check = h["pending"][0]
    assert check["scale"] == 1.25
    assert check["hour"][1] == mc["median"][4]
    assert check["rise"][1] == mc["median"][28]
    assert check["probability"] == mc["gridFree"] / 100
