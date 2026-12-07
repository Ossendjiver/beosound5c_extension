"""Build the device dashboard from scheduled sessions and Garmin summaries."""

from datetime import date, timedelta
import re
from statistics import mean

from destinations import google_time, private
from plan import DAY, SPORTS, workout_title


def _slot(key, day, sport, minutes, distance=0):
    return {"key": key.removesuffix("-reflow"), "day": day.isoformat(),
            "sport": sport, "minutes": minutes, "distance": distance}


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
            matched[key] = min(1, ratio)
    return matched


def training_snapshot(config, now, history, events, sessions, suppressed, previous):
    today = now.date()
    first = today - today.weekday() * DAY
    last = first + 6 * DAY
    ignored = {key.removesuffix("-reflow") for key in suppressed}
    slots, calendar_slots = {}, {}

    for event in events:
        props = private(event)
        key = props.get("slot", "")
        if not key or key.startswith("race-") or "dateTime" not in event["start"]:
            continue
        start = google_time(event["start"], now.tzinfo).astimezone(now.tzinfo)
        day = (start + timedelta(minutes=int(props.get("writtenBefore", 0)))).date()
        length = re.search(r"\((\d+)\s*min\)\s*$", event.get("summary", ""))
        if first <= day <= last and length and int(length[1]) > 0:
            sport = key.removesuffix("-reflow").rsplit("-", 1)[-1]
            distance = re.search(r"(\d+) m total", event.get("description", ""))
            entry = _slot(key, day, sport, int(length[1]), int(distance[1]) if distance else 0)
            calendar_slots[entry["key"]] = entry
            if day <= today:
                slots[entry["key"]] = entry

    for session in sessions:
        if first <= session.day <= last and session.sport in SPORTS:
            distance = sum(amount for _, unit, amount, _ in session.steps if unit == "distance")
            entry = _slot(session.key, session.day, session.sport, session.minutes, distance)
            slots[entry["key"]] = entry

    candidates = {s["key"]: s for s in previous if first <= date.fromisoformat(s["day"]) <= last}
    candidates.update(calendar_slots)
    candidates.update(slots)
    candidates = {key: slot for key, slot in candidates.items() if key not in ignored}
    matched = _matches(candidates, history, first, today)
    active_slots = [slot for key, slot in candidates.items() if key in slots or key in matched]

    week_history = [a for a in history if first <= a.day <= today]
    sports = [{
        "sport": sport,
        "required": sum(s["sport"] == sport for s in active_slots),
        "completed": sum(s["sport"] == sport and s["key"] in matched for s in active_slots),
        "minutes": round(sum(a.minutes for a in week_history if a.sport == sport)),
    } for sport in SPORTS]
    weeks = []
    for offset in range(3, -1, -1):
        start = first - offset * 7 * DAY
        minutes = round(sum(a.minutes for a in history if start <= a.day < start + 7 * DAY))
        weeks.append({"date": start.isoformat(), "minutes": minutes})

    upcoming = min((s for s in sessions if s.start and s.start > now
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
        if start.date() == today and start > now and (not next_workout or start.isoformat() < next_workout["start"]):
            label = event.get("summary", "").split(" · ", 1)[-1]
            sport = private(event)["slot"].removesuffix("-reflow").rsplit("-", 1)[-1]
            next_workout = {"title": label, "sport": sport, "start": start.isoformat()}

    races = sorted((race for race in config["races"].values() if race["date"] >= today.isoformat()),
                   key=lambda race: race["date"])
    race = races[0] if races else None
    week = (first - date.fromisoformat(config["start"])).days // 7 + 1
    return {
        "updated": now.isoformat(), "timezone": config["timezone"],
        "week_start": first.isoformat(), "week_number": week,
        "completed": len(matched), "required": len(active_slots),
        "active_minutes": sum(s["minutes"] for s in sports),
        "planned_minutes": sum(s["minutes"] for s in active_slots),
        "execution": round(mean(matched.values()) * 100) if matched else None,
        "sports": sports, "weeks": weeks, "next_workout": next_workout,
        "next_race": {"title": race["name"], "date": race["date"],
                      "days": (date.fromisoformat(race["date"]) - today).days} if race else None,
    }, active_slots
