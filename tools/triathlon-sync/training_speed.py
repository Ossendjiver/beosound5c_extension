"""Session speed ranges and a once-per-week calibration from completed Garmin work."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median


DAY = timedelta(days=1)
# Seconds per 100 m (pool), seconds per km (run), and km/h (bike).
BASE = {"swimming": 115, "running": 290, "cycling": 27}
GOALS = {"swimming": 100, "running": 260, "cycling": 33}
LIMITS = {"swimming": (60, 220), "running": (200, 540), "cycling": (12, 45)}
WEEKLY_LIMIT = {"swimming": 2, "running": 5, "cycling": 0.5}
MIN_DISTANCE = {"swimming": 600, "running": 4000, "cycling": 15000}


def pace_string(seconds):
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def speed_string(value):
    return f"{value:g}"


def race_goal_summary(config, race):
    goals = GOALS | config.get("training_goals", {}) | race.get("goals", {})
    return (f"Race goals · Swim {pace_string(goals['swimming'])}/100 m"
            f" · Bike {speed_string(goals['cycling'])} km/h"
            f" · Run {pace_string(goals['running'])}/km")


@dataclass(frozen=True)
class SpeedTarget:
    low: float  # Garmin's range in metres per second
    high: float
    label: str


def session_target(session, kind="interval", note=""):
    sport = session.sport
    if sport not in BASE or (sport == "swimming" and kind == "recovery"):
        return None
    standard = session.speed_baseline if session.speed_baseline is not None else BASE[sport]
    gentle = kind in ("warmup", "cooldown")
    recovery_day = any(text in session.notes.lower() for text in ("recovery", "reduced load"))
    quality = "race effort" in note.lower()
    brick = session.title == "Brick run"
    goal = session.goal_speed
    race_goal = (session.race_goal_speed or goal) if quality else None
    factor = 1 + session.pace_adjustment / 100 if kind == "interval" else 1
    if sport == "cycling":
        offsets = (-6, -2) if gentle else (-4, 0) if recovery_day else (0, 3) if quality else (-2, 2)
        centre = round((race_goal or standard) * factor, 1)
        if race_goal is not None:
            offsets = (0, 2) if "70.3" in note else (-1, 1)
        lower, upper = (centre + n for n in offsets)
        return SpeedTarget(lower / 3.6, upper / 3.6, f"{speed_string(lower)}–{speed_string(upper)} km/h")
    if sport == "swimming":
        if goal is not None:
            standard = max(goal, standard)
        offsets = (5, 18) if gentle or recovery_day else (-5, 5)
        length = 100
    else:
        offsets = ((18, 40) if gentle or recovery_day else (5, 20) if brick else
                   (-10, 0) if quality else (-5, 10))
        length = 1000
    if race_goal is not None:
        offsets = (-3, 3) if sport == "swimming" else (-5, 5)
    elif kind == "recovery" and not recovery_day:
        offsets = (-5, 5)
    centre = round((race_goal or standard) / factor)
    fast, slow = (centre + n for n in offsets)
    unit = "/100 m" if length == 100 else "/km"
    return SpeedTarget(length / slow, length / fast, f"{pace_string(fast)}–{pace_string(slow)} {unit}")


def weekly_checkpoint(now, sunday_end=None):
    today = now.date()
    sunday = today - ((today.weekday() + 1) % 7) * DAY
    if sunday == today:
        earliest = datetime.combine(sunday, time(15), now.tzinfo)
        if now < max(earliest, sunday_end or earliest):
            sunday -= 7 * DAY
    return sunday


def _sample(row):
    kind = row["activityType"]["typeKey"].lower()
    if row.get("parent") or any(label in kind for label in
                               ("trail", "treadmill", "open_water", "virtual", "indoor", "e_bike", "ebike")):
        return None
    sport = next((s for s in BASE if s in kind), None)
    if sport is None:
        return None
    distance = float(row.get("distance") or 0)
    seconds = float(row.get("duration") or 0)
    moving = float(row.get("movingDuration") or 0)
    if distance < MIN_DISTANCE[sport] or seconds <= 0:
        return None
    if 0.5 * seconds <= moving <= seconds:
        seconds = moving
    scale = 100 if sport == "swimming" else 1000
    value = distance / seconds * 3.6 if sport == "cycling" else seconds * scale / distance
    low, high = LIMITS[sport]
    return (sport, value) if low <= value <= high else None


def review_baselines(config, now, rows, previous, sunday_end=None):
    sunday = weekly_checkpoint(now, sunday_end)
    through = sunday.isoformat()
    configured = BASE | config.get("training_speeds", {})
    if not previous:
        return {"through": through, "baselines": configured, "samples": {}, "configured": configured}
    old_configured = previous.get("configured", BASE)
    changes = {sport: value for sport, value in configured.items() if old_configured.get(sport) != value}
    if changes:
        previous = previous | {"baselines": previous["baselines"] | changes, "configured": configured}
    if previous["through"] >= through:
        return previous
    start = sunday - 6 * DAY
    race_days = {r["date"] for r in config["races"].values()}
    daily = {sport: {} for sport in BASE}
    identifiers = set()
    for row in rows:
        day = row["startTimeLocal"][:10]
        identifier = row["activityId"]
        if not start.isoformat() <= day <= through or day in race_days or identifier in identifiers:
            continue
        identifiers.add(identifier)
        result = _sample(row)
        if result:
            sport, value = result
            daily[sport].setdefault(day, []).append(value)
    standards = previous["baselines"].copy()
    for sport, samples in daily.items():
        if len(samples) < 2:
            continue
        typical = median(median(values) for values in samples.values())
        current = standards[sport]
        limit = WEEKLY_LIMIT[sport]
        # Smooth noisy outdoor splits and cap the change in either direction.
        change = max(-limit, min(limit, (typical - current) * 0.35))
        standards[sport] = round(current + change, 1 if sport == "cycling" else 0)
    return {"through": through, "baselines": standards, "configured": configured,
            "samples": {sport: len(days) for sport, days in daily.items()}}
