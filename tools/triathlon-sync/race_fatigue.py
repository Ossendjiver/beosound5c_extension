"""Match Garmin brick runs to comparable standalone runs and recovery days."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from statistics import median


LOOKBACK_DAYS = 84
LOW_READINESS = 50
MIN_MATCHES = 3
TRANSITION = timedelta(minutes=20)
RUN_TYPES = {"running", "street_running", "track_running"}
RIDE_TYPES = {"cycling", "road_biking", "gravel_cycling", "indoor_cycling", "virtual_cycling"}


def _positive(value):
    return value if isinstance(value, (int, float)) and isfinite(value) and value > 0 else None


def _local(value):
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _optional(method, *args):
    try:
        return method(*args)
    except Exception as error:
        print(f"Garmin fatigue input {getattr(method, '__name__', 'request')} unavailable ({type(error).__name__}).")
        return None


def recovery_history(client, today, previous):
    """Keep Garmin's waking readiness only, before training changes the score."""
    first = today - timedelta(days=LOOKBACK_DAYS - 1)
    history = {day: v for day, v in previous.get("readiness", {}).items()
               if first.isoformat() <= day <= today.isoformat()}
    if previous.get("fatigue_checked") != today.isoformat():
        rows = _optional(client.get_training_readiness_range, first.isoformat(), today.isoformat())
        if isinstance(rows, list):
            for row in rows:
                if row.get("inputContext") == "AFTER_WAKEUP_RESET" and row.get("primaryActivityTracker", True):
                    _save_readiness(history, row, first, today)
    if today.isoformat() not in history:
        row = _optional(client.get_morning_training_readiness, today.isoformat())
        if isinstance(row, dict):
            _save_readiness(history, row, first, today)
    return history


def _save_readiness(history, row, first, last):
    stamp = _local(row.get("timestampLocal"))
    score = row.get("score")
    if not stamp or not first <= stamp.date() <= last or not isinstance(score, int) or not 0 <= score <= 100:
        return
    day = stamp.date().isoformat()
    when = stamp.isoformat()
    if day not in history or when < history[day]["when"]:
        history[day] = {"when": when, "score": score}


def _score(history, when):
    entry = history.get(when.date().isoformat())
    return entry["score"] if entry and entry["when"] <= when.isoformat() else None


@dataclass(frozen=True)
class Leg:
    key: str
    kind: str
    start: datetime
    elapsed: float
    moving: float
    distance: float
    heart_rate: float | None
    adjusted_speed: float | None
    elevation: float | None
    temperature: float | None


def _leg(row):
    kind = (row.get("activityType") or {}).get("typeKey")
    start = _local(row.get("startTimeLocal"))
    moving = _positive(row.get("movingDuration")) or _positive(row.get("duration"))
    elapsed = _positive(row.get("elapsedDuration")) or moving
    metres = _positive(row.get("distance"))
    key = row.get("activityId")
    if (not key or not start or not moving or row.get("manualActivity")
            or kind not in RUN_TYPES | RIDE_TYPES):
        return None
    heart_rate = _positive(row.get("averageHR"))
    elevation = row.get("elevationGain")
    if not isinstance(elevation, (int, float)) or not isfinite(elevation) or elevation < 0:
        elevation = None
    return Leg(str(key), kind, start, elapsed, moving, metres or 0, heart_rate,
               _positive(row.get("avgGradeAdjustedSpeed")), elevation, _positive(row.get("averageTemperature")))


def _looks_like_run(leg):
    return (leg.kind in RUN_TYPES and leg.distance >= 2000 and leg.moving >= 600
            and leg.elapsed <= 1.25 * leg.moving and leg.heart_rate and 85 <= leg.heart_rate <= 215
            and 1.5 <= leg.distance / leg.moving <= 6)


def _multisport_children(client, row):
    detail = _optional(client.get_activity, str(row["activityId"]))
    meta = (detail or {}).get("metadataDTO") or {}
    ids = meta.get("childIds") or []
    types = meta.get("childActivityTypes") or []
    children = []
    for index, key in enumerate(ids):
        if len(types) == len(ids) and str(types[index]).lower() not in RIDE_TYPES | RUN_TYPES:
            continue
        child = _optional(client.get_activity, str(key))
        if child and isinstance(child.get("summaryDTO"), dict):
            children.append(child["summaryDTO"] | {"activityId": key, "activityType": child.get("activityTypeDTO"),
                                                    "manualActivity": (child.get("metadataDTO") or {}).get("manualActivity")})
    return children


def fatigue_inputs(client, today, rows):
    first = today - timedelta(days=LOOKBACK_DAYS - 1)
    rows = [row for row in rows if (stamp := _local(row.get("startTimeLocal"))) and first <= stamp.date() <= today]
    by_key = {str(row["activityId"]): row for row in rows if row.get("activityId")}
    children = {str(row["activityId"]) for row in rows if row.get("activityId") and row.get("parentId")}
    for row in rows:
        if row.get("activityId") and ((row.get("activityType") or {}).get("typeKey") == "multi_sport" or row.get("parent")):
            for child in _multisport_children(client, row):
                key = str(child["activityId"])
                children.add(key)
                by_key.setdefault(key, child)
    legs = [leg for row in by_key.values() if (leg := _leg(row))]
    rides = [leg for leg in legs if leg.kind in RIDE_TYPES and leg.moving >= 1200]
    standalone, bricks = [], {}
    for run in sorted((leg for leg in legs if _looks_like_run(leg)), key=lambda leg: leg.start):
        candidates = [ride for ride in rides
                      if timedelta(minutes=-2) <= run.start - (ride.start + timedelta(seconds=ride.elapsed)) <= TRANSITION]
        if candidates:
            ride = max(candidates, key=lambda r: r.start)
            bricks.setdefault(ride.key, (ride, run))
        elif run.key not in children:
            standalone.append(run)
    return standalone, list(bricks.values())


def _comparable(run, control):
    if (run.key == control.key or abs((run.start.date() - control.start.date()).days) > 42
            or not 0.67 <= run.distance / control.distance <= 1.5 or abs(run.heart_rate - control.heart_rate) > 7):
        return None
    if run.temperature and control.temperature and abs(run.temperature - control.temperature) > 6:
        return None
    if run.adjusted_speed and control.adjusted_speed:
        ratio = control.adjusted_speed / run.adjusted_speed
    else:
        if run.elevation is None or control.elevation is None:
            return None
        if abs(run.elevation * 1000 / run.distance - control.elevation * 1000 / control.distance) > 5:
            return None
        ratio = (run.moving / run.distance) / (control.moving / control.distance)
    return ratio if 0.85 <= ratio <= 1.35 else None


def _matched_ratios(sessions, controls, allow):
    used = set()
    ratios = []
    for key, run, score in sorted(sessions, key=lambda item: item[1].start, reverse=True):
        candidates = [(control, ratio) for control, other in controls
                      if control.key not in used and allow(score, other) and (ratio := _comparable(run, control))]
        if not candidates:
            continue
        closest, ratio = min(candidates, key=lambda pair: (
            abs(pair[0].heart_rate - run.heart_rate), abs(pair[0].start - run.start)))
        used.add(closest.key)
        ratios.append((key, ratio))
    return ratios


def compare_fatigue(day, history, inputs):
    standalone, bricks = inputs
    controls = [(run, _score(history, run.start)) for run in standalone if run.start.date() <= day]
    brick_runs = [(ride.key, run, _score(history, ride.start)) for ride, run in bricks if run.start.date() <= day]
    # Compare recovered with recovered or low with low when both scores exist.
    brick_matches = dict(_matched_ratios(brick_runs, controls, lambda a, b: (
        a is not None and b is not None and (a < LOW_READINESS) == (b < LOW_READINESS) and abs(a - b) <= 20
    ) or a is None and b is None))
    # Identify the general recovery effect with standalone runs, separate from cycling.
    low = [(run.key, run, score) for run, score in controls if score is not None and score < LOW_READINESS]
    recovery = _matched_ratios(low, controls, lambda _a, b: b is not None and b >= LOW_READINESS)
    return ([(ride.moving, run.moving, brick_matches[ride.key]) for ride, run in bricks if ride.key in brick_matches],
            [ratio for _, ratio in recovery])


def run_factors(prior, bike, run, score, evidence):
    faster, central, slower = prior
    brick_pairs, recovery_pairs = evidence
    ratios = [ratio for ride_seconds, run_seconds, ratio in brick_pairs
              if bike and run and ride_seconds >= 0.55 * bike and run_seconds >= min(1200, 0.3 * run)]
    shift = 0
    if len(ratios) >= MIN_MATCHES:
        observed = min(1.24, max(1.0, median(ratios)))
        shift = (observed - central) * len(ratios) / (len(ratios) + 5)
    recovery = 0
    low = score is not None and score < LOW_READINESS
    if low and len(recovery_pairs) >= MIN_MATCHES:
        recovery = min(0.06, max(0, median(recovery_pairs) - 1)) * len(recovery_pairs) / (len(recovery_pairs) + 5)
    slow_buffer = 0.02 if low and len(recovery_pairs) < MIN_MATCHES else 0
    return (max(1, faster + shift), central + shift + recovery, slower + shift + recovery + slow_buffer), {
        "brick_pairs": len(ratios), "brick_pct": round((central + shift - 1) * 100, 1),
        "recovery_pairs": len(recovery_pairs), "recovery_pct": round(recovery * 100, 1), "readiness": score,
    }
