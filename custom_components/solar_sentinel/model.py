"""Local, appliance-independent forecast. Power in W, energy in Wh, time in SAST."""

import math
import re
from datetime import datetime, timedelta, timezone
from statistics import median

ZONE = timezone(timedelta(hours=2))
INV = "sensor.home_entrance_home_inverter_"
DEFAULT_IDS = {
    "soc": INV + "battery_state_of_charge",
    "batteryPower": INV + "battery_power",
    "gridVoltage": INV + "grid_voltage",
    "load": INV + "p_load",
    "pv": "sensor.total_solar_panel_power",
    "pv1": INV + "pv1_charger_power",
    "pv2": INV + "pv2_charger_power",
    "grid": "sensor.grid_import_power",
    "signedGrid": INV + "p_grid",
    "heater": "sensor.geyser_circuit_breaker_power",
    "energy": "sensor.geyser_circuit_breaker_energy",
    "breaker": "switch.geyser_circuit_breaker",
    "autoRun": "input_boolean.input_boolean_geyser_auto_run",
    "ranToday": "input_boolean.input_boolean_geyser_ran_today",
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
    "solarMode": "auto",
    "mcMode": "compare",
    "mcTarget": 95,
    "chargeLimit": 0,
    "pvPeak": 12000,
    "inverterLimit": 12000,
    "geyserWatts": 3000,
}
OPTIONAL_SETTINGS = {
    "solarMode",
    "mcMode",
    "mcTarget",
    "geyserWatts",
    "pvPeak",
    "inverterLimit",
    "chargeLimit",
}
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
            DEFAULT_IDS[k].split(".")[0] + r"\.[a-z0-9_]{1,240}", v
        ):
            raise ValueError("Invalid sensor")
    if (
        ids["autoRun"] == ids["ranToday"]
        or ids["pv1"] == ids["pv2"]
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
        "chargeLimit": (0, 30000),
        "pvPeak": (500, 30000),
        "geyserWatts": (500, 15000),
        "inverterLimit": (500, 30000),
    }.items():
        if k in OPTIONAL_SETTINGS and k not in c:
            continue
        if not valid(c[k]) or not lo <= c[k] <= hi:
            raise ValueError("Invalid " + k)
    if c.get("mcMode", "compare") not in ("off", "compare", "active"):
        raise ValueError("Invalid simulation mode")
    risk = c.get("mcTarget", 95)
    if type(risk) is not int or risk not in (70, 80, 90, 95, 99):
        raise ValueError("Invalid simulation target")
    if c.get("solarMode", "auto") not in ("auto", "original", "adaptive"):
        raise ValueError("Invalid solarMode")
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


def solar_selection(history, tables, day, c, learned, trained):
    """Score only forecasts saved before each measured hour. Compare like hours."""
    actual = original = adaptive = 0.0
    days = hours = 0
    for d in range(1, 15):
        samples = []
        for h in range(24):
            t = day - d * 86400 + h * 3600
            pairs = history.get(str(t), {})
            if not pairs:
                continue
            pv = tables["pv"].get(t, {}).get("mean")
            peak = tables["soc"].get(t, {}).get("max")
            if not (
                valid(pv)
                and 0 <= pv <= c.get("pvPeak", 12000)
                and valid(peak)
                and 0 <= peak < c["ceiling"] - 2
            ):
                continue
            # Give each actual hour one vote even when both horizons exist.
            errors = [(abs(a - pv), abs(b - pv)) for a, b in pairs.values()]
            first, second = zip(*errors, strict=True)
            samples.append((pv, sum(first) / len(errors), sum(second) / len(errors)))
        if len(samples) < 3:
            continue
        days += 1
        hours += len(samples)
        for measured, first, second in samples:
            actual += measured
            original += first
            adaptive += second

    def error(n):
        return round(100 * n / actual, 2) if actual else None

    use = trained and days >= 5 and actual > 0 and error(adaptive) < error(original)
    return dict(
        days=days,
        hours=hours,
        original=error(original),
        adaptive=error(adaptive),
        automatic="adaptive" if use else "original",
        learned=learned if trained else None,
    )


def with_solar_mode(profile, settings):
    """Choose a source independently of scoring, also for cached profiles and drafts."""
    score = profile.get("solarAccuracy")
    if not score:
        return dict(profile, factor=1)
    mode = settings.get("solarMode", "auto")
    # In profiles saved before manual selection, selected was always the winner.
    automatic = score.get("automatic", score.get("selected", "original"))
    selected = automatic if mode == "auto" else mode
    learned = score.get("learned")
    if not valid(learned) or learned <= 0:
        selected = "original"
    return dict(
        profile,
        factor=learned if selected == "adaptive" else 1,
        solarAccuracy=dict(score, automatic=automatic, selected=selected, mode=mode),
        solarSpread=profile.get("solarSpreads", {}).get(
            selected, profile.get("solarSpread", 0.25)
        ),
    )


def record_solar(history, now, x, p, c):
    """Freeze paired estimates in private HA storage, separate from sensor attributes."""
    start = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    for key in list(history):
        if int(key) < start - 15 * 86400:
            del history[key]
    learned = p.get("solarAccuracy", {}).get("learned")
    if learned is None or x.get("sun_missing"):
        return
    minute = x["minute"]

    def save(t, kind, a, b):
        if t > now.timestamp():
            history.setdefault(str(t), {})[kind] = [round(a, 2), round(b, 2)]

    # Compare the provider and its correction before any user safety margin.
    # Freeze the last available evening estimate for each hour tomorrow.
    if minute >= x["sunset"] and x.get("tom_known"):
        weights, total = solar_weights(active_shape(p), x["sunrise"], x["sunset"])
        for h, w in enumerate(weights):
            if w:
                raw = w * x["tom"] / total
                cap = (
                    hourly_limits(p, c)[h]
                    * max(0, min(60, x["sunset"] - 60 * h, 60 * (h + 1) - x["sunrise"]))
                    / 60
                )
                save(
                    start + 86400 + h * 3600,
                    "evening",
                    min(cap, raw),
                    min(cap, raw * learned),
                )
    # Record the next hour including partial daylight at sunrise or sunset.
    target = (minute // 60 + 1) * 60
    if (
        40 <= minute % 60 <= 50
        and target + 60 > x["sunrise"]
        and target < x["sunset"]
        and x.get("rem_known")
    ):

        def estimate(factor):
            if x["predawn"]:
                # Match the overnight forecast's allocation over the full day.
                weights, total = solar_weights(
                    active_shape(p), x["sunrise"], x["sunset"]
                )
                hour = target // 60
                daylight = min(60, target + 60 - x["sunrise"], x["sunset"] - target)
                return min(
                    hourly_limits(p, c)[hour] * daylight / 60,
                    weights[hour] * x["rem"] * factor / total,
                )
            curve, _, _ = forecast_daylight_curve(
                x, dict(c, weather=100), dict(p, factor=factor)
            )
            return sum(curve[target - minute : target - minute + 60]) / 60

        save(start + target * 60, "today", estimate(1), estimate(learned))


def hourly_limits(p, c):
    """Limit central estimates to demonstrated output for each SAST hour."""
    peak = c.get("pvPeak", 12000)
    observed = p.get("hourlyMax") or [None] * 24
    return [min(v, peak) if valid(v) and v > 0 else peak for v in observed]


def daily_power(x, c, p, wh, shape=None):
    shape = shape or active_shape(p)
    _, total = solar_weights(shape, x["sunrise"], x["sunset"])
    limits = hourly_limits(p, c)
    return [min(limits[h], value * wh / total) for h, value in enumerate(shape)]


def solar_weights(shape, rise, sunset):
    weights = [
        v * max(0, min(60, sunset - 60 * h, 60 * (h + 1) - rise)) / 60
        for h, v in enumerate(shape)
    ]
    return weights, sum(weights) or 1


def train(rows, ids, c, now, solar_history=None):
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
            elif good(t):
                hours[h].append(avg("load", t))
            a, f, peak = (
                avg("pv", t),
                avg("forecastPower", t),
                tables["soc"].get(t, {}).get("max"),
            )
            not_throttled = valid(peak) and 0 <= peak < c["ceiling"] - 2
            if valid(a) and 0 <= a <= pv_cap and not_throttled:
                pv_hours[h].append(a)
            if (
                all(valid(x) for x in (a, f, peak))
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
                not valid(avg("heater", t))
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
    comparison = solar_selection(
        solar_history or {}, tables, day, c, factor, len(ratios) >= 3
    )

    def spread_for(correction):
        if len(ratios) < 5:
            return 0.25
        deviation = median(abs(x - correction) for x in ratios)
        return round(clamp(1.5 * deviation, 0.12, 0.45), 3)

    raw_shape = [round(median(v)) if len(v) >= 3 else None for v in pv_hours]
    shape_counts = [len(v) for v in pv_hours]
    learned_peak = max([v for v in raw_shape if v] or [0])
    default_peak = max(DEFAULT_SHAPE) or 1
    if learned_peak >= 100:
        learned_shape = [
            v
            if v is not None
            else round(DEFAULT_SHAPE[h] * learned_peak / default_peak)
            for h, v in enumerate(raw_shape)
        ]
        light_hours = {h for h, value in enumerate(raw_shape) if value and value >= 50}
        covered = all(
            light_hours.intersection(group)
            for group in (range(5, 10), range(10, 14), range(14, 19))
        )
        shape_source = "learned" if len(light_hours) >= 8 and covered else "default"
    else:
        learned_shape = None
        shape_source = "default"
    default_cycle = 4500 if has_heater_stats else 0
    profile = {
        "home": home,
        "counts": [len(v) for v in hours],
        "cycle": round(median(cycles)) if len(cycles) >= 3 else default_cycle,
        "heatAt": round(median(starts)) if len(starts) >= 3 else 780,
        "heaterW": round(median(powers)) if len(powers) >= 3 else 3000,
        "heatDays": len(cycles),
        "solarAccuracy": comparison,
        "solarDays": len(ratios),
        "solarHours": solar_hours,
        "spread": spread,
        "solarSpreads": {"original": spread_for(1), "adaptive": spread_for(factor)},
        "base": base,
        "nights": len(vals),
        "nightEnd": end * 1000,
        "series": [round(x) if x is not None else None for x in nights],
        "shape": learned_shape,
        "shapeCounts": shape_counts,
        # Sustained output, never instantaneous peaks or curtailed hours.
        "hourlyMax": [max(v) if len(v) >= 5 and max(v) > 0 else None for v in pv_hours],
        "shapeSource": shape_source,
        "trained": int(now.timestamp()),
    }
    return with_solar_mode(profile, c)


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


def heating(x, p):
    """Reserve one daily cycle, retaining partial usage across heater pauses."""
    running = x["heater"] > 300
    used = x.get("used")
    cycle = p["cycle"]
    if not cycle and (
        running or x.get("heater_known") or (used or 0) > 0 or x.get("meter_known")
    ):
        cycle = 4500
    remaining = max(0, cycle - (used or 0))
    unknown = used is None or x.get("meter_estimated", False)
    if running:
        remaining = max(250, remaining)
        state = "Running"
    elif not cycle:
        state = "No history"
    elif remaining <= min(250, cycle * 0.08):
        remaining = 0
        state = "Complete"
    elif unknown:
        state = "Uncertain"
    elif used:
        state = "Paused"
    else:
        state = "Pending"
    return dict(state=state, remaining=remaining)


# Read-only model of the smart breaker schedule, in local minutes.
NOON, CLOSE, OFF = 720, 960, 1020
AUTO_MIN, MANUAL_MIN = 90, 45
LAST_START = OFF - AUTO_MIN


def schedule(x, c, p):
    """Account for measured heating independently of the HA schedule."""
    start = x["minute"]
    switch = x.get("breaker")
    auto = x.get("autoRun")
    ran = x.get("ranToday")
    on = switch is True or x["heater"] > 300
    manual = on and auto is False
    active = on and not manual
    # A daily meter includes manual runs. Only legacy payloads without a
    # helper field rely on it. An unavailable HA helper is explicitly None.
    assumed = (
        "ranToday" not in x and not manual and heating(x, p)["state"] == "Complete"
    )
    done = (
        ran is True or (active and auto is True) or assumed or x.get("autoSeen", False)
    )
    watts = c.get("geyserWatts", 3000)
    # Five equivalent minutes exclude brief toggles and standby draw.
    measured = x.get("metered_wh") or 0
    credited = not done and measured >= watts / 12
    possible_start = not done and not x["predawn"] and start < CLOSE
    pending = possible_start and not credited
    age = x.get("breakerAge", 0)
    duration = MANUAL_MIN if manual else AUTO_MIN
    remaining = max(0, duration - age) if on else 0
    expired = on and not remaining
    if expired:
        # HA may have restarted during a delay. Do not assume the switch is off.
        remaining = 1440 - start
    power = max(watts, x["heater"]) if on else watts
    if expired:
        state = "Check breaker"
    elif manual:
        state = "Manual"
    elif active:
        state = "Auto running"
    elif switch is False and auto is True and x.get("autoSeen"):
        # The HA delay keeps autoRun on even after the breaker is switched off.
        # Only trust a run we actually observed. The helper alone can precede
        # a failed switch-on. No claim about water temperature or who stopped it.
        state = "Switched off"
    elif auto is True or (
        ran is True and not x.get("autoSeen") and not (x.get("used") or 0)
    ):
        state = "Check run"
    elif credited:
        state = "Heating recorded"
    elif done:
        state = "Run recorded"
    elif x["predawn"]:
        state = "Before sunrise"
    else:
        state = "Pending" if pending else "No run recorded"
    unverified = any(x.get(k) is None for k in ("breaker", "autoRun", "ranToday"))
    if (active and auto is None) or (switch is False and x["heater"] > 300):
        state = "Check run"
    if (
        not expired
        and auto is True
        and active
        and start + remaining > OFF
        and not x["predawn"]
    ):
        state = "Late run"
    info = dict(
        state=state,
        unverified=unverified,
        scheduled=pending,
        optionalStart=possible_start and credited,
        meteredWh=measured,
        manual=manual,
        running=on,
        uncertain=(unverified and (pending or on or x.get("used") is None))
        or expired
        or state == "Check run",
        cycle=watts * AUTO_MIN / 60,
        remaining=(remaining * power + int(pending) * AUTO_MIN * watts) / 60,
        activeMinutes=remaining,
        power=power,
        watts=watts,
        expired=expired,
        latest=LAST_START,
        blocked=state in ("Check run", "Late run") or expired,
    )
    return info


def calculate(
    x,
    c,
    p,
    extra=0,
    extra_min=0,
    trace=None,
    shape=None,
    *,
    budget=None,
    earlier_cut=None,
):
    """One minute timeline shared by the display, service and sustained-load search."""
    start = x["minute"] + 1440 * int(x["predawn"])
    sunset, rise = x["sunset"], x["sunrise"]
    day = start < 1440
    base = p["base"] if c["adaptive"] and p["base"] is not None else c["base"]
    held = max(base, x["steady"])
    home = [
        max(base, v) if v is not None else base + max(0, HOME[h] - 674)
        for h, v in enumerate(p["home"])
    ]
    profile = shape or active_shape(p)
    curve, source, target = forecast_daylight_curve(x, c, p, profile)
    next_energy = (x["tom"] if day else x["rem"]) * p["factor"] * c["weather"] / 100
    pv_cap = c.get("pvPeak", 12000)
    inverter = c.get("inverterLimit", 12000)
    charge_limit = c.get("chargeLimit") or float("inf")
    tomorrow_w = daily_power(x, c, p, next_energy, profile)
    heat = schedule(x, c, p)
    pending = heat["scheduled"]
    # The aircon may have just started. Do not smooth away the new load.
    if pending:
        held = max(held, x["raw"])
    stop = start + heat["activeMinutes"]
    slots = []
    for t in range(start, 2160):
        i = t - start
        h = t // 60 % 24
        hot = heat["power"] if t < stop else 0
        possible = hot
        if (
            not pending
            and heat["state"] == "No run recorded"
            and x.get("used") is None
            and day
            and t < 1440
        ):
            possible = max(
                hot, min(heat["watts"], max(0, heat["cycle"] * 60 - i * heat["watts"]))
            )
        typical = home[h]
        ongoing = max(held, typical)
        if i < 15:
            ongoing = max(x["raw"], x["steady"]) if pending else x["steady"]
        if i < 2:
            ongoing = x["raw"]
        usual = min(ongoing, typical)
        normal = (
            ongoing
            if i < 15
            else max(
                base, typical + (p.get("nightAdjustment", 0) if 1320 <= t < 1680 else 0)
            )
        )
        reserve = c["margin"] * 60000 / (1860 - sunset) if sunset <= t < 1860 else 0
        pv = 0
        if rise <= t % 1440 + 0.5 < sunset:
            if t >= 1440:
                pv = tomorrow_w[h]
            elif i < len(curve):
                pv = curve[i]
                # Blend back from measured shortfall over fifteen minutes.
                # Do not penalise curtailed panels at the charge ceiling.
                if i < 15 and x["soc"] < c["ceiling"] - 2 and x.get("pv_known", True):
                    pv = min(pv, x["pv"] + (pv - x["pv"]) * i / 15)
            elif i < 15 and not x.get("sun_missing"):
                pv = min(pv_cap, x["pv"])
        slots.append((t, pv, hot, possible, ongoing, usual, normal, reserve))
    length = len(slots)
    charge = c["chargePct"] / 100 / (600 * c["capacity"])
    discharge = 100 / c["dischargePct"] / (600 * c["capacity"])
    ceiling, grid_level, goal = c["ceiling"], c["gridLevel"], c["goal"]

    def run(n, scenario=0, cap=math.inf, label=None, watts=0, minutes=0, check=False):
        b = x["soc"]
        low = b if start >= sunset else math.inf
        when = start
        grid = 0 if b <= grid_level else None
        one = at_sunrise = b
        evening = None
        spare = math.inf
        full = start if b >= ceiling else None
        morning_full = None
        overloaded = False
        trigger = None
        # A level already high after noon cannot retrigger until it drops first.
        above = b > 89
        whole_readings = float(x["soc"]).is_integer()
        eligible = not heat["blocked"] and not (
            pending
            and (
                x.get("sun_missing")
                or x.get("pv_known") is False
                or source == "unavailable"
            )
        )
        record = [] if label and trace is not None else None
        cover = 0
        dawn = None
        for i, (t, pv, hot, possible, ongoing, usual, normal, reserve) in enumerate(
            slots
        ):
            demand = (
                normal if label == "typical" else ongoing if i < n else min(usual, cap)
            )
            if scenario and i >= 15:
                demand = max(base, demand - scenario * p["spread"])
                pv = min(pv_cap, pv * (1 + scenario * p["solarSpread"]))
            if scenario < 0:
                hot = possible
            if (pending or heat["optionalStart"]) and trigger is None and t < CLOSE:
                # Use 90% for projected whole-percent reports. A live fractional
                # reading above 89 already satisfies the HA numeric condition.
                high = b > 89 if (i == 0 or above or not whole_readings) else b >= 90
                if (
                    t >= NOON
                    and (t == NOON or not above)
                    and high
                    and (not heat["running"] or t > stop)
                ):
                    trigger = t
                above = high
            if trigger is not None and t < trigger + AUTO_MIN:
                hot = heat["watts"]
            if i < minutes:
                demand += watts
            if demand + hot > inverter:
                overloaded = True
                if check:
                    return False
            if check and pending and t >= LAST_START and trigger is None:
                return False
            net = pv - demand - hot - reserve
            before = b
            if net > 0:
                b += min(max(0, ceiling - b), min(charge_limit, net) * charge)
            else:
                b += net * discharge
            spill = max(0, net - max(0, b - before) / charge)
            if record is not None:
                if label == "expected":
                    record.append((t, b, pv, demand, hot, spill))
                else:
                    record.append(b)
            if i < 60:
                spare = min(spare, spill)
                one = b
            if t < sunset <= t + 1:
                evening = before + (b - before) * (sunset - t)
                low = evening
                when = round(sunset)
            if t + 1 >= sunset and b < low:
                low, when = b, t + 1
            if t + 1 == round(1440 + rise):
                at_sunrise = b
            if b >= ceiling:
                if full is None:
                    full = t + 1
                if t >= 1440 + rise and morning_full is None:
                    morning_full = t + 1
            if grid is None and b <= grid_level:
                grid = i + 1
            if check and (grid is not None or low < goal):
                return False
            if t >= 1440 + rise and dawn is None:
                cover = cover + 1 if net >= 0 else 0
                if cover >= 15:
                    dawn = t - 14
        protected = eligible and (
            not pending or (trigger is not None and trigger <= LAST_START)
        )
        if check:
            return protected
        if record is not None:
            if isinstance(trace, dict):
                trace[label] = record
            elif label == "expected":
                trace.extend(record)
        return dict(
            low=round(max(0, low), 2),
            ok=grid is None and low >= goal and not overloaded and protected,
            geyser_ok=protected,
            geyser_start=trigger,
            geyser_end=trigger + AUTO_MIN if trigger is not None else None,
            grid=grid,
            one=round(max(0, one), 2),
            rise=round(max(0, at_sunrise), 2),
            spare=int(spare // 10) * 10,
            when=when,
            evening=evening,
            full=full,
            morning_full=morning_full,
            dawn=dawn,
            overloaded=overloaded,
        )

    if budget is not None:
        # All offered loads must pass the same complete trajectory as can_run.
        def fits(watts, minutes):
            return run(length, watts=watts, minutes=minutes, check=True)

        budget.update(
            _budget(
                x,
                c,
                p,
                [row[1] for row in slots[: len(curve)]],
                source,
                target,
                slots,
                fits,
            )
        )
        return
    keep = run(length, label="expected", watts=extra, minutes=extra_min)
    if extra_min:
        return {"expected": keep}
    when = cap = None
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
    # A risk-based plan can only shorten the existing deadline. Re-run the
    # minute model so all chart points and schedule estimates use the same plan.
    if earlier_cut is not None and 0 <= earlier_cut < (
        length if when is None else when
    ):
        when = earlier_cut
    planned = (
        keep
        if when is None
        else run(when, cap=cap if cap is not None else math.inf, label="planned")
    )
    if isinstance(trace, dict) and when is None:
        trace["planned"] = [v[1] for v in trace["expected"]]
    if pending:
        immediate = run(0)
        heat["ifReducedNow"] = immediate["geyser_start"]
        heat["atCurrentLoad"] = keep["geyser_start"]
        heat["plannedStart"] = planned["geyser_start"]
        heat["plannedEnd"] = planned["geyser_end"]
        # Latest cut that preserves the start attainable by switching off now.
        if planned["ok"] and immediate["ok"] and immediate["geyser_start"] is not None:
            lo, hi = (
                0,
                min(
                    when if when is not None else length,
                    immediate["geyser_start"] - start,
                )
                + 1,
            )
            while hi - lo > 1:
                mid = (lo + hi) // 2
                trial = run(mid)
                if trial["ok"] and trial["geyser_start"] == immediate["geyser_start"]:
                    lo = mid
                else:
                    hi = mid
            heat["noDelayMinutes"] = lo
    return dict(
        expected=keep,
        cautious=run(length, -1, label="cautious"),
        optimistic=run(length, 1, label="optimistic"),
        typical=run(0, label="typical"),
        planned=planned,
        reduce_in=when,
        limit=cap,
        base=base,
        heat=heat,
        next_w=min(slots[when][5], cap if cap is not None else math.inf)
        if when is not None
        else held,
        start=start,
        source=source,
    )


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


SURPLUS_HORIZONS = (
    ("30m", 30),
    ("1h", 60),
    ("2h", 120),
    ("3h", 180),
    ("4h", 240),
    ("sunset", None),
)


def forecast_daylight_curve(x, c, p, shape=None):
    """Uncurtailed forecast PV (W) for each minute from now to sunset today.

    The learned/default hourly solar shape is scaled so that its integral from now to
    sunset equals Forecast.Solar's *remaining today* energy x learned factor x weather
    adjustment. Live PV is never used, because the MPPT throttles PV to the load when
    the battery is full or the load is low.

    Returns (curve, source, target_wh). source is one of:
      "remaining_today"  - scaled from Forecast.Solar remaining today
      "forecast_power_now" - remaining today unavailable in daylight: shape fitted to
                             Forecast.Solar power-production-now instead
      "unavailable"     - no usable forecast (curve empty)
      "night"           - before sunrise, after sunset or predawn (curve empty)
    """
    minute = x.get("minute", 0) % 1440
    sunrise = x.get("sunrise", 300)
    sunset = x.get("sunset", 1080)
    if x.get("predawn") or minute < sunrise or minute >= sunset:
        return [], "night", 0.0
    shape = shape or active_shape(p)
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
    limits = hourly_limits(p, c)

    def bounded(scale):
        return [min(limits[(t0 + i) // 60], w * scale) for i, w in enumerate(weights)]

    if rem > 0:
        target = rem * factor * weather
        if shape_wh > 0:
            scale = target / shape_wh
            curve = bounded(scale)
        else:
            # Shape has no daylight left: spread the remaining energy evenly.
            n = max(1, len(weights))
            curve = [
                min(limits[t // 60], target * 60 / n)
                if sunrise <= t + 0.5 < sunset
                else 0
                for t in range(t0, t1)
            ]
        return curve, "remaining_today", sum(curve) / 60
    if x.get("rem_known") and x.get("rem") == 0:
        return [0.0] * len(weights), "remaining_today", 0.0
    fpow = x.get("fpow")
    if valid(fpow) and fpow > 0 and shape_wh > 0:
        hour_now = shape[(t0 // 60) % 24] or 0
        ref = hour_now if hour_now > 0 else (sum(weights) / len(weights))
        scale = fpow * factor * weather / ref if ref > 0 else 0
        curve = bounded(scale)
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
    out = {}
    calculate(x, c, p, budget=out)
    return out["table"], out["detail"]


def _budget(x, c, p, curve, source, target, slots, fits):
    to_sunset = len(curve)
    if x.get("sun_missing") or x.get("heating_unbounded") or x.get("pv_known") is False:
        to_sunset = 0
    topup = battery_topup_wh(x, c)
    loads = [row[4] + row[3] for row in slots[:to_sunset]]
    day_net = max(0.0, sum(curve) / 60 - sum(loads) / 60)
    inv = int(c.get("inverterLimit", c.get("inverter_limit", 12000)))
    table, rows = {}, {}
    for name, mins in SURPLUS_HORIZONS:
        span = to_sunset if mins is None else mins if mins <= to_sunset else 0
        if not curve or span <= 0:
            table[name] = 0
            rows[name] = {
                "minutes": 0,
                "solar_wh": 0,
                "load_wh": 0,
                "battery_wh": 0,
                "surplus_wh": 0,
                "w": 0,
            }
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
        upper = max(0, int(min(inv - max(loads[:span]), w) // 10))
        lo, hi = 0, upper + 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if fits(mid * 10, span):
                lo = mid
            else:
                hi = mid
        w = lo * 10
        table[name] = w
        rows[name] = {
            "minutes": int(span),
            "solar_wh": int(round(solar_wh)),
            "load_wh": int(round(load_wh)),
            "battery_wh": int(round(batt)),
            "potential_wh": round(surplus_wh),
            "surplus_wh": w * span / 60,
            "w": w,
        }
    detail = {
        "method": "forecast_remaining",
        "source": source,
        "available": bool(to_sunset),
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
    return dict(table=table, detail=detail)


def surplus_table(x, c, p, trace=None):
    """Forecast-based surplus budget (average W) per horizon: 30m, 1h, 2h, 3h, 4h, sunset."""
    return surplus_detail(x, c, p, trace)[0]


def load_banner(x, p):
    """Detect sustained extra load."""
    hour = (x.get("minute", 0) // 60) % 24
    home = p.get("home") or []
    typical = (
        home[hour] if hour < len(home) and home[hour] else (p.get("base") or HOME[hour])
    )
    extra = max(0, x.get("steady", 0) - typical)
    if extra >= 400:
        return {"detected": True, "extra_w": int(extra), "typical": int(typical)}
    return {"detected": False, "extra_w": 0}


def solar_waste_est(x, p, c):
    """Rough curtailment estimate."""
    if x.get("soc", 0) < c.get("ceiling", 90) - 5:
        return {"waste_w": 0, "note": "Battery not full"}
    curve, _, _ = forecast_daylight_curve(x, c, p)
    potential = curve[0] if curve else 0
    waste = max(0, potential - x.get("pv", 0))
    return {
        "waste_w": int(waste),
        "potential": int(potential),
        "actual": int(x.get("pv", 0)),
    }


def tomorrow_outlook(x, p, c, result):
    full = result["expected"]["morning_full"] if not x["predawn"] else None
    scale = p["factor"] * c["weather"] / 100
    if x.get("sun_missing"):
        remaining = None
    elif x["predawn"]:
        remaining = None
        if x.get("rem_known", True):
            power = daily_power(x, c, p, x["rem"] * scale)
            remaining = sum(solar_weights(power, x["sunrise"], x["sunset"])[0])
    elif x["minute"] >= x["sunset"]:
        remaining = 0
    else:
        curve, source, _ = forecast_daylight_curve(x, c, p)
        remaining = sum(curve) / 60 if source != "unavailable" else None
    # The battery trajectory stops at noon. Estimate peak power over the
    # entire next calendar day using the same hourly shape and panel limit.
    tomorrow = x.get("tom")
    known = x.get("tom_known", True) and valid(tomorrow) and tomorrow >= 0
    wh = tomorrow * scale if known else None
    peak = None
    if wh is not None and not x.get("sun_missing"):
        power = daily_power(x, c, p, wh)
        weights, _ = solar_weights(power, x["sunrise"], x["sunset"])
        wh = sum(weights)
        peak = round(max((v for v, w in zip(power, weights) if w), default=0) / 1000, 2)
    return dict(
        remaining_kwh=round(remaining / 1000, 2) if remaining is not None else None,
        solar_kwh=round(wh / 1000, 2) if wh is not None else None,
        peak_kw=peak,
        full_minute=full,
        covered=not x["predawn"],
    )


def time_to_full(x, c, result):
    full = result["expected"]["full"]
    rate = x["pv"] - x["raw"] - (x["heater"] if x["heater"] > 300 else 0)
    return dict(
        minutes=full - result["start"] if full is not None else None,
        charging=rate > 0 and x["soc"] < c["ceiling"],
        rate_w=rate,
    )


def night_load_avg(p):
    """Average overnight load from profile."""
    home = p.get("home") or []
    night = [
        home[h]
        for h in list(range(0, 6)) + list(range(22, 24))
        if h < len(home) and home[h]
    ]
    if not night:
        return {"avg_w": p.get("base") or 700}
    return {"avg_w": int(sum(night) / len(night))}


def solar_vs_forecast(x, p, c):
    """Compare actual solar to expected."""
    actual = x.get("pv", 0)
    curve, source, _ = forecast_daylight_curve(x, c, p)
    if not curve:
        return dict(status=source, actual_w=actual)
    expected = curve[0]
    diff = actual - expected
    return {
        "actual_w": int(actual),
        "expected_w": int(expected),
        "diff_w": int(diff),
        "status": "ahead" if diff > 200 else "behind" if diff < -200 else "on track",
    }


def can_run(x, c, p, watts, minutes):
    result = dict(ok=False, watts=watts, minutes=minutes, morning_soc=None)
    if (
        not valid(watts)
        or not 0 <= watts <= 30000
        or not valid(minutes)
        or minutes != int(minutes)
        or not 1 <= minutes <= 720
    ):
        return {**result, "message": "Check watts (0–30000) and whole minutes (1–720)"}
    if minutes > 2160 - x["minute"] - 1440 * int(x["predawn"]):
        return {
            **result,
            "message": "Requested duration extends beyond the noon forecast",
        }
    # Overnight projections end at noon and cannot verify the following
    # afternoon's cycle. Apply the same restriction on both sides of midnight.
    next_rise = x["sunrise"] + (0 if x["predawn"] else 1440)
    if (x["predawn"] or x["minute"] >= x["sunset"]) and x[
        "minute"
    ] + minutes > next_rise:
        return {
            **result,
            "message": "Recheck after sunrise for the daily geyser window",
        }
    if x.get("sun_missing") or x.get("heating_unbounded") or x.get("pv_known") is False:
        return {**result, "message": "Insufficient history for a reliable load check"}
    pred = calculate(x, c, p, extra=watts, extra_min=int(minutes))["expected"]
    message = (
        "Yes"
        if pred["ok"]
        else "Above inverter limit"
        if pred["overloaded"]
        else "Daily geyser start or finish at risk"
        if not pred["geyser_ok"]
        else "Morning target at risk"
    )
    return {
        **result,
        "ok": pred["ok"],
        "morning_soc": round(pred["low"], 1),
        "geyser_start": pred["geyser_start"],
        "geyser_end": pred["geyser_end"],
        "message": message,
    }
