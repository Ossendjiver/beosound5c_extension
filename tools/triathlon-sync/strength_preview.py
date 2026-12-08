"""Suggest gym booking windows without creating workouts or calendar events."""

from datetime import date, datetime, time, timedelta
from itertools import combinations

from plan import DAY, booking_window, plan_end


TARGET_VISITS = 3
MINIMUM_VISITS = 1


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
