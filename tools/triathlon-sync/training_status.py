"""Build the device dashboard from scheduled sessions and Garmin summaries."""

from datetime import date, datetime, timedelta
import re
from statistics import mean

from destinations import google_time, private, session_description
from plan import DAY, SPORTS, plan_end, workout_title
from training_speed import BASE, race_goal_summary
from training_weather import workout_weather


def _slot(key, day, sport, minutes, distance=0, **details):
    return {"key": key.removesuffix("-reflow"), "day": day.isoformat(),
            "sport": sport, "minutes": minutes, "distance": distance, **details}


def _planned_active(slot):
    if slot["sport"] != "swimming":
        return slot["minutes"]
    # Distance steps describe time spent swimming. Timed wall rests and
    # the booking allowance do not contribute to the active-time target.
    seconds = 0
    for line in (slot.get("details") or "").splitlines():
        distance = re.match(r"^(\d+) m — ", line)
        if not distance:
            continue
        pace = re.search(r"(\d+):(\d{2})–(\d+):(\d{2}) /100 m", line)
        per_100 = BASE["swimming"]
        if pace:
            fast_min, fast_sec, slow_min, slow_sec = map(int, pace.groups())
            per_100 = (60 * (fast_min + slow_min) + fast_sec + slow_sec) / 2
        seconds += int(distance[1]) * per_100 / 100
    return seconds / 60 if seconds else (slot["distance"] * BASE["swimming"] / 6000
                                         if slot["distance"] else slot["minutes"])


def _matches(slots, history, first, today):
    activities = [a for a in history if first <= a.day <= today]
    candidates = []
    for index, activity in enumerate(activities):
        for key, slot in slots.items():
            days = abs((activity.day - date.fromisoformat(slot["day"])).days)
            if days > 2 or activity.sport != slot["sport"]:
                continue
            use_distance = activity.sport == "swimming" and activity.distance and slot["distance"]
            ratio = (activity.distance / slot["distance"] if use_distance else
                     activity.minutes / slot["minutes"])
            if ratio >= 0.5:
                candidates.append((days * 0.3 + abs(1 - min(ratio, 2)), index, key, ratio))
    used, matched = set(), {}
    for _, index, key, ratio in sorted(candidates):
        if index not in used and key not in matched:
            used.add(index)
            matched[key] = (min(1, ratio), activities[index])
    return matched, [a for index, a in enumerate(activities) if index not in used]


def planned_overload(client, now, history, previous, settings):
    """Gate short-term reductions on a matched overrun and post-session recovery."""
    today = now.date()
    first = today - DAY
    slots = {slot["key"]: slot for slot in previous
             if first <= date.fromisoformat(slot["day"]) <= today}
    matched, _ = _matches(slots, history, first, today)
    multiple = 1 + settings.get("over_plan_percent", 20) / 100
    overruns = []
    for key, (_, activity) in matched.items():
        slot = slots[key]
        actual, planned = activity.active_minutes, _planned_active(slot)
        if activity.sport == "swimming" and slot["distance"] and activity.distance:
            actual, planned = activity.distance, slot["distance"]
        if planned > 0 and actual >= planned * multiple and activity.start:
            overruns.append(datetime.fromisoformat(activity.start).replace(tzinfo=now.tzinfo)
                            + timedelta(minutes=activity.minutes))
    if not overruns:
        return False
    samples = []
    try:
        for day in (first, today):
            for row in client.get_training_readiness(day.isoformat()) or []:
                if isinstance(row.get("recoveryTime"), (int, float)) and row.get("timestampLocal"):
                    measured = datetime.fromisoformat(row["timestampLocal"]).replace(tzinfo=now.tzinfo)
                    if max(overruns) <= measured <= now:
                        samples.append((measured, row["recoveryTime"]))
    except Exception as error:
        print(f"Garmin recovery time unavailable ({type(error).__name__}).")
    if not samples:
        return False
    measured, minutes = max(samples)
    remaining = minutes - (now - measured).total_seconds() / 60
    return remaining >= settings.get("high_recovery_hours", 24) * 60


def training_snapshot(config, now, history, events, sessions, suppressed, previous,
                      week_start=None, forecast=None):
    today = now.date()
    first = week_start or today - today.weekday() * DAY
    last = first + 6 * DAY
    ignored = {key.removesuffix("-reflow") for key in suppressed}
    slots, calendar_slots = {}, {}

    for event in events:
        props = private(event)
        key = props.get("slot", "")
        if not key or key.startswith("race-") or "dateTime" not in event["start"]:
            continue
        start = google_time(event["start"], now.tzinfo).astimezone(now.tzinfo)
        start += timedelta(minutes=int(props.get("writtenBefore", 0)))
        day = start.date()
        title = event.get("summary", "").split(" · ", 1)[-1]
        length = re.search(r"\((\d+)\s*min\)\s*$", title)
        if first <= day <= last and length and int(length[1]) > 0:
            sport = key.removesuffix("-reflow").rsplit("-", 1)[-1]
            description = event.get("description") or ""
            distance = re.search(r"(\d+) m total", description)
            entry = _slot(key, day, sport, int(length[1]), int(distance[1]) if distance else 0,
                          start=start.isoformat(), title=title, details=description,
                          open_water=title.startswith("Open water"))
            calendar_slots[entry["key"]] = entry
            if day <= today:
                slots[entry["key"]] = entry

    for session in sessions:
        if first <= session.day <= last and session.sport in SPORTS:
            distance = sum(amount for _, unit, amount, _ in session.steps if unit == "distance")
            entry = _slot(session.key, session.day, session.sport, session.minutes, distance,
                          start=session.start.isoformat() if session.start else None,
                          title=workout_title(session), details=session_description(session),
                          open_water=session.open_water)
            slots[entry["key"]] = entry

    candidates = {s["key"]: s for s in previous if first <= date.fromisoformat(s["day"]) <= last}
    candidates.update(calendar_slots)
    candidates.update(slots)
    candidates = {key: slot for key, slot in candidates.items() if key not in ignored}
    matched, extra = _matches(candidates, history, first, min(today, last))
    active_slots = [slot for key, slot in candidates.items() if key in slots or key in matched
                    or date.fromisoformat(slot["day"]) < today]

    week_history = [a for a in history if first <= a.day <= min(today, last)]
    sports = [{
        "sport": sport,
        "required": sum(s["sport"] == sport for s in active_slots),
        "completed": sum(s["sport"] == sport and s["key"] in matched for s in active_slots),
        "minutes": round(sum(a.active_minutes for a in week_history if a.sport == sport)),
    } for sport in SPORTS]
    weeks = []
    for offset in range(3, -1, -1):
        start = first - offset * 7 * DAY
        minutes = round(sum(a.active_minutes for a in history if start <= a.day < start + 7 * DAY))
        weeks.append({"date": start.isoformat(), "minutes": minutes})

    upcoming = min((s for s in sessions if s.start and s.start > now and first <= s.day <= last
                    and s.key.removesuffix("-reflow") not in matched),
                   key=lambda s: s.start, default=None)
    # Ordinary same-day workouts are frozen by sync.py and therefore come
    # from Calendar rather than the list of future writes.
    next_workout = ({"title": workout_title(upcoming), "sport": upcoming.sport,
                     "start": upcoming.start.isoformat()} if upcoming else None)
    for event in events:
        timing = event.get("start", {})
        if "dateTime" not in timing or private(event).get("slot", "").startswith("race-"):
            continue
        if private(event)["slot"].removesuffix("-reflow") in matched:
            continue
        start = google_time(timing, now.tzinfo).astimezone(now.tzinfo)
        start += timedelta(minutes=int(private(event).get("writtenBefore", 0)))
        if first <= start.date() <= last and start.date() == today and start > now and (
                not next_workout or start.isoformat() < next_workout["start"]):
            label = event.get("summary", "").split(" · ", 1)[-1]
            sport = private(event)["slot"].removesuffix("-reflow").rsplit("-", 1)[-1]
            next_workout = {"title": label, "sport": sport, "start": start.isoformat()}

    races = sorted((race for race in config["races"].values() if race["date"] >= today.isoformat()),
                   key=lambda race: race["date"])
    race = races[0] if races else None
    plan_start = date.fromisoformat(config["start"])
    week = (first - (plan_start - plan_start.weekday() * DAY)).days // 7 + 1
    activities = []
    for slot in active_slots:
        match = matched.get(slot["key"])
        item = slot | {"title": slot.get("title") or slot["sport"].capitalize(),
                       "state": "Completed" if match else "Missed" if slot["day"] < today.isoformat() else "Planned",
                       "weather": workout_weather(slot, forecast or {}, now)}
        if match:
            score, a = match
            item["actual"] = _actual(a)
            item["execution"] = round(score * 100)
        activities.append(item)
    for a in extra:
        activities.append({"day": a.day.isoformat(), "sport": a.sport,
                           "title": a.name or a.sport.capitalize(), "state": "Recorded",
                           "start": None, "minutes": round(a.minutes), "actual": _actual(a)})
    for race in config["races"].values():
        if first.isoformat() <= race["date"] <= last.isoformat():
            activities.append({"day": race["date"], "title": race["name"], "sport": "race",
                               "state": "Race",
                               "details": "\n".join(filter(None, (race["location"], race_goal_summary(config, race)))),
                               "start": None})
    activities.sort(key=lambda item: (item["day"], item.get("start") or item.get("actual", {}).get("start") or ""))
    return {
        "updated": now.isoformat(), "timezone": config["timezone"],
        "week_start": first.isoformat(), "week_number": week,
        "completed": len(matched), "required": len(active_slots),
        "active_minutes": round(sum(a.active_minutes for a in week_history)),
        "planned_minutes": round(sum(_planned_active(s) for s in active_slots)),
        "completed_active_minutes": round(sum(a.active_minutes for _, a in matched.values())),
        "completed_planned_minutes": round(sum(_planned_active(s) for s in active_slots
                                               if s["key"] in matched)),
        "execution": round(mean(score for score, _ in matched.values()) * 100) if matched else None,
        "sports": sports, "weeks": weeks, "next_workout": next_workout,
        "activities": activities,
        "next_race": {"title": race["name"], "date": race["date"],
                      "days": (date.fromisoformat(race["date"]) - today).days} if race else None,
    }, active_slots


def _actual(activity):
    return {"day": activity.day.isoformat(), "minutes": round(activity.minutes),
            "distance": round(activity.distance), "start": activity.start, "title": activity.name}


def training_history(config, now, history, events, sessions, suppressed, previous, forecast):
    today = now.date()
    current = today - today.weekday() * DAY
    start = min(date.fromisoformat(config["start"]), min((a.day for a in history), default=today), today)
    first = start - start.weekday() * DAY
    last = max(current, plan_end(config), max((s.day for s in sessions), default=today))
    pages, slots = [], []
    while first <= last:
        page, week_slots = training_snapshot(config, now, history, events, sessions,
                                             suppressed, previous, first, forecast)
        pages.append(page)
        slots.extend(week_slots)
        first += 7 * DAY
    status = next(page for page in pages if page["week_start"] == current.isoformat())
    return status | {"schedule_weeks": pages, "forecast_checked": forecast.get("checked")}, slots
