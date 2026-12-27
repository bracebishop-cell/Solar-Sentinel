"""Forward-only validation of held-load forecasts, stored privately in HA."""

from bisect import bisect_left
from statistics import mean

from .model import clamp, valid

_RETENTION = 60 * 1440
_SLOTS = (9, 15, 22)


def _point(mc, target, baseline):
    """Freeze the displayed band at the exact time of the comparison."""
    times = mc["t"]
    i = bisect_left(times, target)
    if not i or i >= len(times) or not valid(baseline):
        return None
    share = (target - times[i - 1]) / (times[i] - times[i - 1])
    values = []
    for key in ("low", "median", "high"):
        a, b = mc[key][i - 1 : i + 1]
        if not valid(a) or not valid(b):
            return None
        values.append(round(a + (b - a) * share, 3))
    if not values[0] <= values[1] <= values[2]:
        return None
    return [*values, baseline]


def _issue(minute, x, fc, mc):
    start = fc["start"]
    expected = fc["expected"]
    check = {
        "at": minute,
        "last": minute,
        "load": x["steady"],
        "manual": fc["heat"]["manual"],
        "scale": mc.get("scale", 1.0),
        "hour": _point(mc, start + 60, expected["one"]),
    }
    if start // 60 == 22 and valid(mc.get("gridFree")):
        rise = 1440 + round(x["sunrise"])
        check.update(
            rise=_point(mc, rise, expected["rise"]),
            sunrise=rise - start,
            end=2160 - start,
            probability=mc["gridFree"] / 100,
            deterministic=int(expected["grid"] is None),
        )
    return check


def _score(check, key, soc):
    low, median, high, baseline = check[key]
    return {
        "at": check["at"],
        "kind": key,
        "scale": check["scale"],
        "error": round(abs(soc - median), 3),
        "baseline": round(abs(soc - baseline), 3),
        "covered": low <= soc <= high,
    }


def _advance(check, minute, x, fc, c, rows):
    """Discard interrupted checks without losing earlier completed observations."""
    age = minute - check["at"]
    if not 0 <= minute - check["last"] <= 2:
        return False
    check["last"] = minute
    # The held-load path is conditional. Once a user reduces demand or
    # interrupts scheduled heating, the remaining trajectory is unobservable.
    heat = fc["heat"]
    if (
        x["steady"] < check["load"] - 400
        or heat["blocked"]
        or (heat["manual"] and not check["manual"])
        or heat["state"] == "Switched off"
        or x.get("sun_missing")
    ):
        return False
    hit = x["soc"] <= c["gridLevel"]
    # An import above threshold (e.g. timed grid charging) changes the SOC
    # path, so a later high SOC cannot be counted as a successful forecast.
    if not hit and (x.get("grid") is None or x["grid"] > 100):
        return False
    if not hit:
        for key, target in (("hour", 60), ("rise", check.get("sunrise"))):
            if check.get(key) and age == target:
                rows.append(_score(check, key, x["soc"]))
                check.pop(key)
    if "end" not in check:
        return age < 60 and not hit
    if hit or age >= check["end"]:
        # First crossing makes the no-threshold event irrevocably false.
        if age <= check["end"]:
            rows.append(
                {
                    "at": check["at"],
                    "kind": "grid",
                    "p": check["probability"],
                    "actual": int(not hit),
                    "baseline": check["deterministic"],
                }
            )
        return False
    return True


def _average(rows, key, factor=1):
    return round(factor * mean(row[key] for row in rows), 2) if rows else None


def report(history):
    """Compare both engines on the same held-out observations."""
    rows = history.get("rows", [])
    hourly = [r for r in rows if r["kind"] == "hour"]
    sunrise = [r for r in rows if r["kind"] == "rise"]
    grid = [r for r in rows if r["kind"] == "grid"]
    days = len({(r["at"] + 120) // 1440 for r in hourly})
    predicted = _average(grid, "p", 100)
    observed = _average(grid, "actual", 100)
    bias = round(predicted - observed, 2) if grid else None
    coverage = _average(hourly, "covered", 100)
    mae = _average(hourly, "error")
    baseline = _average(hourly, "baseline")
    # Estimate undercoverage relative to the spreads actually issued. Never
    # compound an update per tick or shrink below the learned input spreads.
    scale = 1.0
    if days >= 7:
        soc = hourly + sunrise
        miss = 0.90 - mean(r["covered"] for r in soc)
        optimism = max(0, bias) / 100 if len(grid) >= 7 else 0
        scale = round(
            clamp(mean(r["scale"] for r in soc) * (1 + miss + optimism), 1, 1.75), 3
        )
    return {
        "days": days,
        "samples": len(hourly),
        "nights": len(grid),
        "coverage": coverage,
        "mae": mae,
        "baselineMae": baseline,
        "overnightSamples": len(sunrise),
        "overnightCoverage": _average(sunrise, "covered", 100),
        "overnightMae": _average(sunrise, "error"),
        "overnightBaselineMae": _average(sunrise, "baseline"),
        "observed": observed,
        "predicted": predicted,
        "gridError": abs(bias) if grid else None,
        "brier": round(mean((r["p"] - r["actual"]) ** 2 for r in grid), 4)
        if grid
        else None,
        "baselineBrier": round(
            mean((r["baseline"] - r["actual"]) ** 2 for r in grid), 4
        )
        if grid
        else None,
        "scale": scale,
        "ready": days >= 14
        and len(grid) >= 14
        and coverage >= 80
        and mae <= baseline
        and abs(bias) <= 15,
    }


def update(history, minute, x, fc, mc, c):
    """Observe each minute. Only a fresh simulation can issue a new check."""
    rows = history["rows"] = [
        r for r in history.get("rows", []) if 0 <= minute - r["at"] < _RETENTION
    ]
    pending = history["pending"] = [
        item
        for item in history.get("pending", [])
        if _advance(item, minute, x, fc, c, rows)
    ]
    hour, offset = divmod(x["minute"], 60)
    slot = minute - offset
    if (
        hour in _SLOTS
        and offset < 15
        and slot != history.get("issued")
        and mc
        and mc.get("start") == fc["start"]
        and mc.get("t")
        and x["soc"] > c["gridLevel"]
        and x.get("grid") is not None
        and x["grid"] <= 100
        and not x.get("sun_missing")
        and not fc["heat"]["blocked"]
        and fc["heat"]["state"] != "Switched off"
    ):
        check = _issue(minute, x, fc, mc)
        if check["hour"]:
            pending.append(check)
            history["issued"] = slot
    return report(history)
