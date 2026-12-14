"""Suggest gym booking windows without creating workouts or calendar events."""

from datetime import date, datetime, time, timedelta
from itertools import combinations

from plan import DAY, Session, booking_window, plan_end, workout_prefix


TARGET_VISITS = 3
MINIMUM_VISITS = 1

# Each exercise records its machine units, individual sets and inter-set rest.
ROUTINE = (
    ("Smith machine bench press", "BENCH_PRESS", "SMITH_MACHINE_BENCH_PRESS", "lb", ((100, 12),) * 3, 45),
    ("Seated V-grip cable row", "ROW", "V_GRIP_CABLE_ROW", "lb", ((60, 12), (60, 10), (60, 8)), 45),
    ("Dumbbell shoulder press", "SHOULDER_PRESS", "DUMBBELL_SHOULDER_PRESS", "lb", ((20, 10), (20, 10), (20, 8)), 45),
    ("Cable face pull", "ROW", "FACE_PULL", "lb", ((60, 11), (60, 11), (60, 12)), 45),
    ("Lat pulldown", "PULL_UP", "LAT_PULLDOWN", "lb", ((70, 14), (80, 12), (80, 8)), 30),
    ("Dumbbell biceps curl", "CURL", "DUMBBELL_BICEPS_CURL", "kg", ((10, 10),) * 3, 0),
    ("Rope triceps extension", "TRICEPS_EXTENSION", "ROPE_PRESSDOWN", "lb", ((30, 12),) * 3, 90),
    ("Ab-wheel rollout", "CORE", "BARBELL_ROLLOUT", "", ((0, 10),) * 3, 0),
    ("Side plank", "PLANK", "SIDE_PLANK", "sec", ((0, 30),) * 3, 0),
    ("Crunch", "CRUNCH", "CRUNCH", "", ((0, 10), (0, 3), (0, 2)), 60),
    ("Dumbbell squat", "SQUAT", "DUMBBELL_SQUAT", "kg", ((20, 10),) * 3, 60),
)
GYM_TITLE = "Gym routine"
CORE_TITLE = "Optional beginner core"
CORE_ROUND = (
    ("Abdominal crunch", "CRUNCH", "CRUNCH", ""),
    ("Russian twist", "CORE", "RUSSIAN_TWIST", ""),
    ("Mountain climbers", "PLANK", "MOUNTAIN_CLIMBER", ""),
    ("Heel touches", "CORE", "HEEL_TAPS", ""),
    ("Leg raises", "CORE", "LEG_LIFTS", ""),
    ("Plank", "PLANK", "PLANK", "sec"),
)
CORE_ROUTINE = tuple((*exercise, ((0, amount),), 0)
                     for round_sizes in ((16, 20, 16, 20, 16, 20), (12, 32, 12, 20, 14, 30))
                     for exercise, amount in zip(CORE_ROUND, round_sizes)) + (
    ("Cobra stretch", "WARM_UP", "COBRA", "sec", ((0, 30),), 0),
    ("Lower-back twist, left", "WARM_UP", "SPINAL_TWIST", "sec", ((0, 30),), 0),
    ("Lower-back twist, right", "WARM_UP", "SPINAL_TWIST", "sec", ((0, 30),), 0),
)
POUND_KG = 0.45359237


def strength_progress(client, rows, checkpoint, previous):
    """Advance only when two logged sessions support the next increment."""
    if previous.get("through", "") >= checkpoint:
        return previous
    weights = previous.get("increases", {}).copy()
    completed = sorted((row for row in rows if GYM_TITLE.casefold() in (row.get("activityName") or "").casefold()
                        and "strength" in row["activityType"]["typeKey"]
                        and row["startTimeLocal"][:10] <= checkpoint),
                       key=lambda row: row["startTimeLocal"], reverse=True)
    days = {}
    for row in completed:
        days.setdefault(row["startTimeLocal"][:10], row["activityId"])
    if len(days) >= 2:
        results = [client.get_activity_exercise_sets(identifier).get("exerciseSets", [])
                   for identifier in list(days.values())[:2]]
        for _, category, exercise, unit, sets, _ in ROUTINE:
            if unit not in ("lb", "kg"):
                continue
            increase = weights.get(exercise, 0)
            factor = POUND_KG if unit == "lb" else 1
            increment = 2.5 if unit == "lb" else 1
            if increment > min(weight + increase for weight, _ in sets) * 0.10:
                continue
            for result in results:
                recorded = [step for step in result if step.get("setType") == "ACTIVE"
                            and any(item.get("category") == category and item.get("name") == exercise
                                    for item in step.get("exercises", []))]
                if len(recorded) != len(sets) or not all(
                    (step.get("repetitionCount") or 0) >= reps + (index == len(sets) - 1) * 2
                    and abs((step.get("weight") or 0) / 1000 - (weight + increase) * factor) <= 0.35
                    for index, (step, (weight, reps)) in enumerate(zip(recorded, sets))
                ):
                    break
            else:
                weights[exercise] = increase + increment
    return {"through": checkpoint, "increases": weights}


def strength_sessions(config, now, sessions, busy, existing, suppressed, increases, core_visit=0):
    from destinations import google_time, private

    today = now.date()
    first = today - today.weekday() * DAY
    options = config.get("strength_preview", {})
    minutes = 15 if core_visit else options.get("duration_minutes", 45)
    buffers = (0, 0) if core_visit else (options.get("before_minutes", 0), options.get("after_minutes", 0))
    weekdays = options.get("weekday_times", ["17:30", "18:30"])
    weekends = options.get("weekend_times", ["16:00"])
    race_days = [date.fromisoformat(r["date"]) for r in config["races"].values()]
    reserved = [*busy, *(booking_window(s) for s in sessions if s.start)]
    old = {private(event).get("slot"): event for event in existing}
    routine = CORE_ROUTINE if core_visit else tuple((name, category, exercise, unit,
                     tuple((weight + increases.get(exercise, 0), reps) for weight, reps in sets), rest)
                    for name, category, exercise, unit, sets, rest in ROUTINE)
    notes = "\n".join(f"{name} — " + " / ".join(
        f"{reps} sec" if unit == "sec" else f"{weight:g} {unit} × {reps}" if unit else str(reps)
        for weight, reps in sets) + (f" · {rest} sec rest" if rest else "")
        for name, _, _, unit, sets, rest in routine)
    start = date.fromisoformat(config["start"])
    end = plan_end(config)
    for week in range(0, (end - first).days // 7 + 1):
        monday = first + week * 7 * DAY
        key = f"{monday}-core-{core_visit}-strength" if core_visit else f"{monday}-strength"
        if key in suppressed:
            continue
        if event := old.get(key):
            active = google_time(event["start"], now.tzinfo).astimezone(now.tzinfo)
            active += buffers[0] * timedelta(minutes=1)
            if active.date() <= today:
                continue
            candidates = [(0, 0, active)]
        else:
            candidates = []
            for offset in range(7):
                day = monday + offset * DAY
                if day <= today or day < start or day > end or any(abs((day - race).days) <= 1 for race in race_days):
                    continue
                if core_visit and any(s.sport == "strength" and abs((s.day - day).days) <
                                      (2 if s.title == CORE_TITLE else 1) for s in sessions):
                    continue
                hard = sum(abs((s.day - day).days) <= 1 and (s.minutes >= 75 or "race-effort" in s.title.lower())
                           for s in sessions if s.start)
                for priority, value in enumerate(weekends if offset >= 5 else weekdays):
                    active = datetime.combine(day, time.fromisoformat(value), now.tzinfo)
                    begin = active - timedelta(minutes=buffers[0])
                    stop = active + timedelta(minutes=minutes + buffers[1])
                    if begin > now and all(stop <= left or begin >= right for left, right in reserved):
                        cardio = any(s.start and s.day == day for s in sessions)
                        candidates.append((hard + cardio * 2 + (offset >= 4) * 3, priority, active))
        if candidates:
            _, _, active = min(candidates)
            number = (monday - (start - start.weekday() * DAY)).days // 7 + 1
            title = CORE_TITLE if core_visit else GYM_TITLE
            prefix = workout_prefix(number - 1, "strength", core_visit or 1)
            if core_visit:
                prefix = prefix.replace(".Gym.", ".Core.")
            yield Session(key, active.date(), "strength", title, minutes, notes, start=active,
                          buffers=buffers, prefix=prefix, strength_sets=routine)


def strength_preview(config, now, checkpoint, sessions, busy):
    options = config["strength_preview"]
    first = date.fromisoformat(checkpoint) + DAY
    end = min(first + 6 * DAY, plan_end(config))
    race_days = {date.fromisoformat(race["date"]) for race in config["races"].values()}
    workouts = [(s, booking_window(s)) for s in sessions if s.start]
    reserved = [*busy, *(window for _, window in workouts)]
    before = timedelta(minutes=options.get("before_minutes", 0))
    after = timedelta(minutes=options.get("after_minutes", 0))
    duration = timedelta(minutes=options.get("duration_minutes", 45))
    candidates = []
    for offset in range(max(0, (end - first).days + 1)):
        day = first + offset * DAY
        if day in race_days:
            continue
        times = options.get("weekend_times", ["16:00"]) if day.weekday() >= 5 else options.get("weekday_times", ["17:30", "18:30"])
        for index, start_at in enumerate(times):
            active = datetime.combine(day, time.fromisoformat(start_at), now.tzinfo)
            start, stop = active - before, active + duration + after
            if start <= now or any(start < finish and stop > begin for begin, finish in reserved):
                continue
            # Prefer a day farther from races, long sessions and race-effort workouts.
            near_race = any(abs((day - race_day).days) == 1 for race_day in race_days)
            nearby_hard = sum(abs((s.day - day).days) <= 1 and (s.minutes >= 75 or "race-effort" in s.title.lower())
                              for s, _ in workouts)
            candidates.append((day, start, active, stop, 3 * near_race + nearby_hard, index))

    best = ()
    for count in range(min(TARGET_VISITS, len(candidates)), 0, -1):
        distinct = (group for group in combinations(candidates, count) if len({item[0] for item in group}) == count)
        best = min(distinct, key=lambda group: (
            sum(item[4] for item in group)
            + 2 * sum((right[0] - left[0]).days == 1 for left, right in zip(group, group[1:])),
            sum(item[5] for item in group),
        ), default=())
        if best:
            break
    return {"reviewed_through": checkpoint, "week_start": first.isoformat(),
            "target": TARGET_VISITS, "minimum": MINIMUM_VISITS, "minimum_met": len(best) >= MINIMUM_VISITS,
            "visits": [{"start": start.isoformat(), "gym_start": active.isoformat(), "end": stop.isoformat()}
                       for _, start, active, stop, _, _ in best]}
