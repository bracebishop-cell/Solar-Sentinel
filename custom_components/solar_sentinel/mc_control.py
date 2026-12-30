"""Run the optional ensemble outside the HA event loop. Keep a minute-model fallback."""

import logging
from copy import deepcopy

from .model import calculate

_LOGGER = logging.getLogger(__name__)


def _refresh(cache, minute, x, fc):
    if not cache:
        return True
    at, previous, result = cache
    age = minute - at
    if not 0 <= age < 5 or result["start"] + age != fc["start"]:
        return True
    if minute // 5 != at // 5:
        return True
    # Start a new ensemble promptly after a load, production or schedule change.
    for key, limit in (
        ("soc", 2),
        ("raw", 350),
        ("steady", 350),
        ("pv", 500),
        ("rem", 1500),
        ("tom", 1500),
    ):
        if abs(x[key] - previous[key]) >= limit:
            return True
    return any(
        (fc["heat"].get("optionalStart") if key == "meter_credit" else x.get(key))
        != previous.get(key)
        for key in (
            "predawn",
            "breaker",
            "autoRun",
            "ranToday",
            "autoSeen",
            "meter_credit",
            "heater_source",
            "rem_known",
            "tom_known",
            "pv_known",
            "rise_ts",
            "set_ts",
        )
    )


def _unavailable(x, fc):
    if x.get("sun_missing"):
        return "Waiting for sunrise and sunset."
    if x.get("heating_unbounded") or fc["heat"]["blocked"]:
        return "Waiting for reliable scheduled load data."
    if x.get("pv_known") is False or fc["source"] == "unavailable":
        return "Waiting for solar readings."
    if x.get("predawn") and x.get("rem_known") is False:
        return "Waiting for today's solar forecast."
    if not x.get("predawn") and x.get("tom_known") is False:
        return "Waiting for tomorrow’s solar forecast."
    return None


def evaluate(minute, x, c, p, fc, traces, history, cache):
    """Return plan, traces, public summary, private validation history and transient cache."""
    mode = c.get("mcMode", "compare")
    status = {"status": "Off", "applied": False}
    if mode == "off":
        return fc, traces, status, history, None
    try:
        from . import mc_learning, monte

        learning = deepcopy(history)
        reason = _unavailable(x, fc)
        if reason:
            learning.pop("pending", None)
            status.update(
                status="Waiting", reason=reason, learning=mc_learning.report(learning)
            )
            return fc, traces, status, learning, None

        fresh = _refresh(cache, minute, x, fc)
        if fresh:
            # Keep random streams stable across small changes in the same five minutes.
            scale = mc_learning.report(learning)["scale"]
            result = monte.simulate(x, c, p, fc, traces, seed=minute // 5, scale=scale)
            cache = (
                minute,
                dict(x, meter_credit=fc["heat"].get("optionalStart")),
                result,
            )
        at, _, result = cache
        scores = mc_learning.update(
            learning, minute, x, fc, result if fresh else None, c
        )
        age = minute - at
        original = fc["reduce_in"]
        status = dict(
            result,
            status="Ready",
            age=age,
            applied=False,
            learning=scores,
            originalCut=original,
        )
        if mode == "active":
            cut = result["cut"]
            if not result["feasible"]:
                status["reason"] = (
                    "Target out of reach even with an immediate reduction."
                )
            if cut is not None:
                cut = max(0, cut - age)
                if (original is None or cut < original) and fc["planned"]["ok"]:
                    plan_traces = {}
                    plan = calculate(x, c, p, trace=plan_traces, earlier_cut=cut)
                    # Never replace a valid plan with one missing a hard constraint,
                    # or ask the user to reduce to a higher load.
                    if plan["planned"]["ok"] and plan["next_w"] < x["raw"]:
                        status["applied"] = True
                        return plan, plan_traces, status, learning, cache
        return fc, traces, status, learning, cache
    except Exception:
        _LOGGER.exception("Monte Carlo failed. Keeping the standard Haldex forecast")
        status = dict(
            status="Error", applied=False, reason="Using the standard forecast."
        )
        return (
            fc,
            traces,
            status,
            {k: v for k, v in history.items() if k != "pending"},
            None,
        )
