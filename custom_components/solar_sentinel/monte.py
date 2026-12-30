"""Local Monte Carlo forecasts, using the core engine's solar and load traces.

All outcomes compare the same random weather and demand for each candidate cut.
Times are SAST minutes on the chart axis. Power is W and charge is percent.
"""

from math import ceil, floor
from random import Random

from .model import AUTO_MIN, CLOSE, HOME, LAST_START, NOON, clamp

END = 2160


def _intervals(x, c, p, fc, trace):
    """Partition at all physical and chart boundaries, including the last short step."""
    start = fc["start"]
    base = fc["base"]
    house = [
        max(base, v) if v is not None else base + max(0, HOME[h] - 674)
        for h, v in enumerate(p["home"])
    ]
    stop = start + fc["heat"]["activeMinutes"]
    sunset = ceil(x["sunset"])
    times = set(range(start, END, 15))
    times.update(range(start, min(start + 15, END)))
    times.update(range(0, END, 60))
    times.update(
        [
            floor(x["sunset"] + 0.5),
            NOON,
            CLOSE,
            LAST_START,
            stop,
            stop + 1,
            sunset,
            1860,
            int(1440 + x["sunrise"] + 0.5),
            start + 2,
            start + 15,
            END,
        ]
    )
    if fc["reduce_in"] is not None:
        times.add(start + fc["reduce_in"])
    times = sorted(t for t in times if start <= t <= END)
    intervals = []
    for t, u in zip(times, times[1:]):
        i = t - start
        pv = sum(trace[j][2] for j in range(i, u - start)) / (u - t)
        load = trace[i][3]
        normal = min(load, house[t // 60 % 24])
        if fc["limit"] is not None:
            normal = min(normal, fc["limit"])
        buffer = c["margin"] * 60000 / (1860 - x["sunset"]) if sunset <= t < 1860 else 0
        hot = fc["heat"]["power"] if t < stop else 0
        intervals.append((t, u, pv, load, normal, buffer, hot))
    return intervals


def _paths(intervals, x, c, p, fc, seed, scale, count):
    """Draw path-wide and serially correlated errors, never new noise per cutoff.

    Solar and demand scales come from HA's measured dispersions or their existing
    cold-start defaults. Capacity, SOC resolution and conversion jitter are
    bounded modelling assumptions, not claims of measured battery health.
    """
    random = Random(seed)
    normal = random.gauss
    start = fc["start"]
    pv_cap = c.get("pvPeak", 12000)
    charge_limit = c.get("chargeLimit") or float("inf")
    load_sd = p["spread"] * scale
    solar_sd = p["solarSpread"] * scale
    max_load = c.get("inverterLimit", 12000)
    heat = fc["heat"]
    hot = heat["watts"]
    # Metered daily Wh / element W estimates equivalent on-minutes, not the
    # water temperature or a shorter timer. Keep full instantaneous headroom.
    learned = (
        p.get("heatDays", 0) >= 3 and p.get("cycle", 0) > 0 and p.get("heaterW", 0) > 0
    )
    mean_on = (
        clamp(60 * p["cycle"] / p["heaterW"], 1, AUTO_MIN) if learned else AUTO_MIN
    )
    resolution = 0.5 if float(x["soc"]).is_integer() else 0.05
    for _ in range(count):
        capacity = c["capacity"] * clamp(normal(1, 0.018 * scale), 0.9, 1.1)
        charge = clamp(normal(c["chargePct"], 0.8 * scale), 1, 100) / (60000 * capacity)
        discharge = (
            100
            / clamp(normal(c["dischargePct"], 0.8 * scale), 1, 100)
            / (600 * capacity)
        )

        def rate(net, charge=charge, discharge=discharge):
            return min(net, charge_limit) * charge if net > 0 else net * discharge

        offset = random.uniform(-resolution, resolution) * min(1, scale)
        initial = clamp(x["soc"] + offset, 0, max(c["ceiling"], x["soc"]))
        on_minutes = AUTO_MIN
        if learned and scale:
            on_minutes = round(
                clamp(normal(mean_on, 0.1 * mean_on * scale), 1, AUTO_MIN)
            )
        active_end = start + heat["activeMinutes"]
        if (
            learned
            and scale
            and heat["running"]
            and not heat["manual"]
            and not heat["expired"]
            and x.get("heater_known")
        ):
            remaining = max(0, on_minutes - x.get("breakerAge", 0))
            active_end = min(
                active_end, start + max(5 if x["heater"] > 300 else 0, remaining)
            )
        demand_day = normal(0, load_sd * 0.55)
        cloud, load = normal(0, 1), normal(0, 1)
        rows = []
        for t, u, pv, held, reduced, buffer, active in intervals:
            if (t - start) % 15 == 0:
                # AR(1) weather and household effects persist across nearby blocks.
                if t == start or t // 1440 != (t - 15) // 1440:
                    pv_day = normal(0, solar_sd * 0.8)
                cloud = 0.8 * cloud + 0.6 * normal(0, 1)
                load = 0.8 * load + 0.6 * normal(0, 1)
                blend = min(1, (t - start) / 60)
                sun = max(0, 1 + blend * (pv_day + solar_sd * 0.6 * cloud))
                error = blend * (demand_day + load_sd * 0.835 * load)
            # Vary the household component symmetrically. Keep the extra
            # appliance load identical across the paired hold/cut scenarios.
            delta = clamp(error, -reduced, reduced)
            keep = held + delta
            cut = reduced + delta
            heating = active * clamp((active_end - t) / (u - t), 0, 1) if active else 0
            power = min(pv_cap, pv * sun) - buffer - heating
            available = max_load - active
            rows.append(
                (
                    t,
                    u,
                    rate(power - keep),
                    rate(power - cut),
                    rate(power - keep - hot),
                    rate(power - cut - hot),
                    available - keep,
                    available - cut,
                )
            )
        yield rows, initial, on_minutes


def _run(path, x, c, fc, cut, band=None):
    """Apply a policy and resolve intra-step thermostat timer and SOC events.

    Non-chart trials can stop at the first failed constraint. Held trajectories
    continue without simulated grid support through noon, just like the chart.
    """
    start = fc["start"]
    rows, b, on_minutes = path
    observed = x["soc"]
    ceiling, grid, goal = c["ceiling"], c["gridLevel"], c["goal"]
    free, full, reserve = (
        min(b, observed) > grid,
        observed >= ceiling,
        start < x["sunset"] or min(b, observed) >= goal,
    )
    heat = fc["heat"]
    blocked = heat["blocked"]
    pending = heat["scheduled"]
    stop = start + heat["activeMinutes"]
    element = heat["watts"]
    sunset = ceil(x["sunset"])
    end_full = END if x["predawn"] else sunset
    integer = float(observed).is_integer()
    above = observed > 89
    trigger = None
    hot_end = 0
    ok = free and reserve and not blocked
    next_t = start + 15
    idx = 1
    for t, u, k, r, kh, rh, kw, rw in rows:
        keep = t < cut
        rate = k if keep else r
        headroom = kw if keep else rw
        if headroom < 0:
            ok = False
        if (pending or heat.get("optionalStart")) and trigger is None and t < CLOSE:
            # Apply HA's noon test and subsequent upward crossing only.
            high = (
                above if t == start else (b > 89 if above or not integer else b >= 90)
            )
            if (
                t >= NOON
                and (t == NOON or not above)
                and high
                and (not heat["running"] or t > stop)
            ):
                trigger = t
            above = high
            if t >= NOON and t >= stop and not high and rate > 0 and ceiling > 89:
                if integer and ceiling >= 90:
                    delay = ceil((90 - b) / rate)
                elif not integer:
                    delay = floor((89 - b) / rate) + 1
                else:
                    delay = u - t
                delay = max(1, delay)
                if t + delay < u:
                    trigger = t + delay
                    b = min(ceiling, b + delay * rate)
                    full |= b >= ceiling
                    t = trigger
            if trigger is not None:
                hot_end = trigger + on_minutes
            elif pending and t >= LAST_START and band is None:
                return False
        if trigger is not None and t < trigger + AUTO_MIN and headroom < element:
            ok = False
        if t < hot_end:
            end = min(u, hot_end)
            delta = (kh if keep else rh) * (end - t)
            b = (
                min(ceiling, b + delta)
                if delta > 0 and b < ceiling
                else b + min(0, delta)
            )
            if b <= grid:
                free = False
            if b >= ceiling and end <= end_full:
                full = True
            t = end
        if t < u:
            if rate > 0:
                if b < ceiling:
                    b = min(ceiling, b + rate * (u - t))
            else:
                b += rate * (u - t)
        if b <= grid:
            free = False
        if u >= sunset and b < goal:
            reserve = False
        if band is None:
            if not ok or not free or not reserve:
                return False
        else:
            if u <= end_full and b >= ceiling:
                full = True
            if u == next_t or u == END:
                band[idx].append(max(0, b))
                idx += 1
                next_t += 15
    heating = not pending or (trigger is not None and trigger <= LAST_START)
    success = ok and free and reserve and heating
    if band is None:
        return success
    return free, full, heating, reserve, success


def simulate(x, c, p, fc, traces, seed, scale=1.0, paths=1000):
    """Compare constant demand against reductions, with a hard deterministic bound.

    Identical 5-minute steps are batched into constant-rate intervals. Split
    them exactly when replaying a cutoff, so chart bins do not round a deadline.
    Each reported probability is a joint count from re-running that policy.
    """
    start = fc["start"]
    length = END - start
    if type(paths) is not int or not 1 <= paths <= 1000 or not 0 <= scale <= 3:
        raise ValueError("Invalid ensemble size or uncertainty multiplier")
    target = c.get("mcTarget", 95)
    limit = fc["reduce_in"] if fc["reduce_in"] is not None else length
    intervals = _intervals(x, c, p, fc, traces["expected"])
    t = [*range(start, END, 15), END]
    bands = [[x["soc"]] * paths] + [[] for _ in t[1:]]
    counts = [0] * 5
    population = list(_paths(intervals, x, c, p, fc, seed, scale, paths))
    for path in population:
        results = _run(path, x, c, fc, END, bands)
        for i, v in enumerate(results):
            counts[i] += v

    outcomes = {length: counts[-1]}

    def count(minutes):
        if minutes in outcomes:
            return outcomes[minutes]
        cut = start + minutes
        idx = next(idx for idx, row in enumerate(intervals) if row[1] > cut)
        n = 0
        for path in population:
            rows = path[0]
            if intervals[idx][0] == cut:
                n += _run(path, x, c, fc, cut)
            else:
                a, b, *rates = rows[idx]
                # Reuse all other time steps and all random draws across trials.
                rows[idx : idx + 1] = [(a, cut, *rates), (cut, b, *rates)]
                n += _run(path, x, c, fc, cut)
                rows[idx : idx + 2] = [(a, b, *rates)]
        outcomes[minutes] = n
        return n

    def passes(minutes):
        return count(minutes) * 100 >= paths * target

    viable = fc["planned"]["ok"] and passes(0)
    chosen = 0
    if viable:
        if passes(limit):
            chosen = limit
        else:
            lo, hi = 0, ceil(limit / 5)
            while hi - lo > 1:
                mid = (hi + lo) // 2
                if passes(5 * mid):
                    lo = mid
                else:
                    hi = mid
            chosen = 5 * lo

    def pct(n):
        return round(n * 100 / paths, 1)

    free, full, heating, reserve, success = map(pct, counts)
    keys = {0, chosen, limit, length}
    for m in (15, 30, 60, 90, 120, 180, 240, 360, 480, 720, 960, 1200):
        if 0 < m < length and len(keys) < 10:
            keys.add(m)
    keys.update(m for m in (chosen - 5, chosen + 5) if 0 <= m <= length)
    # Include useful intermediate horizons even when the search wasn't needed.
    options = [[m, pct(count(m))] for m in sorted(keys)]
    for band in bands:
        band.sort()

    def quantile(q):
        pos = (paths - 1) * q
        i, j = floor(pos), ceil(pos)
        return [
            round(values[i] + (pos - i) * (values[j] - values[i]), 1)
            for values in bands
        ]

    return dict(
        n=paths,
        start=start,
        t=t,
        low=quantile(0.05),
        median=quantile(0.5),
        high=quantile(0.95),
        gridFree=free,
        full=full if x["predawn"] or start < x["sunset"] else None,
        heating=heating if fc["heat"]["scheduled"] else None,
        reserve=reserve,
        success=success,
        options=options,
        cut=None if chosen == length else chosen,
        feasible=viable,
        planSuccess=pct(outcomes[chosen]),
        scale=scale,
    )
