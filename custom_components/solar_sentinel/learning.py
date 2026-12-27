"""Score fixed-time forecasts against later observations. No retrospective fitting."""

from statistics import median

from .model import clamp


def adjustment(data, settings):
    """Only adapt typical demand. Never discount a measured sustained load."""
    nights = [r for r in data.get("nights", []) if r["clean"]]
    if len(nights) < 7 or not settings["adaptive"]:
        return 0
    # Reconstruct residual relative to the unadjusted profile. Half gain and
    # bounded correction avoid chasing individual unusually quiet nights.
    factor = settings["capacity"] * 10 * settings["dischargePct"] / 600
    residual = [r["applied"] + r["typical4"] * factor for r in nights[-30:]]
    return round(clamp(median(residual) * 0.5, -150, 150))


def overnight(data, minute, x, forecast, traces, profile):
    """Issue at 22:00 SAST. Finalise after noon, including solar recovery."""
    check = data.get("overnight")
    if check and not 0 <= minute - check["last"] <= 2:
        data.pop("overnight")
        check = None
    if x["minute"] == 1320 and not check:
        obs = {}
        for label in ("expected", "typical"):
            obs[label] = {
                "four": (
                    traces[label][359][1] if label == "expected" else traces[label][359]
                ),
                "rise": forecast[label]["rise"],
                "low": forecast[label]["low"],
            }
        check = data["overnight"] = dict(
            issued=minute,
            last=minute,
            revision=data.get("revision", 0),
            predictions=obs,
            rise=120 + round(x["sunrise"]),
            low=x["soc"],
            risk=forecast["expected"]["grid"] is not None,
            imported=False,
            unknown=False,
            reduced=False,
            demand=x["steady"],
            deadline=forecast["reduce_in"],
            applied=profile.get("nightAdjustment", 0),
            uncertain=forecast["heat"]["uncertain"] or x.get("sun_missing", False),
        )
    if not check:
        return
    elapsed = minute - check["issued"]
    check["last"] = minute
    check["low"] = min(check["low"], x["soc"])
    check["imported"] |= (x["grid"] or 0) > 100
    check["unknown"] |= x["grid"] is None
    if x["steady"] < check["demand"] - 400 and not check["reduced"]:
        check["reduced"] = elapsed or 1
    if elapsed == 360:
        check["four"] = x["soc"]
    if elapsed == check["rise"]:
        check["sunrise"] = x["soc"]
    if elapsed < 840:
        return
    data.pop("overnight")
    if check["unknown"] or "four" not in check or "sunrise" not in check:
        return
    row = dict(
        issued=check["issued"],
        revision=check["revision"],
        imported=check["imported"],
        risk=check["risk"],
        reduced=check["reduced"],
        rise=check["rise"],
        deadline=check["deadline"],
        applied=check["applied"],
        clean=not check["imported"] and not check["uncertain"],
    )
    for name, values in check["predictions"].items():
        for key, obs, suffix in (
            ("four", "four", "4"),
            ("rise", "sunrise", "Rise"),
            ("low", "low", "Low"),
        ):
            row[name + suffix] = round(values[key] - check[obs], 2)
    data["nights"] = (data.get("nights", []) + [row])[-30:]


def report(data):
    rows = data.get("nights", [])
    result = {
        "samples": sum(r["clean"] for r in rows),
        "total": len(rows),
        "missed": sum(r["imported"] and not r["risk"] for r in rows),
        "false": sum(
            r["risk"] and not r["imported"] and not r["reduced"] for r in rows
        ),
        "changed": sum(bool(r["reduced"]) for r in rows),
    }
    # A later load reduction cannot invalidate an earlier observation.
    # Legacy rows without a sunrise timestamp keep the conservative cutoff.
    def eligible(row, name, metric):
        if name == "typical" or not row["reduced"]:
            return True
        cutoff = {"4": 360, "Rise": row.get("rise", 840), "Low": 840}
        return row["reduced"] > cutoff[metric]

    for name in ("expected", "typical"):
        for metric in ("4", "Rise", "Low"):
            k = name + metric
            errors = [
                r[k]
                for r in rows
                if r["clean"] and eligible(r, name, metric)
            ]
            if errors:
                result[k] = dict(
                    n=len(errors),
                    mae=round(sum(map(abs, errors)) / len(errors), 2),
                    bias=round(sum(errors) / len(errors), 2),
                )
    return result
