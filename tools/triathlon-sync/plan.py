from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from training_speed import race_goal_summary


DAY = timedelta(days=1)
SPORTS = ("swimming", "cycling", "running")


@dataclass(frozen=True)
class Activity:
    day: date
    sport: str
    minutes: float
    distance: float = 0
    name: str = ""
    start: str = ""
    moving_minutes: float | None = None

    @property
    def active_minutes(self):
        return self.minutes if self.moving_minutes is None else self.moving_minutes


@dataclass(frozen=True)
class Session:
    key: str
    day: date
    sport: str
    title: str
    minutes: int
    notes: str
    steps: tuple[tuple[str, str, int, str], ...] = ()
    location: str = ""
    start: datetime | None = None
    after: str = ""
    prefix: str = ""
    fixed: bool = False
    duration_locked: bool = False
    buffers: tuple[int, int] | None = None
    open_water: bool = False
    speed_baseline: float | None = None
    goal_speed: float | None = None
    race_goal_speed: float | None = None
    strength_sets: tuple = ()
    pace_adjustment: int = 0


def workout_title(session):
    title = {
        "Aerobic run": "Aerobic",
        "Bike endurance": "Endurance",
        "Bike race-effort intervals": "Race-effort intervals",
        "Run race-effort intervals": "Race-effort intervals",
        "Friday pool swim": "Pool endurance",
        "Run club": "Club",
        "Long ride": "Long endurance",
        "Brick run": "Brick",
    }.get(session.title, session.title)
    return f"{title} ({session.minutes}min)"


def workout_buffers(session):
    if session.buffers is not None:
        return session.buffers
    minutes = session.minutes
    padding = 25 if session.sport == "swimming" else (10 if minutes <= 45 else 15 if minutes <= 75 else 20)
    return padding, padding


def booking_window(session):
    before, after = workout_buffers(session)
    return (session.start - timedelta(minutes=before),
            session.start + timedelta(minutes=session.minutes + after))


def workout_prefix(week, sport, sequence):
    total, number = (12, week + 1) if week < 12 else (3, week - 11)
    label = {"swimming": "Swim", "cycling": "Bike", "running": "Run", "strength": "Gym"}[sport]
    return f"{total:02d}.{number:02d}.{label}.{sequence:02d}"


def from_garmin(rows, first, today):
    seen = set()
    activities = []
    for row in rows:
        identifier = row["activityId"]
        if identifier in seen or row.get("parent"):
            continue
        seen.add(identifier)
        kind = row["activityType"]["typeKey"].lower()
        sport = next((s for s in SPORTS if s in kind), None)
        if not sport:
            continue
        day = date.fromisoformat(row["startTimeLocal"][:10])
        minutes = float(row.get("duration") or 0) / 60
        if first <= day <= today and minutes > 0:
            local_start = datetime.fromisoformat(row["startTimeLocal"]).isoformat()
            moving = float(row.get("movingDuration") or 0) / 60
            activities.append(Activity(day, sport, minutes, float(row.get("distance") or 0),
                                       row.get("activityName") or "", local_start,
                                       moving if 0 < moving <= minutes else None))
    return activities


# Monday swim (m), Tuesday run (min), Wednesday bike (min), Friday swim (m),
# Saturday run (min), Sunday ride (min), and optional transition run (min).
WEEK_TARGETS = (
    (750, 32, 45, 950, 45, 65, 0),
    (850, 38, 55, 1100, 52, 80, 0),
    (1000, 45, 65, 1250, 60, 95, 12),
    (1050, 45, 70, 1350, 65, 110, 15),
    (950, 40, 58, 1250, 48, 85, 0),
    (850, 32, 50, 1100, 50, 100, 0),
    (1200, 48, 70, 1500, 73, 120, 20),
    (1400, 53, 75, 1700, 85, 125, 25),
    (1050, 38, 55, 1400, 46, 85, 0),
    (650, 20, 35, 850, 30, 55, 0),
    (1300, 42, 65, 1600, 76, 125, 20),
    (1500, 50, 75, 1850, 85, 150, 25),
)

HALF_TARGETS = (
    (1400, 55, 80, 1900, 90, 185, 35),
    (1300, 42, 58, 2000, 64, 110, 15),
    (1100, 35, 45, 1350, 32, 70, 0),
)

SLOTS = {
    0: ("swimming", "Pool technique"),
    1: ("running", "Aerobic run"),
    2: ("cycling", "Bike endurance"),
    4: ("swimming", "Friday pool swim"),
    5: ("running", "Run club"),
    6: ("cycling", "Long ride"),
}

# One controlled quality session in selected build weeks. Friday swim uses
# longer aerobic repeats and Saturday club keeps the easy effort target.
QUALITY_WEEKS = {1, 2, 3, 6, 7, 10, 11, 12, 13}
OPEN_WATER_WEEKS = {10, 12, 13}


def plan_end(config):
    start = date.fromisoformat(config["start"])
    ends = [start + (len(WEEK_TARGETS) * 7 - 1) * DAY]
    for key, race in config["races"].items():
        ends.append(date.fromisoformat(race["date"]) + (config["recovery_days"] if key == "A" else 0) * DAY)
    return max(ends)


def phase(day, race_a, race_b, half):
    if race_a and 0 < (day - race_a).days <= 7:
        return "recovery", 1.0
    if half and 0 < (half - day).days <= 13:
        return "70.3 taper", 0.55 if (half - day).days <= 3 else 0.80
    if race_a and day > race_a:
        if day <= race_a + 14 * DAY:
            return "return to training", 1.0
        return "build", 1.0
    if race_b and 0 < (day - race_b).days <= 5:
        return "recovery", 0.75
    if race_a and 0 < (race_a - day).days <= 8:
        return "A-race taper", 0.60 if (race_a - day).days <= 3 else 0.70
    if race_b and 0 < (race_b - day).days <= 5:
        return "B-race taper", 0.60 if (race_b - day).days <= 2 else 0.75
    return "build", 1.0


def reference_load(activity):
    return activity.distance if activity.sport == "swimming" else activity.minutes


@dataclass(frozen=True)
class LoadTrend:
    factor: float
    long_session: float
    recent_count: int
    setback: bool


def training_trend(history, sport, today, races):
    recent = [a for a in history if a.sport == sport and a.day not in races
              and today - 42 * DAY <= a.day <= today]
    latest = [a for a in recent if today - 14 * DAY <= a.day <= today]
    earlier = [a for a in recent if today - 42 * DAY <= a.day < today - 14 * DAY]
    active_days = {a.day for a in latest}
    elapsed = sum(a.minutes for a in latest)
    comparison = sum(a.minutes for a in earlier) / 2
    recent_day = any(a.day >= today - 7 * DAY for a in latest)
    setback = len({a.day for a in earlier}) >= 4 and comparison >= 50 and (
        elapsed < comparison * 0.60 or not recent_day)
    improving = len(active_days) >= 3 and len({a.day for a in earlier}) >= 3 and (
        elapsed >= comparison * 1.20 and recent_day)
    benchmarks = sorted((reference_load(a) for a in latest if reference_load(a) > 0), reverse=True)
    long_session = max(benchmarks, default=0)
    return LoadTrend(1.10 if improving else 1.0, long_session, len(active_days), setback)


def swim_steps(metres, technique, easy):
    repeats = max(3, int((metres + 50) // 100))
    warm = max(1, repeats // 5)
    cool = max(1, repeats // 6)
    sets = [("warmup", "distance", 100, "Easy freestyle")] * warm
    note = ("Relaxed strokes and sighting practice" if technique else
            "Easy, even form" if easy else "Steady aerobic freestyle")
    for _ in range(repeats - warm - cool):
        sets.extend((("interval", "distance", 100, note),
                     ("recovery", "time", 20, "Rest at the wall")))
    sets.extend([("cooldown", "distance", 100, "Easy freestyle")] * cool)
    return tuple(sets)


def time_steps(minutes, title, quality, week):
    if minutes < 16:
        return (("interval", "time", minutes * 60, "Easy, conversational effort"),)
    warm, cool = (10, 5) if minutes >= 27 else (5, 3)
    main = minutes - warm - cool
    steps = [("warmup", "time", warm * 60, "Build gradually from easy")]
    if quality:
        repeat_length, recovery, effort_note = quality
        repeats = 2
        effort = min(repeat_length, (main - recovery) // repeats)
        for index in range(repeats):
            if index:
                steps.append(("recovery", "time", recovery * 60, "Easy recovery"))
            steps.append(("interval", "time", effort * 60, effort_note))
        main -= repeats * effort + (repeats - 1) * recovery
    if main:
        effort = "Conversational endurance. Practise race fuelling." if title == "Long ride" else "Easy aerobic effort"
        steps.append(("interval", "time", main * 60, effort))
    steps.append(("cooldown", "time", cool * 60, "Ease off"))
    return tuple(steps)


def race_effort(week, sport, label):
    if label == "70.3 taper":
        return (5 if sport == "cycling" else 3, 2, "Controlled 70.3 race effort")
    if sport == "cycling":
        return (12 if week < 6 else 18, 4, "Steady 70.3 race effort")
    note = "Controlled 70.3 race effort" if week >= 10 else "Controlled Olympic race effort"
    return (8 if week < 6 else 12, 3, note)


def adjusted_target(target, sport, trend, day, today, phase_label, phase_factor, heavy):
    ahead = (day - today).days
    # Near-term evidence can hold back an individual discipline. Projected
    # targets further out still progress and get reconsidered as activities arrive.
    factor = min(1.0, trend.factor) if phase_label != "build" else trend.factor
    reduced = heavy and 0 <= ahead <= 2
    if reduced:
        factor *= 0.75
    value = target * phase_factor * factor
    if trend.long_session and phase_label == "build" and ahead <= 10:
        growth = 1.15 + max(0, ahead) * 0.02
        # Relative caps must still allow the conservative starting targets on
        # a discipline with a few unusually short logs.
        floor = {"swimming": 900, "cycling": 65, "running": 45}[sport]
        cap = max(floor, trend.long_session * growth)
        value = min(value, cap)
    return value, reduced


def build_plan(config, today, history, moves=None, *, overload=False):
    start = date.fromisoformat(config["start"])
    races = {date.fromisoformat(race["date"]): key for key, race in config["races"].items()}
    race_dates = sorted(races)
    race_a = next((day for day, key in races.items() if key == "A"), None)
    race_b = next((day for day, key in races.items() if key == "B"), None)
    half = next((day for day, key in races.items() if key == "H"), None)
    all_targets = WEEK_TARGETS + HALF_TARGETS if half else WEEK_TARGETS
    trends = {sport: training_trend(history, sport, today, races) for sport in SPORTS}
    setbacks = {sport: date.fromisoformat(day) for sport, day in config.get("setback_until", {}).items()}
    sessions = []
    end = plan_end(config)
    first = max(0, ((today - start).days // 7) * 7)
    for offset in range(first, (end - start).days + 1):
        day = start + offset * DAY
        if day in races:
            key = races[day]
            race = config["races"][key]
            race_notes = ("70.3 target: 1.9 km swim, 90 km bike, 21.1 km run." if key == "H" else
                          "Olympic distance: 1.5 km swim, 40 km bike, 10 km run." if key in ("A", "B")
                          else "Scheduled race.")
            sessions.append(Session(f"race-{key}", day, "race", race["name"], 0,
                                    f"{race_notes}\n\n{race_goal_summary(config, race)}",
                                    location=race["location"]))
            continue
        weekday = day.weekday()
        if weekday not in SLOTS or any(0 < (day - race).days <= 2 for race in races):
            continue
        sport, title = SLOTS[weekday]
        if day <= setbacks.get(sport, date.min):
            continue
        week = offset // 7
        targets = all_targets[min(week, len(all_targets) - 1)]
        target = targets[tuple(SLOTS).index(weekday)]
        label, taper = phase(day, race_a, race_b, half)
        trend = trends[sport]
        value, reduced = adjusted_target(target, sport, trend, day, today, label, taper, overload)
        if weekday in (5, 6) and 0 <= (day - today).days <= 10 and label == "build":
            # A distant session is a target. A near-term long session earns its
            # duration from recent completed work, including an easy restart.
            entry = 65 if sport == "cycling" else 50
            step = 25 if sport == "cycling" else 15
            value = min(value, max(entry, trend.long_session + step if trend.recent_count >= 2 else entry))
        return_days = (day - setbacks.get(sport, date.min)).days
        if return_days <= 7:
            value *= 0.65
            reduced = True
        quality = (weekday in (1, 2) and not reduced and value >= 28
                   and ((week in QUALITY_WEEKS and label == "build" and
                         (trend.recent_count >= 2 or day > today + 10 * DAY))
                        or label == "70.3 taper"))
        training = config.get("training_mode", "training") == "training"
        structured = quality and training
        if structured:
            title = "Bike race-effort intervals" if sport == "cycling" else "Run race-effort intervals"
        block = f"Week {week + 1} of 12" if week < 12 else f"70.3 lead-in · Week {week - 11}"
        notes = f"{block} · {label.capitalize()}."
        if overload and 0 <= (day - today).days <= 2:
            notes += " Reduced load after exceeding a planned workout with high Garmin recovery time."
        if return_days <= 7:
            notes += " Easy return after a manually scheduled setback."
        open_water = weekday == 0 and week in OPEN_WATER_WEEKS and not reduced and label != "recovery"
        effort = race_effort(week, sport, label) if structured else None
        next_key = next((races[when] for when in race_dates if when > day), None)
        effort_key = "H" if open_water and half and day < half else next_key
        if effort and next_key:
            distance = "70.3" if next_key == "H" else "Olympic"
            effort = (*effort[:2], f"Controlled {distance} race effort")
        race_goal = config["races"].get(effort_key, {}).get("goals", {}).get(sport)
        if effort or (open_water and training):
            race_goal = race_goal or config.get("training_goals", {}).get(sport)
        if not training:
            race_goal = None
            notes += " Maintenance · conversational effort."
        if sport == "swimming":
            easy = label != "build" or reduced
            steps = swim_steps(value, weekday == 0 and not open_water, easy)
            distance = sum(amount for _, unit, amount, _ in steps if unit == "distance")
            rest = sum(amount for _, unit, amount, _ in steps if unit == "time")
            minutes = max(12, round(distance * 0.032 + rest / 60 + 5))
            notes += f" {distance} m total. "
            notes += ("Practise sighting and relaxed form." if weekday == 0 else
                      "Build relaxed endurance with more 100 m repeats.")
            if open_water:
                title = "Open water"
                if race_goal is not None:
                    steps = tuple((kind, unit, amount, "Controlled swim race effort" if kind == "interval" else note)
                                  for kind, unit, amount, note in steps)
                notes += (" Join a supervised session or an organised group. Practise sighting,"
                          " buoy turns and sustained swimming. Use the pool"
                          " sets below when a group or suitable conditions are unavailable.")
        else:
            minutes = max(10, round(value))
            steps = time_steps(minutes, title, effort, week)
            if label != "build" or reduced:
                notes += " Keep the effort easy."
            elif title == "Long ride":
                notes += " Practise race fuelling and kit."
        sequence = 1 if weekday in (0, 1, 2) else 2
        # Keep a day between Tuesday's and the bike's structured efforts. The
        # original Wednesday slot key keeps existing calendar events stable.
        actual_day = day + DAY if quality and weekday == 2 else day
        sessions.append(Session(f"{day.isoformat()}-{sport}", actual_day, sport, title, minutes, notes, steps,
                                prefix=workout_prefix(week, sport, sequence), open_water=open_water,
                                race_goal_speed=race_goal))

        brick = targets[-1]
        run_trend = trends["running"]
        if weekday == 6 and 0 <= (day - today).days <= 10:
            if minutes < 100 or run_trend.long_session < 50:
                brick = min(brick, 12)
            elif minutes < 150 or run_trend.long_session < 65:
                brick = min(brick, 25)
        if (weekday == 6 and brick and label == "build" and not reduced and not run_trend.setback
                and (day - setbacks.get("running", date.min)).days > 7):
            notes = f"{block} · Bike-to-run transition. Easy effort on tired legs."
            steps = (("interval", "time", brick * 60, "Easy transition jog"),)
            sessions.append(Session(f"{day.isoformat()}-running", day, "running",
                                    "Brick run", brick, notes, steps, after=sessions[-1].key,
                                    prefix=workout_prefix(week, "running", 3)))
    return reflow_week(sessions, history, start + first * DAY, today, races, (race_a, race_b, half),
                       moves or {})


def comparable_amount(session, activity):
    if session.sport == "swimming" and activity.distance > 0:
        prescribed = sum(amount for _, unit, amount, _ in session.steps if unit == "distance")
        return activity.distance / prescribed
    return activity.minutes / session.minutes


def reflow_week(sessions, history, week_start, today, races, phase_args, moves):
    week_end = week_start + 6 * DAY
    week = [s for s in sessions if s.day <= week_end and s.sport != "race"]
    remaining = {s.key: s for s in week}
    logged = sorted((a for a in history if week_start <= a.day <= today and a.day not in races),
                    key=lambda a: a.day)
    for activity in logged:
        matches = []
        for session in remaining.values():
            moved = moves.get(session.key)
            planned_day = moved or session.day
            distance = abs((planned_day - activity.day).days)
            if session.sport != activity.sport or distance > 4:
                continue
            ratio = comparable_amount(session, activity)
            # A short jog should not stand in for a club run just because it
            # shares a day. Prefer same-day matches of comparable duration.
            if ratio >= (0.5 if distance == 0 else 0.65):
                score = abs(1 - min(ratio, 3)) + 0.24 * distance
                matches.append((score - (2 if moved == activity.day else 0), session.key))
        if matches:
            del remaining[min(matches)[1]]

    pending = []
    for session in remaining.values():
        moved = moves.get(session.key, session.day)
        day = moved if session.day < today <= moved <= week_end else session.day
        if day >= today and (not session.after or session.after in remaining):
            pending.append(replace(session, day=day))
    future = [s for s in sessions if s.day > week_end or (s.sport == "race" and s.day >= today)]
    protected = {s.day for s in pending}
    missed = [s for s in remaining.values() if today - 4 * DAY <= s.day < today
              and not s.after and "Reduced load" not in s.notes and s.key not in moves]
    priority = {"Long ride": 0, "Friday pool swim": 1, "Bike race-effort intervals": 2,
                "Run race-effort intervals": 2, "Run club": 3}
    for source in sorted(missed, key=lambda s: (priority.get(s.title, 4), -s.day.toordinal())):
        # Move at most one missed session, using an open day in the same
        # training phase. Keep the Friday swim and Saturday club slots intact.
        candidates = [today + offset * DAY for offset in range(1, (week_end - today).days + 1)]
        moved = moves.get(source.key)
        if moved is not None and today <= moved <= week_end:
            candidates = [moved] + [d for d in candidates if d != moved]
        for day in candidates:
            near_race = any(-2 <= (day - race).days <= 2 for race in races)
            if (day in protected or near_race or
                    phase(day, *phase_args)[0] != phase(source.day, *phase_args)[0]):
                continue
            notes = f"{source.notes} Moved from {source.day:%a %d %b} after a missed session."
            pending.append(replace(source, key=f"{source.key}-reflow", day=day, notes=notes))
            return sorted(pending + future, key=lambda s: s.day)

    return sorted(pending + future, key=lambda s: s.day)


def place_sessions(sessions, config, now, busy, preferences=None, days_off=()):
    scheduled = [s for s in sessions if s.fixed]
    race_days = {date.fromisoformat(race["date"]) for race in config["races"].values()}
    first_fixed_booking = len(busy)
    busy.extend(booking_window(s) for s in scheduled)
    bricks = {s.after: s for s in sessions if s.after and not s.fixed}
    displaced = []

    for index, ride in enumerate(tuple(scheduled)):
        brick = bricks.get(ride.key)
        if brick and not ride.duration_locked:
            start = ride.start + timedelta(minutes=ride.minutes + 5)
            before, after = workout_buffers(ride)
            ride_only = replace(ride, buffers=(before, 0))
            child = replace(brick, day=ride.day, start=start,
                            buffers=(5, max(after, workout_buffers(brick)[1])))
            begin, end = booking_window(child)
            booking_index = first_fixed_booking + index
            if not any(begin < finish and end > active
                       for k, (active, finish) in enumerate(busy) if k != booking_index):
                scheduled[index] = ride_only
                scheduled.append(child)
                busy[booking_index] = booking_window(ride_only)
                busy.append((begin, end))

    def place(session, day, brick, preferred_time=None, learned=False):
        weekday = day.weekday()
        if session.title == "Long ride" and weekday < 5 and day not in days_off:
            return False
        default_times = config["weekend_times"] if weekday >= 5 else config["weekday_times"]
        times = (default_times if session.title == "Long ride"
                 else config["morning_sessions"].get(str(weekday), default_times))
        if preferred_time is not None:
            times = [preferred_time, *(t for t in times if t != preferred_time)]
        options = [datetime.combine(day, time.fromisoformat(t), now.tzinfo) for t in times]
        options = [t for t in options if t > now]
        # Prefer a contiguous booking for the ride and transition run. If the
        # whole block cannot fit, keep the ride and drop the transition run.
        for companion in ((brick, None) if brick else (None,)):
            before, after = workout_buffers(session)
            for available in options:
                block = replace(session, day=day, start=available,
                                buffers=(before, 0) if companion else session.buffers)
                begin, end = booking_window(block)
                if companion:
                    active = available + timedelta(minutes=session.minutes + 5)
                    transition = replace(companion, day=day, start=active,
                                         buffers=(5, max(after, workout_buffers(companion)[1])))
                    _, end = booking_window(transition)
                if begin < now or any(begin < finish and end > start for start, finish in busy):
                    continue
                notes = session.notes
                if day != session.day:
                    reason = "based on your calendar edits" if learned else "for a calendar conflict"
                    notes += f" Moved from {session.day:%a %d %b} {reason}."
                scheduled.append(replace(block, notes=notes))
                busy.append((begin, end))
                if companion:
                    scheduled.append(transition)
                return True
        return False

    for session in sessions:
        if session.after or session.fixed:
            continue
        if session.sport == "race":
            scheduled.append(session)
            continue
        brick = bricks.get(session.key)
        start_day = session.day - session.day.weekday() * DAY
        preference = preferences and preferences.get(preference_key(session.key))
        if preference:
            weekday, time_hint = preference
            preferred_day = start_day + weekday * DAY
            if (preferred_day >= now.date() and preferred_day not in race_days
                    and place(session, preferred_day, brick, time_hint, learned=True)):
                continue
        if not place(session, session.day, brick) and session.title == "Long ride":
            displaced.append(session)

    occupied_days = {s.day for s in scheduled}
    for session in displaced:
        start_day = session.day - session.day.weekday() * DAY
        # Try the other weekend day first. An explicitly free weekday is a fallback.
        for weekday in (6, 5, 3, 2, 4, 1, 0):
            alternative = start_day + weekday * DAY
            if (alternative > now.date() and alternative != session.day
                    and (weekday >= 5 or alternative in days_off and alternative not in occupied_days)
                    and all(abs((alternative - race).days) > 2 for race in race_days)
                    and place(session, alternative, bricks.get(session.key))):
                occupied_days.add(alternative)
                break
    return sorted(scheduled, key=lambda s: (s.day, s.start or now))


def preference_key(slot):
    try:
        day = date.fromisoformat(slot[:10])
    except ValueError:
        return None
    return (day.weekday(), slot.removesuffix("-reflow")[11:])
