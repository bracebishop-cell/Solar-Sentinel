"""Backend payload builders for Solar Sentinel visuals."""

from datetime import timedelta

from .model import DEFAULT_SHAPE, active_shape, calculate, forecast_daylight_curve, surplus_detail, valid


def _start_axis(x):
    return x["minute"] + (1440 if x["predawn"] else 0)


def _epoch(now, t_axis, predawn=False):
    """Axis minute (0..2160) -> UTC epoch seconds. When predawn, 1440 is today's midnight."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if predawn:
        midnight -= timedelta(days=1)
    return int((midnight + timedelta(minutes=t_axis)).timestamp())


def build_series(x, c, p, now, res=None, traces=None, step=15):
    """Downsampled forecast series from now to noon tomorrow."""
    if traces is None or res is None:
        traces = {}
        res = calculate(x, c, p, trace=traces)
    tr = traces.get("expected") or []
    caut = traces.get("cautious") or []
    opt = traces.get("optimistic") or []
    if not tr:
        return None
    start = _start_axis(x)
    pre = bool(x.get("predawn"))
    idx = [0] + [
        i for i in range(1, len(tr)) if (tr[i][0] + 1 - start) % step == 0
    ]
    if idx[-1] != len(tr) - 1:
        idx.append(len(tr) - 1)
    r1 = lambda v: round(max(0.0, v), 1)
    return {
        "step_min": step,
        "t": [_epoch(now, start if i == 0 else tr[i][0] + 1, pre) for i in idx],
        "soc": {
            "expected": [r1(x["soc"] if i == 0 else tr[i][1]) for i in idx],
            "cautious": [
                r1(x["soc"] if i == 0 else caut[i])
                for i in idx
                if i == 0 or i < len(caut)
            ],
            "optimistic": [
                r1(x["soc"] if i == 0 else opt[i])
                for i in idx
                if i == 0 or i < len(opt)
            ],
        },
        "pv_w": [round(tr[i][2]) for i in idx],
        "load_w": [round(tr[i][3]) for i in idx],
        "geyser_w": [round(tr[i][4]) for i in idx],
        "spill_w": [round(tr[i][5]) for i in idx],
        "marks": {
            "sunset": _epoch(
                now, x["sunset"] if start < 1440 else x["sunset"] + 1440, pre
            ),
            "sunrise": _epoch(now, 1440 + x["sunrise"], pre),
            "midnight": _epoch(now, 1440, pre),
        },
        "summary": {
            k: res["expected"][k] for k in ("low", "rise", "grid", "spare", "ok")
        },
    }


def expected_pv_now(x, c, p, series_pv_next=None):
    """Expected uncurtailed PV power (W) right now, from the forecast (never limited by live PV)."""
    curve, source, _ = forecast_daylight_curve(x, c, p)
    if curve:
        return curve[0]
    if source == "night":
        return 0
    fpow = x.get("fpow")
    if valid(fpow):
        return fpow * p.get("factor", 1) * c.get("weather", 100) / 100
    return 0


def surplus_gauges(x, c, p, budget_table, res=None, traces=None, detail=None):
    """Structured gauge payloads: forecast PV surplus now, forecast surplus next hour, forecast surplus budget."""
    if detail is None:
        table, detail = surplus_detail(x, c, p, traces)
        if not budget_table:
            budget_table = table
    pv_exp = expected_pv_now(x, c, p)
    load = x.get("raw", 0) or 0
    geyser = x.get("heater", 0) or 0
    daylight = detail["source"] != "night"
    pv_surplus = max(0, pv_exp - load - geyser) if daylight and detail["available"] else 0
    shape = active_shape(p)
    scale_max = int(c.get("pvPeak", max(max(shape) * 1.2, 6000)))
    inv_max = int(c.get("inverterLimit", 12000))
    return {
        "pv_surplus_now": {
            "w": int(pv_surplus // 10) * 10,
            "pv_expected_w": int(pv_exp),
            "pv_live_w": int(x.get("pv", 0) or 0),
            "load_w": int(load),
            "geyser_w": int(geyser),
            "source": detail["source"],
            "min": 0,
            "max": scale_max,
        },
        "spare_1h": {
            "w": int((budget_table or {}).get("1h", 0) or 0),
            "basis": "forecast surplus budget, next hour",
            "min": 0,
            "max": scale_max,
        },
        "budget": {
            "label": "Forecast surplus budget",
            "horizons": budget_table,
            "unit": "W",
            "min": 0,
            "max": inv_max,
            "meaning": (
                "Average extra power over each window from forecast solar still to come today "
                "(scaled by the learned factor), minus expected house load and the solar still "
                "needed to top the battery up to its ceiling. Live PV does not limit it."
            ),
            "detail": detail,
        },
    }


def shape_payload(p):
    """Compact learned vs default solar shape payload."""
    learned = p.get("shape")
    return {
        "source": p.get("shapeSource", "learned" if learned else "default"),
        "learned": learned or list(DEFAULT_SHAPE),
        "default": list(DEFAULT_SHAPE),
        "counts": p.get("shapeCounts", [0] * 24),
    }


def _forecast_potential(x, c, p, tr, start):
    """Forecast (uncurtailed) PV for the first 15 trace minutes, keyed by index."""
    shape = active_shape(p)
    rise, sunset = x["sunrise"], x["sunset"]
    day = start < 1440
    remaining = 0.0
    for t in range(start, 2160):
        i = t - start
        if t < 1440 and i >= 15 and rise <= t % 1440 + 0.5 < sunset:
            remaining += shape[(t // 60) % 24] / 60
    scale = min(1.6, max(0, (x.get("rem") or 0) * p.get("factor", 1) - (x.get("pv") or 0) * 0.25) / remaining) if remaining else 0
    total = sum(v * max(0, min(60, sunset - 60 * h) - max(0, rise - 60 * h)) / 60 for h, v in enumerate(shape)) or 1
    tomorrow = ((x.get("tom") if day else x.get("rem")) or 0) * p.get("factor", 1) / total
    cap = c.get("pvPeak", 12000)
    weather = c.get("weather", 100) / 100
    out = {}
    for i, row in enumerate(tr[:15]):
        t = row[0]
        light = rise <= t % 1440 + 0.5 < sunset
        w = shape[(t // 60) % 24]
        out[i] = 0 if not light else min(cap, w * (scale if t < 1440 else tomorrow) * weather)
    return out


def best_windows(x, c, p, now=None, traces=None, min_w=500, step=30):
    """Contiguous daylight blocks remaining today where forecast PV - load - geyser >= min_w."""
    if traces is None:
        traces = {}
        calculate(x, c, p, trace=traces)
    tr = traces.get("expected") or []
    start = _start_axis(x)
    # The first 15 minutes of the trace use live PV, which the MPPT throttles when the
    # battery is full or the load is low. Best windows are about solar that is available,
    # so use the forecast curve for those minutes instead.
    pot = _forecast_potential(x, c, p, tr, start)
    blocks, cur = [], None
    for i, (t, _b, power, demand, heat, _spill) in enumerate(tr):
        if i < 15 and i in pot:
            power = pot[i]
        if t >= 1440 and start < 1440:
            break
        gross = power - demand - heat
        in_day = x["sunrise"] <= (t % 1440) < x["sunset"]
        if gross >= min_w and in_day:
            if cur is None:
                cur = {"i0": i, "t0": t, "min": gross}
            cur["min"] = min(cur["min"], gross)
            cur["t1"] = t + 1
        elif cur is not None:
            blocks.append(cur)
            cur = None
    if cur:
        blocks.append(cur)
    out = []
    for b in blocks:
        dur = b["t1"] - b["t0"]
        if dur >= step:
            seg = tr[b["i0"] : b["i0"] + dur]
            item = {
                "start_min": b["t0"] % 1440,
                "end_min": b["t1"] % 1440,
                "minutes": dur,
                "min_surplus_w": int(b["min"] // 10) * 10,
                "avg_surplus_w": int(sum(s[2] - s[3] - s[4] for s in seg) / len(seg)),
                "spill_wh": int(sum(s[5] for s in seg) / 60),
            }
            if now is not None:
                pre = bool(x.get("predawn"))
                item["start"] = _epoch(now, b["t0"], pre)
                item["end"] = _epoch(now, b["t1"], pre)
            out.append(item)
    out.sort(key=lambda w: -w["avg_surplus_w"] * w["minutes"])
    return out[:3]
