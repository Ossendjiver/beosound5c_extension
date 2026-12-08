"""Estimate standard-distance triathlon splits from dated Garmin evidence."""

from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from statistics import median

from race_fatigue import compare_fatigue, fatigue_inputs, recovery_history, run_factors


HISTORY_DAYS = 84
EVIDENCE_DAYS = 84
RUN_PREDICTION_DAYS = 21
SWIM_TYPES = {"lap_swimming": "pool", "open_water_swimming": "open water"}
BIKE_TYPES = {"cycling", "road_biking", "gravel_cycling", "cyclocross"}
RUN_KEYS = ("time5K", "time10K", "timeHalfMarathon")


@dataclass(frozen=True)
class Race:
    swim: int
    bike: int
    run_prediction: str
    run_factors: tuple[float, float, float]
    t1: int
    t2: int


# Faster, central and slower run scenarios. These are model assumptions, not study coefficients.
RACES = {
    "sprint": Race(750, 20_000, "time5K", (1.02, 1.05, 1.10), 120, 90),
    "olympic": Race(1500, 40_000, "time10K", (1.04, 1.08, 1.15), 150, 120),
    "half": Race(1900, 90_000, "timeHalfMarathon", (1.06, 1.12, 1.23), 210, 150),
}


def _number(value):
    return value if isinstance(value, (int, float)) and isfinite(value) and value > 0 else None


def _day(value):
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return None


def _predictions(rows):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        day = _day(row.get("calendarDate"))
        times = {key: _number(row.get(key)) for key in RUN_KEYS}
        if day and any(times.values()):
            result[day] = times
    return result


def _activities(rows):
    samples = []
    activity_dates = []
    for row in rows:
        kind = (row.get("activityType") or {}).get("typeKey", "")
        stamp = row.get("startTimeLocal")
        day = _day(stamp)
        if not day:
            continue
        if kind in SWIM_TYPES or kind in BIKE_TYPES or kind == "multi_sport" or "running" in kind:
            activity_dates.append(stamp)
        if row.get("parent"):
            continue
        source = SWIM_TYPES.get(kind) or ("road" if kind in BIKE_TYPES else None)
        distance = _number(row.get("distance"))
        seconds = _number(row.get("movingDuration")) or _number(row.get("duration"))
        if not source or not distance or not seconds:
            continue
        # Reject very short samples and clearly implausible device readings.
        speed = distance / seconds
        if source == "road":
            if distance < 10_000 or not 2.8 <= speed <= 14:
                continue
        elif distance < 500 or not 0.35 <= speed <= 2:
            continue
        samples.append((day, source, distance, seconds / distance))
    return sorted(samples, reverse=True), max(activity_dates, default="")


def _split(samples, metres, day, swim):
    if not samples:
        return None, None, None
    if swim:
        open_water = [s for s in samples if s[1] == "open water" and s[2] >= 0.65 * metres]
        samples = open_water or [s for s in samples if s[1] == "pool"] or samples
    longest = max(s[2] for s in samples)
    threshold = 0.65 * min(longest, metres)
    chosen = [sample for sample in samples if sample[2] >= threshold][:5]
    pace = median(s[3] for s in chosen)
    longest = max(s[2] for s in chosen)
    newest, source, _, _ = chosen[0]
    extrapolation = max(1, metres / longest)
    time = round(metres * pace * extrapolation ** 0.06 * (1.04 if source == "pool" else 1))
    varied = median(abs(s[3] - pace) / pace for s in chosen)
    old = (day - newest).days > 42
    short = longest < 0.65 * metres
    margin = (0.06 + min(0.08, varied) + (0.07 if old else 0) + (0.08 if short else 0)
              + (0.04 if source == "pool" else 0) + (0.04 if len(chosen) == 1 else 0))
    return time, margin, {"source": source, "last": newest.isoformat(), "count": len(chosen),
                          "longest": round(longest), "older": old, "short": short}


def _point(day, samples, predictions, readiness=None, fatigue=None):
    window = [sample for sample in samples if 0 <= (day - sample[0]).days < EVIDENCE_DAYS]
    prediction_dates = [d for d in predictions if 0 <= (day - d).days <= RUN_PREDICTION_DAYS]
    swims = [s for s in window if s[1] != "road"]
    rides = [s for s in window if s[1] == "road"]
    formats = {}
    for name, race in RACES.items():
        swim, sw_margin, swim_input = _split(swims, race.swim, day, True)
        bike, bk_margin, bike_input = _split(rides, race.bike, day, False)
        run_date = max((d for d in prediction_dates if predictions[d].get(race.run_prediction)), default=None)
        run_base = predictions[run_date][race.run_prediction] if run_date else None
        (faster, central, slower), adjustment = run_factors(race.run_factors, bike, run_base, readiness,
                                                          fatigue or ([], []))
        run = round(run_base * central) if run_base else None
        legs = {"swim": swim, "t1": race.t1, "bike": bike, "t2": race.t2, "run": run}
        total = low = high = None
        if all((swim, bike, run)):
            transitions = race.t1 + race.t2
            total = sum(legs.values())
            low = round(swim * (1 - sw_margin) + bike * (1 - bk_margin) + run_base * faster + transitions * 0.75)
            high = round(swim * (1 + sw_margin) + bike * (1 + bk_margin) + run_base * slower + transitions * 1.5)
        formats[name] = {"total": total, "low": low, "high": high, "legs": legs,
                         "swim_input": swim_input, "bike_input": bike_input,
                         "garmin_run": run_base, "garmin_date": run_date.isoformat() if run_date else None,
                         "fatigue": adjustment}
    return {"date": day.isoformat(), "formats": formats}


def refresh_estimates(client, today, rows, previous):
    """Seed from Garmin's daily predictor, then keep one estimate per local day."""
    samples, latest_activity = _activities(rows)
    day_key = today.isoformat()
    readiness = recovery_history(client, today, previous)
    if (previous.get("checked") == day_key and previous.get("latest_activity") == latest_activity
            and previous.get("fatigue_checked") == day_key and previous.get("readiness") == readiness):
        return previous

    first = today - timedelta(days=HISTORY_DAYS - 1)
    points = {p["date"]: p for p in previous.get("points", []) if first <= date.fromisoformat(p["date"]) <= today}
    backfilled = previous.get("backfilled", False)
    historical = []
    if not backfilled:
        historical = client.get_race_predictions(first.isoformat(), today.isoformat(), "daily") or []
        backfilled = bool(historical)
    latest = client.get_race_predictions()
    predictions = _predictions([previous.get("prediction"), *historical, latest])
    if backfilled and not previous.get("backfilled"):
        for offset in range(HISTORY_DAYS - 1):
            day = first + timedelta(days=offset)
            points.setdefault(day.isoformat(), _point(day, samples, predictions))
    inputs = fatigue_inputs(client, today, rows)
    points[day_key] = _point(today, samples, predictions, readiness.get(day_key, {}).get("score"),
                            compare_fatigue(today, readiness, inputs))
    last = max((day for day in predictions if day <= today), default=None)
    prediction = (predictions[last] | {"calendarDate": last.isoformat()}) if last else None
    return {"checked": day_key, "latest_activity": latest_activity, "readiness": readiness, "fatigue_checked": day_key,
            "prediction": prediction, "backfilled": backfilled,
            "points": [points[key] for key in sorted(points)]}
