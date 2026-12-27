"""Check optional guidance against the existing 09:00 load scenario."""

import importlib
from unittest.mock import patch

from test_model import CFG, IDS, M, NOW, morning

control = importlib.import_module(M.__package__ + ".mc_control")
monte = importlib.import_module(M.__package__ + ".monte")


def test_simulation_settings_are_optional_and_validated():
    old = {k: v for k, v in CFG.items() if k not in ("mcMode", "mcTarget")}
    M.validate(IDS, old)
    for mode in ("off", "compare", "active"):
        for target in (70, 80, 90, 95, 99):
            M.validate(IDS, dict(CFG, mcMode=mode, mcTarget=target))
    for bad in [
        dict(mcMode=True),
        dict(mcMode="on"),
        dict(mcTarget="90"),
        dict(mcTarget=94),
    ]:
        try:
            M.validate(IDS, {**CFG, **bad})
        except ValueError:
            continue
        raise AssertionError(bad)


def test_guidance_replays_both_the_chart_and_schedule():
    p = M.train({}, IDS, CFG, NOW)
    x = morning(steady=3561)
    traces = {}
    fc = M.calculate(x, CFG, p, trace=traces)
    assert fc["reduce_in"] == 23
    result = dict(n=1000, cut=10, feasible=True, start=540)
    with patch.object(monte, "simulate", return_value=result) as run:
        # Disable validation sampling, so the stub needs no probability arrays.
        with patch(M.__package__ + ".mc_learning.update", return_value={}):

            def check(mode):
                return control.evaluate(
                    100, x, dict(CFG, mcMode=mode), p, fc, traces, {}, None
                )

            assert check("off")[2]["status"] == "Off"
            run.assert_not_called()
            forecast, chart, mc, _, cache = check("compare")
            assert forecast is fc and chart is traces and not mc["applied"]
            forecast, chart, mc, _, _ = check("active")
            assert (
                mc["applied"]
                and forecast["reduce_in"] == 10
                and forecast["planned"]["ok"]
            )
            assert chart["planned"] != traces["planned"]
            assert chart["expected"] == traces["expected"]
            assert (
                forecast["heat"]["plannedStart"] == forecast["planned"]["geyser_start"]
            )
            result.update(cut=40)
            assert check("active")[0] is fc
            assert not control._refresh(
                cache, 101, dict(x, minute=541), dict(fc, start=541)
            )
            assert control._refresh(cache, 101, dict(x, raw=5000), dict(fc, start=541))
            assert control._refresh(cache, 105, x, dict(fc, start=545))
            assert control._refresh(cache, 100, dict(x, breaker=True), fc)
            run.side_effect = ArithmeticError("injected failure")
            with patch.object(control._LOGGER, "exception"):
                forecast, chart, mc, _, cache = check("active")
            assert (
                forecast is fc
                and chart is traces
                and mc["status"] == "Error"
                and cache is None
            )
            x["sun_missing"] = True
            assert check("active")[2]["status"] == "Waiting"
