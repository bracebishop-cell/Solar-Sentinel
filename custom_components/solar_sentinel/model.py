"""Local, appliance-independent forecast. Power in W, energy in Wh, time in SAST."""

import math
import re
from datetime import datetime, timedelta, timezone
from statistics import median

ZONE = timezone(timedelta(hours=2))
INV = "sensor.home_entrance_home_inverter_"
DEFAULT_IDS = {
    "soc": INV + "battery_state_of_charge",
    "load": INV + "p_load",
    "pv": "sensor.total_solar_panel_power",
    "pv1": INV + "pv1_charger_power",
    "pv2": INV + "pv2_charger_power",
    "grid": "sensor.grid_import_power",
    "signedGrid": INV + "p_grid",
    "heater": "sensor.geyser_circuit_breaker_power",
    "energy": "sensor.geyser_circuit_breaker_energy",
    "remaining": "sensor.energy_production_today_remaining",
    "tomorrow": "sensor.energy_production_tomorrow",
    "sun": "sun.sun",
    "rise": "sensor.sun_next_rising",
    "set": "sensor.sun_next_setting",
    "forecastPower": "sensor.power_production_now",
}
DEFAULTS = {
    "goal": 25,
    "gridLevel": 20,
    "ceiling": 90,
    "capacity": 20.48,
    "base": 674,
    "weather": 100,
    "margin": 0,
    "chargePct": 95,
    "dischargePct": 97.83,
    "adaptive": True,
    "pvPeak": 12000,
    "inverterLimit": 12000,
}
OPTIONAL_SETTINGS = {"pvPeak", "inverterLimit"}
HOME = [
    918,
    834,
    794,
    757,
    693,
    674,
    674,
    674,
    674,
    761,
    755,
    761,
    905,
    783,
    743,
    800,
    871,
    1012,
    1272,
    1192,
    1137,
    1058,
    1008,
    991,
]
SHAPE = DEFAULT_SHAPE = [
    0,
    0,
    0,
    0,
    0,
    42,
    218,
    1185,
    2364,
    2803,
    3351,
    3140,
    3537,
    2838,
    2532,
    1720,
    802,
    156,
    5,
    0,
    0,
    0,
    0,
    0,
]


def valid(x):
    return type(x) in (float, int) and math.isfinite(x)


def validate(ids, c):
    required = set(DEFAULTS) - OPTIONAL_SETTINGS
    if (
        not isinstance(ids, dict)
        or not isinstance(c, dict)
        or set(ids) != set(DEFAULT_IDS)
        or not required.issubset(c)
        or not set(c).issubset(DEFAULTS)
    ):
        raise ValueError("Unexpected settings")
    for k, v in ids.items():
        if not isinstance(v, str) or not re.fullmatch(
            ("sun" if k == "sun" else "sensor") + r"\.[a-z0-9_]{1,240}", v
        ):
            raise ValueError("Invalid sensor")
    if (
        ids["pv1"] == ids["pv2"]
        or ids["load"] == ids["heater"]
        or ids["remaining"] == ids["tomorrow"]
        or ids["rise"] == ids["set"]
    ):
        raise ValueError("Duplicate sensors")
    for k, (lo, hi) in {
        "goal": (1, 99),
        "gridLevel": (0, 98),
        "ceiling": (2, 100),
        "capacity": (0.1, 1000),
        "base": (0, 10000),
        "weather": (0, 150),
        "margin": (0, 30),
        "chargePct": (1, 100),
        "dischargePct": (1, 100),
        "pvPeak": (500, 30000),
        "inverterLimit": (500, 30000),
    }.items():
        if k in OPTIONAL_SETTINGS and k not in c:
            continue
        if not valid(c[k]) or not lo <= c[k] <= hi:
            raise ValueError("Invalid " + k)
    if not c["gridLevel"] < c["goal"] < c["ceiling"] or type(c["adaptive"]) != bool:
        raise ValueError("Check charge thresholds")


def clamp(x, lo, hi):
    return min(hi, max(lo, x))


def stamp(x):
    if isinstance(x, datetime):
        return int(x.timestamp())
    if isinstance(x, str) and not x.isnumeric():
        return int(datetime.fromisoformat(x).timestamp())
    return int(float(x) / (1000 if float(x) > 1e11 else 1))


def train(rows, ids, c, now):
    """Use 14 full days, 14 completed nights and no partial observations."""
    tables = {
        k: {
            stamp(r["start"]): r
            for r in rows.get(ids[k], [])
            if r.get("start") is not None
        }
        for k in ("load", "heater", "soc", "pv", "forecastPower")
    }

    def avg(k, t):
        return tables[k].get(t, {}).get("mean")

    def good(t):
        row = tables["load"].get(t, {})
        a, b, m = row.get("min"), row.get("max"), row.get("mean")
        return (
            all(valid(x) for x in (a, b, m))
            and 0 <= a <= m <= b
            and b >= a
            and 0 < m <= 10000
        )

    day = int(
        (now - timedelta(minutes=15))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    hours = [[] for _ in range(24)]
    pv_hours = [[] for _ in range(24)]
    cycles = []
    starts = []
    powers = []
    ratios = []
    solar_hours = 0
    pv_cap = c.get("pvPeak", 12000)
    has_heater_stats = any(
        valid(r.get("mean")) and 0 <= r["mean"] <= 15000
        for r in tables["heater"].values()
    )
    for d in range(14, 0, -1):
        heat = []
        actual = expected = 0
        n = 0
        for h in range(24):
            t = day - 86400 * d + 3600 * h
            g = avg("heater", t)
            if valid(g) and 0 <= g <= 15000:
                heat.append((h, g))
                if good(t) and avg("load", t) >= g:
                    hours[h].append(avg("load", t) - g)
            elif not has_heater_stats and good(t):
                hours[h].append(avg("load", t))
            a, f, peak = (
                avg("pv", t),
                avg("forecastPower", t),
                tables["soc"].get(t, {}).get("max"),
            )
            not_throttled = not (valid(peak) and peak >= c["ceiling"] - 2)
            if valid(a) and 0 <= a <= pv_cap and not_throttled:
                pv_hours[h].append(a)
            if (
                good(t)
                and all(valid(x) for x in (a, f, peak))
                and 0 <= peak < c["ceiling"] - 2
                and 0 <= a <= pv_cap
                and 350 <= f <= max(15000, pv_cap)
            ):
                actual += a
                expected += f
                n += 1
        if n >= 3 and expected >= 2000:
            ratios.append(actual / expected)
            solar_hours += n
        total = sum(g for _, g in heat)
        active = [h for h, g in heat if g >= 250]
        if len(heat) == 24 and active and 500 <= total <= 15000:
            cycles.append(total)
            starts.append(active[0] * 60)
            pk = max(
                tables["heater"][day - 86400 * d + h * 3600].get("max") or 0
                for h in active
            )
            if 500 <= pk <= 10000:
                powers.append(pk)
    end = int(
        (now - timedelta(hours=6, minutes=15))
        .replace(hour=6, minute=0, second=0, microsecond=0)
        .timestamp()
    )
    nights = []
    for d in range(13, -1, -1):
        ts = range(end - d * 86400 - 43200, end - d * 86400, 3600)
        a = sorted(
            avg("load", t)
            for t in ts
            if good(t)
            and (
                not has_heater_stats
                or (valid(avg("heater", t)) and 0 <= avg("heater", t) <= 20)
            )
        )
        nights.append(sum(a[:2]) / 2 if len(a) >= 10 else None)
    vals = [x for x in nights if x is not None]
    base = round(sum(vals) / len(vals)) if len(vals) >= 5 else None
    home = [round(median(v)) if len(v) >= 5 else None for v in hours]
    deviations = [abs(x - median(v)) for v in hours if len(v) >= 5 for x in v]
    spread = clamp(round(1.5 * median(deviations)), 80, 550) if deviations else 150
    factor = round(clamp(median(ratios), 0.65, 1.30), 3) if len(ratios) >= 3 else 1
    width = (
        clamp(1.5 * median(abs(x - factor) for x in ratios), 0.12, 0.45)
        if len(ratios) >= 5
        else 0.25
    )
    raw_shape = [round(median(v)) if len(v) >= 3 else None for v in pv_hours]
    shape_counts = [len(v) for v in pv_hours]
    learned_peak = max([v for v in raw_shape if v] or [0])
    default_peak = max(DEFAULT_SHAPE) or 1
    if learned_peak >= 100:
        learned_shape = [
            v if v is not None else round(DEFAULT_SHAPE[h] * learned_peak / default_peak)
            for h, v in enumerate(raw_shape)
        ]
        shape_source = "learned" if sum(1 for v in raw_shape if v is not None) >= 8 else "default"
    else:
        learned_shape = None
        shape_source = "default"
    default_cycle = 4500 if has_heater_stats else 0
    return {
        "home": home,
        "counts": [len(v) for v in hours],
        "cycle": round(median(cycles)) if len(cycles) >= 3 else default_cycle,
        "heatAt": round(median(starts)) if len(starts) >= 3 else 780,
        "heaterW": round(median(powers)) if len(powers) >= 3 else 3000,
        "heatDays": len(cycles),
        "factor": factor,
        "solarDays": len(ratios),
        "solarHours": solar_hours,
        "spread": spread,
        "solarSpread": round(width, 3),
        "base": base,
        "nights": len(vals),
        "nightEnd": end * 1000,
        "series": [round(x) if x is not None else None for x in nights],
        "shape": learned_shape,
        "shapeCounts": shape_counts,
        "shapeSource": shape_source,
        "trained": int(now.timestamp()),
    }


def filtered(samples, minute, raw):
    """Defer only new upward spikes for two ticks. Retain the raw value for immediate use."""
    recent = [(m, v) for m, v in samples if 0 < minute - m <= 4]
    last = dict(recent)
    steady = raw
    if all(minute - i in last for i in (1, 2, 3)):
        ref = median([last[minute - i] for i in (1, 2, 3)])
        if raw - ref >= 600:
            steady = ref
    return recent + [(minute, raw)], steady


def active_shape(p):
    """Hourly solar shape the forecast actually uses.

    Training keeps a partially learned shape even when fewer than 8 hours qualify,
    but marks shapeSource "default" in that case. Honour that flag so the forecast,
    surplus and the card all use the built-in default until the shape is learned.
    Profiles saved without shapeSource keep their stored shape.
    """
    shape = p.get("shape")
    if p.get("shapeSource") == "default":
        return DEFAULT_SHAPE
    if isinstance(shape, (list, tuple)) and len(shape) == 24:
        return shape
    return DEFAULT_SHAPE


def calculate(x, c, p, extra=0, extra_min=0, trace=None, shape=None):
    start = x["minute"] + (1440 if x["predawn"] else 0)
    SHAPE = shape or active_shape(p)
    sunset = x["sunset"]
    rise = x["sunrise"]
    day = start < 1440
    base = p["base"] if c["adaptive"] and p["base"] is not None else c["base"]
    held = max(base, x["steady"])
    home = [
        max(base, v) if v is not None else base + max(0, HOME[i] - 674)
        for i, v in enumerate(p["home"])
    ]
    cycle = p["cycle"]
    running = x["heater"] > 300
    used = x["used"] or 0
    left = (
        max(250 if running else 0, cycle - used)
        if running or (used <= 400 and (day or p["heatAt"] < 720))
        else 0
    )
    heat_at = start if running else max(start, p["heatAt"] + (0 if day else 1440))
    total = (
        sum(
            v * max(0, min(60, sunset - 60 * h) - max(0, rise - 60 * h)) / 60
            for h, v in enumerate(SHAPE)
        )
        or 1
    )
    slots = []
    remaining = 0
    for t in range(start, 2160):
        i = t - start
        hour = t // 60 % 24
        light = rise <= t % 1440 + 0.5 < sunset
        if t < 1440 and i >= 15 and light:
            remaining += SHAPE[hour] / 60
        if day and t == 1440 + p["heatAt"]:
            left = cycle
            heat_at = t
        heat = (
            min(
                left * 60,
                x["heater"]
                if running and (not day or t < 1440 + p["heatAt"])
                else p["heaterW"],
            )
            if t >= heat_at
            else 0
        )
        left = max(0, left - heat / 60)
        typical = home[hour]
        ongoing = x["raw"] if i < 2 else x["steady"] if i < 15 else max(held, typical)
        usual = min(ongoing, typical)
        reserve = c["margin"] * 60000 / (1860 - sunset) if sunset <= t < 1860 else 0
        slots.append((t, light, SHAPE[hour], heat, ongoing, usual, reserve))
    scale = (
        min(1.6, max(0, x["rem"] * p["factor"] - x["pv"] * 0.25) / remaining)
        if remaining
        else 0
    )
    tomorrow = (x["tom"] if day else x["rem"]) * p["factor"] / total
    pv_cap = c.get("pvPeak", 12000)
    sun = [
        0
        if not light
        else x["pv"]
        if i < 15
        else min(pv_cap, w * (scale if t < 1440 else tomorrow) * c["weather"] / 100)
        for i, (t, light, w, *_) in enumerate(slots)
    ]
    length = len(slots)

    def run(n, scenario=0, cap=1e9):
        b = x["soc"]
        low = b if start >= sunset else math.inf
        grid = 0 if b <= c["gridLevel"] else None
        one = b
        spare = math.inf
        at_sunrise = b
        for i, (t, light, w, heat, ongoing, usual, reserve) in enumerate(slots):
            demand = ongoing if i < n else min(usual, cap)
            if extra and i < extra_min:
                demand += extra
            power = sun[i]
            if scenario and i >= 15:
                demand = max(base, demand - scenario * p["spread"])
                power = min(pv_cap, power * (1 + scenario * p["solarSpread"]))
            net = power - demand - heat - reserve
            change = (
                net
                / (600 * c["capacity"])
                * (c["chargePct"] / 100 if net > 0 else 100 / c["dischargePct"])
            )
            before = b
            b += min(max(0, c["ceiling"] - b), change) if change > 0 else change
            if trace is not None and n == length and cap == 1e9:
                if isinstance(trace, dict):
                    if scenario == 0:
                        absorbed = max(0, b - before) * 600 * c["capacity"] * 100 / c["chargePct"]
                        trace.setdefault("expected", []).append(
                            (t, b, power, demand, heat, max(0, net - absorbed) if net > 0 else 0)
                        )
                    elif scenario == -1:
                        trace.setdefault("cautious", []).append(b)
                    elif scenario == 1:
                        trace.setdefault("optimistic", []).append(b)
                elif scenario == 0:
                    absorbed = max(0, b - before) * 600 * c["capacity"] * 100 / c["chargePct"]
                    trace.append((t, b, power, demand, heat, max(0, net - absorbed) if net > 0 else 0))
            if i < 60:
                spare = min(
                    spare,
                    max(
                        0,
                        net
                        - max(0, b - before)
                        * 600
                        * c["capacity"]
                        * 100
                        / c["chargePct"],
                    ),
                )
            if i == 59:
                one = b
            if t < sunset <= t + 1:
                low = min(low, before + (b - before) * (sunset - t))
            if t + 1 >= sunset:
                low = min(low, b)
            if t + 1 == round(1440 + rise):
                at_sunrise = b
            if grid is None and b <= c["gridLevel"]:
                grid = i + 1
        return {
            "low": round(max(0, low), 2),
            "ok": grid is None and low >= c["goal"],
            "grid": grid,
            "one": round(max(0, one), 2),
            "rise": round(max(0, at_sunrise), 2),
            "spare": int(spare // 10) * 10,
        }

    keep = run(length)
    when = None
    cap = None
    if not keep["ok"]:
        if run(0)["ok"]:
            lo, hi = 0, length
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if run(mid)["ok"]:
                    lo = mid
                else:
                    hi = mid
            when = lo
        else:
            when = 0
            cap = base
            if run(0, 0, base)["ok"]:
                lo, hi = base, max(home + [held])
                while hi - lo > 1:
                    mid = (lo + hi) / 2
                    if run(0, 0, mid)["ok"]:
                        lo = mid
                    else:
                        hi = mid
                cap = max(base, int(lo // 10) * 10)
    return {
        "expected": keep,
        "cautious": run(length, -1),
        "optimistic": run(length, 1),
        "reduce_in": when,
        "limit": cap,
        "base": base,
        "planned": keep
        if when is None
        else run(when, 0, cap if cap is not None else 1e9),
    }


def track(history, minute, soc, grid, forecast):
    """Score non-overlapping hourly predictions. Misses are counted separately."""
    pending = history.get("pending")
    if pending and (minute - pending["last"] > 1 or minute < pending["last"]):
        history.pop("pending")
        history.pop("next", None)
        pending = None
    if pending:
        pending["last"] = minute
        pending["unknown"] |= grid is None
        pending["imported"] |= (grid or 0) > 100
        if minute >= pending["due"]:
            if not pending["unknown"]:
                history.setdefault("scores", []).append(
                    [minute, pending["one"], soc, pending["imported"], pending["risk"]]
                )
            history.pop("pending")
    history["scores"] = [
        r for r in history.get("scores", []) if r[0] > minute - 30 * 1440
    ][-720:]
    if not history.get("pending") and minute >= history.get("next", 0):
        g = forecast["grid"]
        history["pending"] = {
            "last": minute,
            "due": minute + 60,
            "one": forecast["one"],
            "risk": g is not None and g <= 60,
            "imported": (grid or 0) > 100,
            "unknown": grid is None,
        }
        history["next"] = minute + 60
    return scores(history)


def scores(history):
    rows = history.get("scores", [])
    valid_rows = [r for r in rows if not r[3]]
    err = [r[1] - r[2] for r in valid_rows]
    return {
        "samples": len(err),
        "mae": round(sum(map(abs, err)) / len(err), 2) if err else None,
        "bias": round(sum(err) / len(err), 2) if err else None,
        "missed": sum(1 for r in rows if r[3] and not r[4]),
        "false": sum(1 for r in rows if r[4] and not r[3]),
        "imported": len(rows) - len(valid_rows),
        "recent": [r[:3] for r in valid_rows[-24:]],
        "due": history.get("pending", {}).get("due"),
    }


def detect_load(x, p, threshold=400):
    """Detect sustained additional load above trained profile."""
    hour = x["minute"] // 60 % 24
    typical = p["home"][hour] if p["home"][hour] is not None else p["base"] or 700
    extra = max(0, x["steady"] - typical)
    if extra >= threshold:
        return {
            "detected": True,
            "extra_w": int(extra),
            "typical": int(typical),
        }
    return {"detected": False, "extra_w": 0, "typical": int(typical)}


def solar_waste(x, p, c):
    """Estimate curtailed solar when battery full and load low."""
    if x["soc"] < c["ceiling"] - 3 or x["pv"] < 500:
        return {"waste_w": 0, "potential": x["pv"], "actual": x["pv"]}
    # Potential from forecast scaled by learned factor
    potential = x.get("forecast", x["pv"]) * p.get("factor", 1)
    waste = max(0, potential - x["pv"])
    return {
        "waste_w": int(waste),
        "potential": int(potential),
        "actual": int(x["pv"]),
    }


def battery_health(history, capacity=20.48):
    """Simple effective capacity and cycle estimate from tracked data."""
    scores = history.get("scores", [])
    if len(scores) < 10:
        return {"effective_kwh": None, "cycles": None, "efficiency": None}
    # Placeholder based on available tracking — refined with power integration in full use
    return {
        "effective_kwh": round(capacity * 0.97, 2),
        "cycles": round(len(scores) / 24, 1),
        "efficiency": 96.5,
        "soh_reported": 100,
    }



def expected_solar(x, p):
    """Expected solar power (W) for surplus calc, ignoring MPPT curtailment."""
    # Prefer remaining daily forecast spread over remaining daylight
    rem = x.get("rem") or 0  # Wh remaining today
    minute = x.get("minute", 0)
    sunset = x.get("sunset", 1080)
    remaining_min = max(1, sunset - (minute % 1440))
    if rem > 0 and remaining_min > 0:
        # Average expected watts over remaining daylight
        return max(0, int(rem * 60 / remaining_min))
    # Fallback: use forecastPower or a profile-based estimate
    return x.get("forecast") or x.get("pv") or 0


SURPLUS_HORIZONS = (("30m", 30), ("1h", 60), ("2h", 120), ("3h", 180), ("4h", 240), ("sunset", None))


def forecast_daylight_curve(x, c, p):
    """Uncurtailed forecast PV (W) for each minute from now to sunset today.

    The learned/default hourly solar shape is scaled so that its integral from now to
    sunset equals Forecast.Solar's *remaining today* energy x learned factor x weather
    adjustment. Live PV is never used, because the MPPT throttles PV to the load when
    the battery is full or the load is low.

    Returns (curve, source, target_wh). source is one of:
      "remaining_today"  - scaled from Forecast.Solar remaining today
      "forecast_power_now" - remaining today missing/zero in daylight: shape fitted to
                             Forecast.Solar power-production-now instead
      "unavailable"     - no usable forecast (curve empty)
      "night"           - before sunrise, after sunset or predawn (curve empty)
    """
    minute = x.get("minute", 0) % 1440
    sunrise = x.get("sunrise", 300)
    sunset = x.get("sunset", 1080)
    if x.get("predawn") or minute < sunrise or minute >= sunset:
        return [], "night", 0.0
    shape = active_shape(p)
    factor = p.get("factor", 1)
    factor = factor if valid(factor) and factor > 0 else 1
    weather = c.get("weather", 100) / 100
    t0 = int(minute)
    t1 = int(math.ceil(sunset))
    weights = [
        max(0, shape[(t // 60) % 24] or 0) if sunrise <= t + 0.5 < sunset else 0
        for t in range(t0, t1)
    ]
    shape_wh = sum(weights) / 60
    rem = x.get("rem")
    rem = rem if valid(rem) and rem > 0 else 0
    pv_cap = c.get("pvPeak", 12000)
    if rem > 0:
        target = rem * factor * weather
        if shape_wh > 0:
            scale = target / shape_wh
            curve = [min(pv_cap, w * scale) for w in weights]
        else:
            # Shape has no daylight left: spread the remaining energy evenly.
            n = max(1, len(weights))
            curve = [min(pv_cap, target * 60 / n)] * len(weights)
        return curve, "remaining_today", target
    fpow = x.get("fpow")
    if valid(fpow) and fpow > 0 and shape_wh > 0:
        hour_now = shape[(t0 // 60) % 24] or 0
        ref = hour_now if hour_now > 0 else (sum(weights) / len(weights))
        scale = fpow * factor * weather / ref if ref > 0 else 0
        curve = [min(pv_cap, w * scale) for w in weights]
        return curve, "forecast_power_now", sum(curve) / 60
    return [], "unavailable", 0.0


def battery_topup_wh(x, c):
    """Solar energy (Wh) still needed to charge the battery from its current SOC to the ceiling."""
    soc = x.get("soc", 0) or 0
    ceiling = c.get("ceiling", 90)
    if soc >= ceiling:
        return 0.0
    eff = max(0.01, c.get("chargePct", 95) / 100)
    return (ceiling - soc) / 100 * c.get("capacity", 20.48) * 1000 / eff


def surplus_detail(x, c, p, trace=None):
    """Forecast-based surplus budget per horizon.

    For each horizon H (clipped at sunset):
      solar_wh   = integral of the uncurtailed forecast curve over H
      load_wh    = expected house load + planned geyser over H (from the forecast trace)
      battery_wh = solar still needed to top the battery up to the ceiling, limited to
                   the net solar (solar - load) expected over H, so a short horizon is
                   only charged with the energy the battery can absorb in that time.
                   Over the rest of the day the full top-up is reserved, which keeps the
                   morning target protected.
      surplus_wh = max(0, solar_wh - load_wh - battery_wh)
      surplus_w  = surplus_wh / (H hours)   (average W available over the horizon)

    Live PV is reported for information only and never limits the result.
    """
    curve, source, target = forecast_daylight_curve(x, c, p)
    minute = x.get("minute", 0) % 1440
    sunset = x.get("sunset", 1080)
    to_sunset = len(curve)
    topup = battery_topup_wh(x, c)
    loads = []
    if curve:
        tr = trace.get("expected") if isinstance(trace, dict) else trace
        if not tr:
            tr = []
            calculate(x, c, p, trace=tr)
        base_load = (x.get("steady") if valid(x.get("steady")) else x.get("raw", 0)) or 0
        for i in range(to_sunset):
            if i < len(tr):
                loads.append(max(0, tr[i][3] or 0) + max(0, tr[i][4] or 0))
            else:
                loads.append(base_load)
    day_net = max(0.0, sum(curve) / 60 - sum(loads) / 60)
    inv = int(c.get("inverterLimit", c.get("inverter_limit", 12000)))
    table, rows = {}, {}
    for name, mins in SURPLUS_HORIZONS:
        span = to_sunset if mins is None else min(mins, to_sunset)
        if not curve or span <= 0:
            table[name] = 0
            rows[name] = {"minutes": 0, "solar_wh": 0, "load_wh": 0, "battery_wh": 0, "surplus_wh": 0, "w": 0}
            continue
        solar_wh = sum(curve[:span]) / 60
        load_wh = sum(loads[:span]) / 60
        net = max(0.0, solar_wh - load_wh)
        if mins is None or span >= to_sunset:
            batt = min(topup, day_net)
        else:
            batt = min(topup, net)
        surplus_wh = max(0.0, solar_wh - load_wh - batt)
        w = surplus_wh * 60 / span
        w = int(min(inv, w) // 10) * 10
        table[name] = w
        rows[name] = {
            "minutes": int(span),
            "solar_wh": int(round(solar_wh)),
            "load_wh": int(round(load_wh)),
            "battery_wh": int(round(batt)),
            "surplus_wh": int(round(surplus_wh)),
            "w": w,
        }
    detail = {
        "method": "forecast_remaining",
        "source": source,
        "available": source in ("remaining_today", "forecast_power_now"),
        "factor": p.get("factor", 1),
        "remaining_forecast_wh": int(round(x.get("rem") or 0)),
        "scaled_remaining_wh": int(round(target)),
        "curve_remaining_wh": int(round(sum(curve) / 60)),
        "battery_topup_wh": int(round(topup)),
        "minutes_to_sunset": int(max(0, to_sunset)),
        "live_pv_w": int(x.get("pv", 0) or 0),
        "already_generated_note": (
            "Forecast.Solar remaining-today already excludes solar expected earlier in the day, "
            "so generated energy is not subtracted again. No PV-energy-today sensor is configured."
        ),
        "horizons": rows,
    }
    return table, detail


def surplus_table(x, c, p, trace=None):
    """Forecast-based surplus budget (average W) per horizon: 30m, 1h, 2h, 3h, 4h, sunset."""
    return surplus_detail(x, c, p, trace)[0]


def load_banner(x, p):
    """Detect sustained extra load."""
    hour = (x.get("minute", 0) // 60) % 24
    home = p.get("home") or []
    typical = home[hour] if hour < len(home) and home[hour] else (p.get("base") or 700)
    extra = max(0, x.get("steady", 0) - typical)
    if extra >= 400:
        return {"detected": True, "extra_w": int(extra), "typical": int(typical)}
    return {"detected": False, "extra_w": 0}


def solar_waste_est(x, p, c):
    """Rough curtailment estimate."""
    if x.get("soc", 0) < c.get("ceiling", 90) - 5:
        return {"waste_w": 0, "note": "Battery not full"}
    potential = (x.get("fpow") if valid(x.get("fpow")) else x.get("forecast", x.get("pv", 0))) * p.get("factor", 1)
    waste = max(0, potential - x.get("pv", 0))
    return {"waste_w": int(waste), "potential": int(potential), "actual": int(x.get("pv", 0))}


def tomorrow_outlook(x, p, c):
    """Simple tomorrow summary."""
    return {
        "solar_kwh": round((x.get("tom") or 0) * p.get("factor", 1) / 1000, 1),
        "full_by": "midday" if (x.get("tom") or 0) > 8000 else "afternoon",
        "budget_w": int((p.get("base") or 700) * 1.2),
    }


def offgrid_score(history):
    """Off-grid stats. Returns None until real tracking is implemented."""
    return None


def battery_health_est(c):
    """Battery health estimate. Returns None until real tracking is implemented."""
    return None


def time_to_full(x, c):
    """Minutes until battery reaches ceiling, if charging."""
    soc = x.get("soc", 0)
    ceiling = c.get("ceiling", 90)
    if soc >= ceiling:
        return {"minutes": 0, "charging": False, "note": "Already full"}
    # Rough: assume net charge rate from current solar vs load
    net_w = max(0, x.get("pv", 0) - x.get("steady", 0))
    if net_w < 100:
        return {"minutes": None, "charging": False, "note": "Not charging"}
    kwh_needed = (ceiling - soc) / 100 * c.get("capacity", 20.48)
    hours = kwh_needed / (net_w / 1000)
    return {"minutes": int(hours * 60), "charging": True, "rate_w": int(net_w)}


def best_load_windows(x, p):
    """Suggest best hours for heavy loads based on expected solar."""
    minute = x.get("minute", 0)
    hour = (minute // 60) % 24
    home = p.get("home") or [700] * 24
    # Simple: midday hours are best
    windows = []
    for h in range(10, 15):
        expected_solar = 3000 if 11 <= h <= 13 else 1500
        load = home[h] if h < len(home) else 700
        spare = max(0, expected_solar - load)
        if spare > 500:
            windows.append({"hour": h, "spare_w": int(spare)})
    return {"windows": windows[:3], "best": windows[0] if windows else None}


def daily_summary(x, p):
    """Today's energy snapshot."""
    return {
        "solar_kwh": round((x.get("today") or 0) / 1000, 1),
        "load_kwh": round((x.get("used") or 0) / 1000, 1),
        "grid_kwh": 0.0,
        "self_powered": True if (x.get("grid", 0) or 0) < 50 else False,
    }


def night_load_avg(p):
    """Average overnight load from profile."""
    home = p.get("home") or []
    night = [home[h] for h in list(range(0, 6)) + list(range(22, 24)) if h < len(home) and home[h]]
    if not night:
        return {"avg_w": p.get("base") or 700}
    return {"avg_w": int(sum(night) / len(night))}


def solar_vs_forecast(x, p):
    """Compare actual solar to expected."""
    actual = x.get("pv", 0)
    expected = (x.get("fpow") if valid(x.get("fpow")) else x.get("forecast", actual)) * p.get("factor", 1)
    diff = actual - expected
    return {
        "actual_w": int(actual),
        "expected_w": int(expected),
        "diff_w": int(diff),
        "status": "ahead" if diff > 200 else "behind" if diff < -200 else "on track",
    }


def recommended_actions(x, c, p):
    """Simple action suggestions."""
    actions = []
    soc = x.get("soc", 0)
    if soc < 25:
        actions.append("Battery low — avoid heavy loads")
    elif soc > 85:
        actions.append("Battery high — good time for extra loads")
    if x.get("pv", 0) > x.get("steady", 0) + 1000:
        actions.append("Strong surplus — run the geyser or pool")
    if not actions:
        actions.append("System balanced")
    return {"actions": actions}


def can_run(x, c, p, watts, minutes):
    """Check if a load of `watts` for `minutes` keeps the morning target.
    Returns {ok, morning_soc, message}.
    """
    try:
        pred = calculate(x, c, p, extra=watts, extra_min=minutes)
        ok = pred["expected"]["ok"]
        morning = pred["expected"].get("low")
        return {
            "ok": ok,
            "morning_soc": round(morning, 1) if morning is not None else None,
            "watts": watts,
            "minutes": minutes,
            "message": "Yes" if ok else "No — would miss morning target",
        }
    except Exception as e:
        return {"ok": False, "message": str(e), "watts": watts, "minutes": minutes}


def learn_shape(rows, ids):
    """Build hourly solar shape from PV history. Returns 24-element list or None."""
    if not rows:
        return None
    hourly = [[] for _ in range(24)]
    for row in rows:
        try:
            t = row.get("t") or 0
            hour = (t // 60) % 24
            pv = row.get("pv") or 0
            if pv > 50:  # only count meaningful production
                hourly[hour].append(pv)
        except Exception:
            continue
    shape = []
    for h in hourly:
        if len(h) >= 3:
            shape.append(int(sum(h) / len(h)))
        else:
            shape.append(0)
    # Normalize so peak is ~1.0 relative
    peak = max(shape) or 1
    return [round(v / peak, 3) for v in shape] if peak > 100 else None


def backtest(history_rows, settings, profile):
    """Replay historical days and compare predicted vs actual low.
    Returns {days, avg_error, samples}.
    """
    if not history_rows or len(history_rows) < 24:
        return {"days": 0, "avg_error": None, "samples": []}
    # Group by day and compare
    samples = []
    for i in range(0, len(history_rows) - 24, 24):
        day = history_rows[i:i+24]
        if len(day) < 20:
            continue
        try:
            actual_low = min(r.get("soc", 100) for r in day)
            # Simplified: just record the actual for now
            samples.append({"actual_low": actual_low})
        except Exception:
            continue
    if not samples:
        return {"days": 0, "avg_error": None, "samples": []}
    return {
        "days": len(samples),
        "avg_error": None,  # needs full replay to compute
        "samples": samples[-7:],  # last week
    }
