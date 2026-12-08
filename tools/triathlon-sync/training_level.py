"""Compare recorded training and recovery with the pre-70.3 training block."""

from datetime import date, timedelta
from math import isfinite
from statistics import median

from race_estimates import BIKE_TYPES
from race_fatigue import compare_fatigue, fatigue_inputs, recovery_history


DAY = timedelta(days=1)
WINDOW = 28
PRE_RACE_DAYS = 56


def _day(row):
    return date.fromisoformat(row["startTimeLocal"][:10])


def _kind(row):
    return (row.get("activityType") or {}).get("typeKey", "")


def _value(value):
    return value if isinstance(value, (int, float)) and isfinite(value) and value > 0 else None


def _middle(values):
    values = [value for value in values if value is not None]
    return round(median(values), 2) if values else None


def _active(row):
    return _value(row.get("movingDuration")) or _value(row.get("duration"))


def _recorded_rows(rows):
    return {row["activityId"]: row for row in rows if row.get("activityId") and row.get("startTimeLocal")
            and not row.get("manualActivity")}.values()


def _race_date(rows):
    races = {_day(row) for row in rows if _kind(row) == "multi_sport"
             and 104_000 <= (_value(row.get("distance")) or 0) <= 121_000}
    return next(iter(races)) if len(races) == 1 else None


def _peak_end(rows, race):
    first = race - PRE_RACE_DAYS * DAY
    days = {}
    for row in rows:
        day, kind = _day(row), _kind(row)
        if first <= day < race and not row.get("parent") and (
                kind in BIKE_TYPES or kind in {"virtual_cycling", "indoor_cycling"}
                or "swim" in kind or "running" in kind):
            days[day] = days.get(day, 0) + (_active(row) or 0)
    if not days:
        return None
    return max((race - offset * DAY for offset in range(1, PRE_RACE_DAYS - WINDOW + 2)),
               key=lambda end: (sum(days.get(end - offset * DAY, 0) for offset in range(WINDOW)), end))


def _query(client, name, first, last, **params):
    try:
        return getattr(client, name)(first.isoformat(), last.isoformat(), **params)
    except Exception as error:
        print(f"Training level input {name} unavailable ({type(error).__name__}).")
        return None


def _rows(data, key=None):
    if key and isinstance(data, dict):
        data = data.get(key)
    return data if isinstance(data, list) else []


def _vo2(rows):
    daily = {"RUNNING": {}, "CYCLING": {}}
    for row in rows:
        for field in ("generic", "cycling"):
            entry = row.get(field) or {}
            sport = str(entry.get("sport", "CYCLING" if field == "cycling" else "")).upper()
            value = _value(entry.get("vo2MaxValue")) or _value(entry.get("vo2MaxPreciseValue"))
            if value and sport in daily and entry.get("calendarDate"):
                daily[sport][entry["calendarDate"]] = value
    return {"vo2_run": _middle(daily["RUNNING"].values()), "vo2_bike": _middle(daily["CYCLING"].values())}


def _window(client, end, activity_rows, readiness):
    first = end - (WINDOW - 1) * DAY
    rows = [r for r in activity_rows if first <= _day(r) <= end]
    standalone, bricks = fatigue_inputs(client, end, rows)
    pairs, _ = compare_fatigue(end, readiness, (standalone, bricks))
    pace = {"swim": [], "bike": []}
    for row in rows:
        kind, distance, seconds = _kind(row), _value(row.get("distance")), _active(row)
        if row.get("parent") or not distance or not seconds:
            continue
        speed = distance / seconds
        if kind == "lap_swimming" and distance >= 500 and 0.35 <= speed <= 2:
            pace["swim"].append(100 / speed)
        if kind in BIKE_TYPES and distance >= 10_000 and 2.8 <= speed <= 14:
            pace["bike"].append(3.6 * speed)

    hrv = _query(client, "get_hrv_data_range", first, end)
    heart = _query(client, "get_rhr_daily", first, end)
    body = _query(client, "get_body_composition", first, end)
    vo2 = _query(client, "get_max_metrics_range", first, end)
    cycling = _query(client, "get_max_metrics_range", first, end, sport="CYCLING")
    # Use one value per day so multiple weigh-ins do not outweigh the rest of the window.
    weights = {r["calendarDate"]: r for r in sorted(_rows(body, "dateWeightList"), key=lambda r: r.get("date", 0))
               if r.get("calendarDate") and _value(r.get("weight"))}
    masses = [r["weight"] / 1000 if r["weight"] > 1000 else r["weight"] for r in weights.values()]
    metrics = {
        "swim": _middle(pace["swim"]), "bike": _middle(pace["bike"]),
        "run": _middle(1000 * r.moving / r.distance for r in standalone),
        "brick": _middle((ratio - 1) * 100 for _, _, ratio in pairs),
        "hrv": _middle(_value(r.get("lastNightAvg")) for r in _rows(hrv, "hrvSummaries")),
        "readiness": _middle(entry["score"] for day, entry in readiness.items()
                             if first.isoformat() <= day <= end.isoformat()),
        "mass": _middle(masses), "rhr": _middle(_value(r.get("value")) for r in _rows(heart)),
        "fat": _middle(_value(r.get("bodyFat")) for r in weights.values()),
        **_vo2([*_rows(vo2), *_rows(cycling)]),
    }
    return {"start": first.isoformat(), "end": end.isoformat(), "metrics": metrics, "brick_pairs": len(pairs),
            "complete": all(source is not None for source in (hrv, heart, body, vo2, cycling))}


def refresh_training_level(client, today, rows, readiness, previous, race_override=None):
    key = today.isoformat()
    if previous.get("checked") == key and previous.get("race_override") == race_override:
        return previous
    same_race = previous.get("race_override") == race_override
    race = race_override or (previous.get("race") if same_race else None)
    peak = previous.get("peak") if same_race else None
    if not peak or not peak["complete"]:
        # Identify the race once, or limit the fetch to its final eight build weeks.
        start = date.fromisoformat(race) - PRE_RACE_DAYS * DAY if race else date(2026, 1, 1)
        finish = date.fromisoformat(race) - DAY if race else min(today, date(2026, 12, 31))
        if start <= finish:
            past = _query(client, "get_activities_by_date", start, finish)
            if isinstance(past, list):
                as_recorded = list(_recorded_rows(past))
                race_day = date.fromisoformat(race) if race else _race_date(as_recorded)
                if race_day:
                    race = race_day.isoformat()
                    end = _peak_end(as_recorded, race_day)
                    if end:
                        peak = _window(client, end, as_recorded, recovery_history(client, end, {}))
    current = _window(client, today, _recorded_rows(rows), readiness)
    return {"checked": key, "race": race, "race_override": race_override, "peak": peak, "current": current}
