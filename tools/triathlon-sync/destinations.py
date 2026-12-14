from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from json import dumps, loads
from itertools import groupby
import re
from urllib.parse import quote

from plan import DAY, booking_window, preference_key, workout_buffers, workout_title
from training_speed import session_target


OWNER = "bs5c-triathlon"
CALENDAR_COLOR = "4"  # Flamingo (Flamant rose)
SCOPE = ["https://www.googleapis.com/auth/calendar.events"]
PREFIX = re.compile(r"^\d{2}\.\d{2}\.(?:Swim|Bike|Run|Gym|Core)\.\d{2}\b")
NOTE_SUFFIX = " · BS5C"


def digest(value):
    return sha256(dumps(value, sort_keys=True).encode()).hexdigest()


def google_time(value, tz):
    if value.get("dateTime"):
        timestamp = datetime.fromisoformat(value["dateTime"])
        return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=tz)
    return datetime.combine(date.fromisoformat(value["date"]), time.min, tz)


def calendar_body(session, tz):
    if session.start:
        begin, finish = booking_window(session)
        before, after = workout_buffers(session)
        start = {"dateTime": begin.isoformat(), "timeZone": tz.key}
        end = {"dateTime": finish.isoformat(), "timeZone": tz.key}
        active_end = session.start + timedelta(minutes=session.minutes)
        purpose = ("travel and changing" if session.sport == "swimming" else
                   "stretching and prep/recovery")
        timing = (f"Active workout {session.start:%H:%M}–{active_end:%H:%M}. "
                  f"Booked {before} min before and {after} min after for {purpose}.")
        description = f"{timing}\n\n{session_description(session)}"
        summary = f"{session.prefix} · {workout_title(session)}"
    else:
        start = {"date": session.day.isoformat()}
        end = {"date": (session.day + DAY).isoformat()}
        description = session.notes
        summary = session.title
    properties = {"managedBy": OWNER, "slot": session.key}
    if session.start:
        properties.update({
            "writtenStart": begin.astimezone(timezone.utc).isoformat(),
            "writtenMinutes": str(session.minutes + before + after),
            "writtenBefore": str(before),
            "writtenAfter": str(after),
            "fixedStart": str(int(session.fixed)),
            "fixedDuration": str(int(session.duration_locked)),
        })
    return {
        "summary": summary, "start": start, "end": end, "description": description,
        "location": session.location,
        "transparency": "transparent" if "-core-" in session.key else "opaque", "colorId": CALENDAR_COLOR,
        "extendedProperties": {"private": properties},
    }


def step_length(unit, amount):
    if unit == "distance":
        return f"{amount} m"
    return f"{amount // 60} min" if amount % 60 == 0 else f"{amount} sec"


def session_description(session):
    guide = session_target(session)
    lines = [session.notes]
    if guide:
        lines.extend(("", f"Steady target: {guide.label}."))
        if session.sport == "cycling":
            lines.append("Use the speed range on comparable terrain; ride by effort in wind or on hills.")
    if session.steps:
        lines.append("")
    for kind, unit, amount, note in session.steps:
        target = session_target(session, kind, note)
        lines.append(f"{step_length(unit, amount)} — {note}" + (f" · {target.label}" if target else ""))
    return "\n".join(lines)


def is_owned(event):
    return private(event).get("managedBy") == OWNER


def private(event):
    return event.get("extendedProperties", {}).get("private", {})


def calendar_brick_body(ride, run, tz):
    bike, jog = calendar_body(ride, tz), calendar_body(run, tz)
    props = private(bike)
    props["brickRun"] = dumps(private(jog))
    props["brickRideTitle"] = bike["summary"]
    return bike | {
        "summary": f"{ride.prefix} · Brick ({ride.minutes + run.minutes}min)",
        "description": (f"Bike → 5 min transition → Run\n\nBike · {ride.minutes} min\n"
                        f"{bike['description']}\n\nRun · {run.minutes} min\n{jog['description']}"),
        "end": jog["end"],
    }


def calendar_legs(events, tz):
    """Expose the two underlying sessions to plan matching and dashboard history."""
    joined = {event["id"]: loads(private(event)["brickRun"]) for event in events
              if private(event).get("brickRun")}
    joined_slots = {props["slot"] for props in joined.values()}
    legs = []
    for event in events:
        props = private(event)
        run = joined.get(event["id"])
        if not run:
            if props["slot"] not in joined_slots:
                legs.append(event)
            continue
        start, end = (google_time(event[field], tz) for field in ("start", "end"))
        run_length = timedelta(minutes=int(run["writtenMinutes"]))
        split = min(max(end - run_length, start + timedelta(minutes=1)), end)
        boundary = {"dateTime": split.isoformat(), "timeZone": tz.key}
        run_minutes = (int(run["writtenMinutes"]) - int(run["writtenBefore"])
                       - int(run["writtenAfter"]))
        legs.append(event | {"summary": props["brickRideTitle"], "end": boundary})
        legs.append(event | {"summary": f"Brick ({run_minutes}min)", "start": boundary,
                             "extendedProperties": {"private": run | {"brickParent": props["slot"]}}})
    return legs


def same_event(old, body, tz):
    fields = ("summary", "description", "location")
    return (all((old.get(field) or "") == body[field] for field in fields)
            and all(private(old).get(key) == value for key, value in private(body).items())
            and bool(private(old).get("brickRun")) == bool(private(body).get("brickRun"))
            and old.get("transparency", "opaque") == body["transparency"]
            and all(("date" in old[field]) == ("date" in body[field])
                    and google_time(old[field], tz) == google_time(body[field], tz)
                    for field in ("start", "end")))


def manual_timing(event, tz):
    props = private(event)
    if "writtenStart" not in props or "dateTime" not in event.get("start", {}):
        return None
    start = google_time(event["start"], tz).astimezone(tz)
    finish = google_time(event["end"], tz).astimezone(tz)
    minutes = max(1, round((finish - start).total_seconds() / 60))
    moved = props.get("fixedStart") == "1" or start.astimezone(timezone.utc).isoformat() != props["writtenStart"]
    resized = props.get("fixedDuration") == "1" or str(minutes) != props.get("writtenMinutes")
    buffers = ((int(props["writtenBefore"]), int(props["writtenAfter"]))
               if "writtenBefore" in props and "writtenAfter" in props else None)
    return (start, minutes, moved, resized, buffers) if moved or resized else None


def calendar_preferences(events, tz, today, previous):
    """Learn recurring day moves from distinct manually edited calendar slots."""
    first = (today - 56 * DAY).isoformat()
    last = (today + 42 * DAY).isoformat()
    observed = {key: values for key, values in previous.items() if first <= key[:10] <= last}
    for event in events:
        props = private(event)
        key = props["slot"].removesuffix("-reflow")
        if not first <= key[:10] <= last or props.get("brickParent"):
            continue
        timing = manual_timing(event, tz)
        if timing is None or not timing[2]:
            continue
        begin, _, _, resized, buffers = timing
        active = begin + timedelta(minutes=buffers[0] if buffers else 0)
        category = preference_key(key)
        if not category:
            continue
        day = active.weekday()
        # A legacy booking with only its length changed does not supply a new time preference.
        if resized and day == category[0] and begin.astimezone(timezone.utc).isoformat() == props["writtenStart"]:
            continue
        observed[key] = [day, active.strftime("%H:%M")]

    groups = defaultdict(list)
    for key, (day, start) in sorted(observed.items()):
        category = preference_key(key)
        if (category == (4, "swimming") and (day != 4 or start >= "12:00")
                or category == (0, "swimming") and day == 4
                or category == (5, "running") and (day != 5 or start >= "12:00")):
            continue
        groups[category].append((day, start))

    preferred = {}
    for category, choices in groups.items():
        ((day, count), *others) = Counter(day for day, _ in choices).most_common()
        if count >= 2 and (not others or count > others[0][1]):
            times = [start for weekday, start in choices if weekday == day]
            latest = datetime.strptime(times[-1], "%H:%M")
            nearby = sum(abs(datetime.strptime(value, "%H:%M") - latest) <= timedelta(minutes=30)
                         for value in times)
            preferred[category] = (day, times[-1] if nearby >= 2 else None)
    return preferred, observed


def fit_duration(session, minutes):
    if session.sport == "swimming" or minutes == session.minutes:
        return session.steps
    total = 0
    written = 0
    steps = []
    for kind, unit, amount, note in session.steps:
        total += amount
        boundary = round(total * minutes / session.minutes)
        if boundary > written:
            steps.append((kind, unit, boundary - written, note))
        written = boundary
    return tuple(steps)


def apply_calendar_timing(planned, events, suppressed, now, restore_slot):
    slots = {s.key: s for s in planned if s.key not in suppressed}
    for key in suppressed:
        slots.pop(f"{key}-reflow", None)
    edited = set(suppressed)
    for event in events:
        key = private(event)["slot"]
        timing = manual_timing(event, now.tzinfo)
        if not timing or key in suppressed:
            continue
        begin, minutes, moved, resized, buffers = timing
        if not moved and begin.date() < now.date():
            continue
        moved = moved or resized
        edited.add(key)
        if not key.endswith("-reflow"):
            slots.pop(f"{key}-reflow", None)
        session = slots.pop(key, None)
        session = session or restore_slot(key)
        if session is None:
            continue
        before, after = buffers if buffers is not None else workout_buffers(session)
        if resized and buffers is not None and minutes <= before + after:
            # Keep a very short resized booking intact, with at least one
            # active minute and as much of its original padding as will fit.
            before = min(before, (minutes - 1) // 2)
            after = min(after, minutes - 1 - before)
        if resized or (session.sport == "swimming" and moved):
            duration = minutes - before - after if buffers is not None else minutes
        else:
            duration = session.minutes
        start = begin + timedelta(minutes=before) if buffers is not None else begin
        if start <= now:
            continue
        slots[key] = replace(session, day=start.date() if moved else session.day,
                             start=start if moved else None, minutes=duration,
                             steps=fit_duration(session, duration), fixed=moved,
                             duration_locked=resized,
                             after=private(event).get("brickParent", "" if moved else session.after),
                             buffers=(before, after))
    return sorted(slots.values(), key=lambda s: s.day), edited


class CalendarWatch:
    """Remember published IDs so an out-of-band deletion is distinguishable."""

    def __init__(self, records, persist):
        self.records = records
        self.persist = persist

    def published(self, key, identifier, day):
        updated = {"id": identifier, "day": day.isoformat()}
        if self.records.get(key) != updated:
            self.records[key] = updated
            self.persist(self.records)

    def forgetting(self, event):
        key = private(event)["slot"]
        if self.records.get(key, {}).get("id") == event["id"]:
            del self.records[key]
            self.persist(self.records)

    def deletions(self, events, today, commit=False):
        present = {e["id"] for e in events}
        suppressed = {key for key, record in self.records.items()
                      if record["id"] not in present and
                      (record.get("cancelled") or date.fromisoformat(record["day"]) >= today)}
        if commit:
            changed = False
            for key in suppressed:
                if not self.records[key].get("cancelled"):
                    self.records[key]["cancelled"] = True
                    changed = True
            if changed:
                self.persist(self.records)
        return suppressed


class GoogleCalendar:
    def __init__(self, client, calendar_id, tz, guest=None):
        self.client = client
        self.url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id, safe='')}/events"
        self.tz = tz
        self.guest = guest

    def list_events(self, **params):
        while True:
            response = self.client.get(self.url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
            yield from data["items"]
            if not data.get("nextPageToken"):
                return
            params["pageToken"] = data["nextPageToken"]

    def availability(self, first, last, config, days_off=None):
        events = [
            event for event in self.list_events(
                timeMin=datetime.combine(first, time.min, self.tz).isoformat(),
                timeMax=datetime.combine(last + DAY, time.min, self.tz).isoformat(),
                singleEvents="true", maxResults=2500,
            ) if not is_owned(event) and event.get("status") != "cancelled"
            and not any(a.get("self") and a.get("responseStatus") == "declined"
                        for a in event.get("attendees", []))
        ]
        exercise = re.compile(config["exercise_title_pattern"])
        reminders = {title.casefold() for title in config.get("non_blocking_all_day_titles", [])}
        busy, existing_races = [], set()
        matches = {
            (key, date.fromisoformat(race["date"])): re.compile(race["calendar_match"], re.I)
            for key, race in config["races"].items()
        }
        for event in events:
            start = google_time(event["start"], self.tz)
            end = google_time(event["end"], self.tz)
            summary = event.get("summary", "")
            for (key, day), pattern in matches.items():
                if start.astimezone(self.tz).date() == day and pattern.search(summary):
                    existing_races.add(f"race-{key}")
            all_day = "date" in event["start"]
            reminder = all_day and summary.casefold() in reminders
            if days_off is not None and all_day and (event.get("eventType") == "outOfOffice"
                    or summary.casefold().strip() in {"day off", "annual leave", "public holiday"}):
                days_off.update(start.date() + offset * DAY for offset in range((end - start).days))
            if event.get("transparency") != "transparent" and not exercise.search(summary) and not reminder:
                busy.append((start, end))
        return busy, existing_races

    def managed(self):
        return [event for event in self.list_events(privateExtendedProperty=f"managedBy={OWNER}",
                                                    maxResults=2500)
                if is_owned(event) and event.get("status") != "cancelled"]

    def reconcile(self, sessions, first, events=None, watch=None, edited=frozenset()):
        owned = {}
        bricks = linked_bricks(sessions)
        brick_runs = {run.key for run in bricks.values()}
        desired = {s.key for s in sessions} - brick_runs
        for event in self.managed() if events is None else events:
            slot = private(event)["slot"]
            day = google_time(event["start"], self.tz).astimezone(self.tz).date()
            if day >= first or (slot in edited and slot in desired):
                owned.setdefault(slot, []).append(event)

        for session in sessions:
            if session.key in brick_runs:
                continue
            run = bricks.get(session.key)
            body = calendar_brick_body(session, run, self.tz) if run else calendar_body(session, self.tz)
            matches = sorted(owned.pop(session.key, []), key=lambda event: event["id"])
            if not matches:
                identifier = self.insert(session.key, body)
            else:
                existing, *duplicates = matches
                identifier = existing["id"]
                self.update(existing, body)
                self.delete(duplicates, watch)
            if watch and session.sport != "race":
                watch.published(session.key, identifier, session.day)
        self.delete((event for items in owned.values() for event in items), watch)

    def patch(self, event, body, notify=False):
        headers = {"If-Match": event["etag"]} if event.get("etag") else {}
        self.client.patch(f"{self.url}/{event['id']}", json=body, headers=headers,
                          params={"sendUpdates": "all" if notify else "none"}, timeout=30).raise_for_status()

    def guest_update(self, event):
        guests = event.get("attendees", [])
        if (self.guest and not any(g.get("email", "").casefold() == self.guest.casefold() for g in guests)):
            return {"attendees": [*guests, {"email": self.guest}]}
        return {}

    def update(self, event, body):
        patch = {}
        if not same_event(event, body, self.tz):
            patch = body.copy()
            if private(event).get("brickRun") and not private(body).get("brickRun"):
                patch["extendedProperties"] = {"private": private(body) | {"brickRun": None,
                                                                          "brickRideTitle": None}}
        elif event.get("colorId") != body["colorId"]:
            patch = {"colorId": body["colorId"]}
        invite = self.guest_update(event)
        moves_booking = bool(event.get("attendees")) and any(
            field in patch and google_time(event[field], self.tz) != google_time(patch[field], self.tz)
            for field in ("start", "end"))
        if patch or invite:
            self.patch(event, patch | invite, notify=bool(invite) or moves_booking)

    def insert(self, key, body):
        # Reuse the ID after a lost response. Advance the suffix for a deleted ID.
        for attempt in range(100):
            identifier = digest([OWNER, key, attempt])
            invite = self.guest_update({})
            response = self.client.post(self.url, json=body | {"id": identifier} | invite,
                                        params={"sendUpdates": "all" if invite else "none"}, timeout=30)
            if response.status_code != 409:
                response.raise_for_status()
                return identifier
            existing = self.client.get(f"{self.url}/{identifier}", timeout=30)
            if existing.status_code in (404, 410):
                continue
            existing.raise_for_status()
            event = existing.json()
            if event.get("status") == "cancelled":
                continue
            if not is_owned(event) or event["extendedProperties"]["private"]["slot"] != key:
                raise ValueError("Calendar event ID belongs to an unrelated event")
            self.update(event | {"id": identifier}, body)
            return identifier
        raise ValueError("Could not allocate a Calendar event ID")

    def delete(self, events, watch=None):
        for event in events:
            if watch:
                watch.forgetting(event)
            response = self.client.delete(f"{self.url}/{event['id']}",
                                          headers={"If-Match": event["etag"]} if event.get("etag") else {},
                                          params={"sendUpdates": "all" if event.get("attendees") else "none"},
                                          timeout=30)
            if response.status_code not in (404, 410):
                response.raise_for_status()


def garmin_step_order(steps, start=1):
    for step in steps:
        step["stepOrder"] = start
        start += 1
        if "workoutSteps" in step:
            start = garmin_step_order(step["workoutSteps"], start)
    return start


def garmin_repeats(specs, steps):
    result = []
    index = 0
    group_id = 0
    while index < len(steps):
        width = 2 if (index + 1 < len(specs) and specs[index][0] == "interval"
                      and specs[index + 1][0] == "recovery") else 1
        pattern = specs[index:index + width]
        end = index + width
        while specs[end:end + width] == pattern:
            end += width
        count = (end - index) // width
        trailing_effort = width == 2 and specs[end:end + 1] == pattern[:1]
        if trailing_effort:
            end += 1
            count += 1
        if count == 1:
            result.append(steps[index])
            index += 1
            continue
        group_id += 1
        children = [step | {"childStepId": group_id} for step in steps[index:index + width]]
        skip_rest = trailing_effort
        result.append({
            "type": "RepeatGroupDTO", "childStepId": group_id, "numberOfIterations": count,
            "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
            "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations",
                             "displayOrder": 7, "displayable": False},
            "endConditionValue": count, "skipLastRestStep": skip_rest if width == 2 else None,
            "smartRepeat": False, "workoutSteps": children,
        })
        index = end
    garmin_step_order(result)
    return result


def garmin_body(session, pool_length):
    from garminconnect import workout
    if session.sport == "strength":
        return garmin_strength_body(session, workout)

    models = {"cycling": workout.CyclingWorkout, "running": workout.RunningWorkout,
              "swimming": workout.SwimmingWorkout}
    builders = {"warmup": workout.create_warmup_step, "interval": workout.create_interval_step,
                "recovery": workout.create_recovery_step, "cooldown": workout.create_cooldown_step}
    # Garmin uses a time rest at the wall between pool intervals.
    steps = []
    for number, (kind, unit, amount, note) in enumerate(session.steps, 1):
        builder = builders[kind]
        step = builder(amount, number)
        if unit == "distance":
            step.endCondition = workout.create_distance_interval_step(amount, number).endCondition
        if session.sport == "swimming":
            if kind == "recovery":
                step.stepType = {"stepTypeId": workout.StepType.REST, "stepTypeKey": "rest",
                                 "displayOrder": 5}
                step.endCondition = {"conditionTypeId": 8, "conditionTypeKey": "fixed.rest",
                                     "displayOrder": 8, "displayable": True}
            else:
                step.strokeType = {"strokeTypeId": 6, "strokeTypeKey": "free", "displayOrder": 6}
                step.preferredEndConditionUnit = {"unitKey": "meter"}
                if kind == "interval":
                    step.stepType = {"stepTypeId": workout.StepType.MAIN, "stepTypeKey": "main",
                                     "displayOrder": 8}
        target = session_target(session, kind, note)
        if target:
            target_class = workout.SpeedTarget if session.sport == "cycling" else workout.PaceTarget
            fields = {"workoutTargetTypeId": target_class.target_type,
                      "workoutTargetTypeKey": target_class.target_type_key,
                      "displayOrder": 2 if session.sport == "swimming" else 1}
            if session.sport == "swimming":
                step.secondaryTargetType = fields
                step.secondaryTargetValueOne = target.low
                step.secondaryTargetValueTwo = target.high
            else:
                step.targetType = fields
                step.targetValueOne = target.low
                step.targetValueTwo = target.high
        step.description = f"{note} · {target.label}" if target else note
        steps.append(step)
    prefix = f"{OWNER}/{session.key}"
    workout_name = f"{session.prefix} {workout_title(session)}"
    description = session.notes + f"\nSteady target: {session_target(session).label}."
    instance = models[session.sport](workoutName=workout_name, description=description,
                                    estimatedDurationInSecs=session.minutes * 60, workoutSegments=[])
    instance.workoutSegments = [
        workout.WorkoutSegment(segmentOrder=1, sportType=instance.sportType, workoutSteps=steps)
    ]
    body = instance.to_dict()
    segment = body["workoutSegments"][0]
    segment["workoutSteps"] = garmin_repeats(session.steps, segment["workoutSteps"])
    if session.sport == "swimming":
        body["poolLength"] = pool_length
        body["poolLengthUnit"] = {"unitKey": "meter"}
        body["estimatedDistanceInMeters"] = sum(amount for _, unit, amount, _ in session.steps
                                                if unit == "distance")
    body["description"] = f"{prefix}/{digest(body)[:16]}\n{description}"
    return body


def garmin_strength_body(session, workout):
    from strength_preview import POUND_KG

    steps = []
    for name, category, exercise, unit, sets, rest in session.strength_sets:
        remaining = len(sets)
        for (weight, size), group in groupby(sets):
            count = len(list(group))
            remaining -= count
            weight_kg = round(weight * POUND_KG if unit == "lb" else weight, 3) if weight else None
            builder = workout.create_strength_timed_step if unit == "sec" else workout.create_strength_exercise_step
            effort = builder(category, 1, size, exercise_name=exercise, weight_kg=weight_kg,
                             description=f"{name} · {weight:g} {unit}" if weight else name)
            group_steps = [effort]
            if rest and (count > 1 or remaining):
                group_steps.append(workout.create_strength_rest_step(rest, 2))
            if count > 1:
                steps.append(workout.create_repeat_group(count, group_steps, 1,
                                                         skip_last_rest_step=bool(rest and not remaining)))
            else:
                steps.extend(group_steps)
    instance = workout.StrengthWorkout(
        workoutName=f"{session.prefix} {workout_title(session)}", description=session.notes,
        estimatedDurationInSecs=session.minutes * 60, workoutSegments=[])
    instance.workoutSegments = [workout.WorkoutSegment(segmentOrder=1, sportType=instance.sportType,
                                                       workoutSteps=steps)]
    body = instance.to_dict()
    garmin_step_order(body["workoutSegments"][0]["workoutSteps"])
    body["description"] = f"{OWNER}/{session.key}/{digest(body)[:16]}\n{session.notes}"
    return body


def garmin_slot(description):
    parts = (description or "").split("\n", 1)[0].split("/")
    return parts[1] if len(parts) == 3 and parts[0] == OWNER else None


def linked_bricks(sessions):
    rides = {session.key: session for session in sessions if session.sport == "cycling"}
    bricks = {}
    for run in sessions:
        ride = rides.get(run.after)
        if (run.sport == "running" and ride and ride.day == run.day and ride.start
                and run.start == ride.start + timedelta(minutes=ride.minutes + 5)):
            bricks[ride.key] = run
    return bricks


def garmin_brick_body(ride, run, pool_length):
    bike = garmin_body(ride, pool_length)
    jog = garmin_body(run, pool_length)
    bike_leg, = bike["workoutSegments"]
    run_leg, = jog["workoutSegments"]
    run_leg["segmentOrder"] = 2
    garmin_step_order(run_leg["workoutSteps"], garmin_step_order(bike_leg["workoutSteps"]))
    minutes = ride.minutes + run.minutes
    notes = (f"Bike {ride.minutes} min · {session_target(ride).label}\n"
             f"Transition 5 min\nRun {run.minutes} min · {session_target(run).label}")
    body = bike | {
        "workoutName": f"{ride.prefix} Brick ({minutes}min)",
        "description": notes,
        "sportType": {"sportTypeId": 10, "sportTypeKey": "multi_sport", "displayOrder": 5},
        "isSessionTransitionEnabled": True,
        "estimatedDurationInSecs": minutes * 60,
        "workoutSegments": [bike_leg, run_leg],
    }
    body["description"] = f"{OWNER}/{ride.key}+{run.key}/{digest(body)[:16]}\n{notes}"
    return body


class GarminWorkouts:
    def __init__(self, client):
        self.client = client

    def library(self):
        owned = {}
        seen = set()
        start = 0
        while True:
            page = self.client.get_workouts(start, 100, my_workouts_only=True)
            if not isinstance(page, list):
                raise ValueError("Unexpected Garmin workout list")
            if not page:
                return owned
            for item in page:
                identifier = str(item["workoutId"])
                if identifier in seen:
                    continue
                seen.add(identifier)
                name = item.get("workoutName") or ""
                if not item.get("description") and (name.startswith("BS5C ") or PREFIX.match(name)):
                    item = self.client.get_workout_by_id(identifier)
                slot = garmin_slot(item.get("description"))
                if slot:
                    owned.setdefault(slot, {})[identifier] = item
            start += len(page)
            if start > 10000:
                raise ValueError("Garmin workout pagination exceeded 10000 records")

    def scheduled(self, first, last, ids, notes=None):
        month = first.replace(day=1)
        items = {}
        seen_schedules = set()
        while month <= last:
            payload = self.client.get_scheduled_workouts(month.year, month.month)
            if not isinstance(payload.get("calendarItems"), list):
                raise ValueError("Unexpected Garmin calendar response")
            for item in payload["calendarItems"]:
                title = item.get("title") or item.get("noteName") or ""
                if (notes is not None and item.get("itemType") == "note" and PREFIX.match(title)
                        and title.endswith(NOTE_SUFFIX) and date.fromisoformat(item["date"]) >= first):
                    notes[item["id"]] = (item["date"], title)
                identifier = str(item.get("workoutId"))
                if item.get("itemType") != "workout" or identifier not in ids:
                    continue
                day = date.fromisoformat(item["date"])
                schedule_id = item["id"]
                if day >= first and str(schedule_id) not in seen_schedules:
                    seen_schedules.add(str(schedule_id))
                    items.setdefault(identifier, []).append((day, schedule_id))
            month = (month + timedelta(days=32)).replace(day=1)
        return items

    def reconcile(self, sessions, first, last, pool_length, edited=frozenset()):
        variants = self.library()
        ids = {identifier for by_id in variants.values() for identifier in by_id}
        edited_ids = {identifier for key, by_id in variants.items()
                      if any(slot in edited for slot in key.split("+")) for identifier in by_id}
        notes = {}
        scheduled = self.scheduled(first - DAY if edited_ids else first, last, ids, notes)
        scheduled = {identifier: [(day, entry) for day, entry in entries
                                  if day >= first or identifier in edited_ids]
                     for identifier, entries in scheduled.items()}
        keep = set()
        bricks = linked_bricks(sessions)
        brick_runs = {run.key for run in bricks.values()}
        for session in sessions:
            if session.sport == "race" or session.key in brick_runs:
                continue
            if session.open_water:
                title = f"{session.prefix} Open water · {session_target(session).label}{NOTE_SUFFIX}"
                day = session.day.isoformat()
                matches = [key for key, entry in notes.items() if entry == (day, title)]
                if matches:
                    notes.pop(matches[0])
                else:
                    self.client.create_calendar_note(day, title, session.notes + "\n" + session_target(session).label)
                continue
            run = bricks.get(session.key)
            body = garmin_brick_body(session, run, pool_length) if run else garmin_body(session, pool_length)
            existing = variants.get(garmin_slot(body["description"]), {})
            identifier = next(iter(existing), None)
            if identifier is None:
                created = self.client.upload_workout(body)
                identifier = str(created["workoutId"])
            elif existing[identifier].get("description") != body["description"]:
                self.client.update_workout(identifier, body)
            same_day = [entry for entry in scheduled.get(identifier, []) if entry[0] == session.day]
            if same_day:
                keep.add(same_day[0][1])
                continue
            # Remove stale occurrences first so a move cannot leave two copies.
            for _, schedule_id in scheduled.pop(identifier, []):
                self.client.unschedule_workout(schedule_id)
            self.client.schedule_workout(identifier, session.day.isoformat())
        for entries in scheduled.values():
            for _, schedule_id in entries:
                if schedule_id not in keep:
                    self.client.unschedule_workout(schedule_id)
        for note_id, (day, _) in notes.items():
            if day >= first.isoformat():
                self.client.delete_calendar_note(note_id)
