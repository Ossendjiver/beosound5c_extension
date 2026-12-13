from datetime import date, datetime, timedelta
import unittest
from unittest.mock import Mock, call
from zoneinfo import ZoneInfo

from destinations import (CalendarWatch, GarminWorkouts, GoogleCalendar, apply_calendar_timing,
                          calendar_body, calendar_legs, calendar_preferences, garmin_body, private)
from plan import Activity, booking_window, build_plan, place_sessions, workout_buffers
from sync import HERE, load_config
from training_status import training_history, training_snapshot
from training_speed import BASE, review_baselines, session_target
from training_weather import workout_weather


class TriathlonSyncTest(unittest.TestCase):
    def setUp(self):
        self.config = load_config(HERE / "config.example.json")
        self.tz = ZoneInfo(self.config["timezone"])
        self.now = datetime(2026, 12, 7, tzinfo=self.tz)
        self.first = self.now.date()
        self.last = date(2027, 3, 21)
        self.plan = build_plan(self.config, self.first, [])
        self.sessions = place_sessions(self.plan, self.config, self.now, [])
        self.swim = next(session for session in self.sessions if session.title == "Friday pool swim")
        self.club = next(session for session in self.sessions if session.title == "Run club")

    def test_races_and_morning_preferences(self):
        races = [s.day for s in self.sessions if s.sport == "race"]
        self.assertEqual(races, [date(2027, 1, 10), date(2027, 2, 7), date(2027, 3, 21)])
        self.assertEqual(self.sessions[-1].day, self.last)
        self.assertEqual((self.swim.start.weekday(), self.swim.start.strftime("%H:%M")), (4, "06:30"))
        self.assertEqual((self.club.start.weekday(), self.club.start.strftime("%H:%M")), (5, "08:30"))

        busy = [(s.start, s.start + timedelta(hours=1)) for s in (self.swim, self.club)]
        adjusted = {s.key: s for s in place_sessions(self.plan, self.config, self.now, busy)}
        self.assertEqual(adjusted[self.swim.key].start.strftime("%H:%M"), "08:30")
        self.assertNotIn(self.club.key, adjusted)

    def test_individual_race_paces_use_overrides_and_defaults(self):
        from training_speed import race_goal_summary, session_target
        from dataclasses import replace
        race = self.config["races"]["H"] | {"goals": {"cycling": 34, "running": 255}}
        config = self.config | {"races": self.config["races"] | {"H": race}}
        plan = build_plan(config, self.first, [])
        event = next(session for session in plan if session.key == "race-H")
        self.assertIn("Swim 1:40/100 m · Bike 34 km/h · Run 4:15/km", event.notes)
        bike = next(session for session in plan if session.sport == "cycling"
                    and any("70.3 race effort" in step[3] for step in session.steps))
        self.assertEqual(bike.race_goal_speed, 34)
        self.assertEqual(session_target(bike, "interval", "70.3 race effort").label, "34–36 km/h")
        self.assertEqual(session_target(bike).label, session_target(replace(bike, race_goal_speed=None)).label)

    def test_history_changes_volume(self):
        earlier = [Activity(self.first - timedelta(days=days), "cycling", 45)
                   for days in (16, 20, 24, 28)]
        improving = earlier + [Activity(self.first - timedelta(days=days), "cycling", 80)
                               for days in (2, 5, 9)]
        initial = next(s for s in self.plan if s.sport == "cycling")
        after_gain = next(s for s in build_plan(self.config, self.first, improving) if s.sport == "cycling")
        after_gap = next(s for s in build_plan(self.config, self.first, earlier) if s.sport == "cycling")
        self.assertGreater(after_gain.minutes, initial.minutes)
        self.assertEqual(after_gap.minutes, initial.minutes)
        long_rides = [s.minutes for s in self.plan if s.title == "Long ride"]
        self.assertGreaterEqual(len(set(long_rides)), 5)
        self.assertIn(185, long_rides)

    def test_early_ride_replaces_its_planned_slot(self):
        saturday = date(2026, 12, 12)
        sunday = date(2026, 12, 13)
        history = [Activity(saturday, "cycling", 65)]
        revised = build_plan(self.config, saturday, history)
        self.assertFalse(any(s.day == sunday and s.sport == "cycling" for s in revised))
        self.assertTrue(any(s.day == saturday and s.title == "Run club" for s in revised))

    def test_missed_swim_uses_free_day_and_is_credited_when_completed(self):
        monday = date(2026, 12, 7)
        tuesday = date(2026, 12, 8)
        thursday = date(2026, 12, 10)
        expected = f"{monday.isoformat()}-swimming-reflow"
        revised = build_plan(self.config, tuesday, [])
        self.assertEqual(next(s.day for s in revised if s.key == expected), thursday)
        history = [Activity(thursday, "swimming", 25, 750)]
        completed = build_plan(self.config, thursday, history, {expected.removesuffix("-reflow"): thursday})
        self.assertFalse(any(s.key == expected for s in completed))
        self.assertTrue(any(s.title == "Friday pool swim" for s in completed))

    def test_brick_starts_five_minutes_after_ride(self):
        brick = next(s for s in self.sessions if s.title == "Brick run")
        ride = next(s for s in self.sessions if s.key == brick.after)
        self.assertEqual(brick.start, ride.start + timedelta(minutes=ride.minutes + 5))

    def test_long_ride_and_brick_try_other_weekend_day_then_explicit_day_off(self):
        brick = next(s for s in self.sessions if s.title == "Brick run")
        ride = next(s for s in self.sessions if s.key == brick.after)
        begin = ride.start.replace(hour=0, minute=0)
        revised = place_sessions(self.plan, self.config, self.now, [(begin, begin + timedelta(days=1))])
        matched = {s.key: s for s in revised}
        self.assertEqual(matched[ride.key].day, ride.day - timedelta(days=1))
        self.assertEqual(matched[brick.key].start,
                         matched[ride.key].start + timedelta(minutes=ride.minutes + 5))
        weekend = (begin - timedelta(days=1), begin + timedelta(days=1))
        weekday_off = ride.day - timedelta(days=4)
        skipped = place_sessions(self.plan, self.config, self.now, [weekend])
        self.assertNotIn(ride.key, {s.key for s in skipped})
        revised = place_sessions(self.plan, self.config, self.now, [weekend], days_off={weekday_off})
        self.assertEqual(next(s.day for s in revised if s.key == ride.key), weekday_off)

    def test_swims_and_open_water_fallbacks_use_100_m_steps(self):
        swims = [session for session in self.plan if session.sport == "swimming"]
        self.assertTrue(any(session.open_water for session in swims))
        for session in swims:
            distances = [amount for _, unit, amount, _ in session.steps if unit == "distance"]
            self.assertEqual(set(distances), {100})
            self.assertIn(f"{sum(distances)} m total", session.notes)
        garmin = garmin_body(self.swim, self.config["pool_length_m"])
        self.assertEqual(garmin["poolLength"], 50)
        steps = garmin["workoutSegments"][0]["workoutSteps"]
        repeats = next(step for step in steps if len(step.get("workoutSteps", [])) == 2)
        self.assertFalse(repeats["skipLastRestStep"])
        swim, rest = repeats["workoutSteps"]
        self.assertEqual(swim["endConditionValue"], 100)
        self.assertEqual((rest["endCondition"]["conditionTypeKey"], rest["endConditionValue"]), ("fixed.rest", 20))
        cooldown = steps[steps.index(repeats) + 1]
        self.assertEqual(cooldown.get("workoutSteps", [cooldown])[0]["stepType"]["stepTypeKey"], "cooldown")
        self.assertEqual(repeats["numberOfIterations"],
                         sum(kind == "interval" for kind, *_ in self.swim.steps))
        steps = [child for step in steps for child in step.get("workoutSteps", [step])]
        self.assertEqual({step["endConditionValue"] for step in steps
                          if step["endCondition"]["conditionTypeKey"] == "distance"}, {100})

    def test_learns_repeated_manual_day_and_keeps_friday_anchor(self):
        shorter = [s for s in self.sessions if s.title == "Pool technique"][:3]

        def moved(session, days):
            event = calendar_body(session, self.tz)
            for field in ("start", "end"):
                value = datetime.fromisoformat(event[field]["dateTime"])
                event[field]["dateTime"] = (value + timedelta(days=days, hours=1)).isoformat()
            return event

        edits = [moved(shorter[0], 2), moved(self.swim, -2)]
        hints, observed = calendar_preferences(edits, self.tz, self.first, {})
        self.assertEqual(hints, {})
        hints, _ = calendar_preferences([moved(shorter[1], 2)], self.tz, self.first, observed)
        self.assertEqual(hints, {(0, "swimming"): (2, "07:30")})
        out = place_sessions(self.plan, self.config, self.now, [], hints)
        learned = next(s for s in out if s.key == shorter[2].key)
        self.assertEqual((learned.day.weekday(), learned.start.strftime("%H:%M")), (2, "07:30"))
        self.assertEqual(next(s for s in out if s.key == self.swim.key).day.weekday(), 4)
        primary_day = date.fromisoformat(shorter[2].key[:10])
        revised = build_plan(self.config, primary_day + timedelta(days=1), [], {learned.key: learned.day})
        self.assertEqual(next(s.day for s in revised if s.key == learned.key), learned.day)

    def test_prefix_counts_each_discipline_and_lead_in_separately(self):
        prefixes = {s.prefix for s in self.sessions if s.sport != "race"}
        self.assertEqual(len(prefixes), sum(s.sport != "race" for s in self.sessions))
        bike = next(s for s in self.sessions if s.sport == "cycling")
        self.assertEqual(bike.prefix, "12.01.Bike.01")
        self.assertEqual(calendar_body(bike, self.tz)["summary"], "12.01.Bike.01 · Endurance (45min)")
        self.assertTrue(any(prefix.startswith("03.01.") for prefix in prefixes))

    def test_calendar_move_preserves_time_and_prefix(self):
        bike = next(s for s in self.sessions if s.sport == "cycling")
        event = calendar_body(bike, self.tz)
        shift = timedelta(days=1, hours=3)
        begin, end = booking_window(bike)
        moved_to = bike.start + shift
        event["start"]["dateTime"] = (begin + shift).isoformat()
        event["end"]["dateTime"] = (end + shift).isoformat()
        planned, edited = apply_calendar_timing([bike], [event], set(), self.now, lambda key: None)
        revised = place_sessions(planned, self.config, self.now, [])
        self.assertEqual(edited, {bike.key})
        self.assertEqual(revised[0].start, moved_to)
        self.assertEqual(revised[0].day, moved_to.date())
        self.assertEqual(revised[0].prefix, bike.prefix)
        next_plan, _ = apply_calendar_timing([bike], [calendar_body(revised[0], self.tz)], set(),
                                              self.now, lambda key: None)
        self.assertEqual(next_plan[0].start, moved_to)

    def test_calendar_resize_changes_timed_workout(self):
        bike = next(s for s in self.sessions if s.sport == "cycling")
        event = calendar_body(bike, self.tz)
        begin, _ = booking_window(bike)
        event["end"]["dateTime"] = (begin + timedelta(minutes=27 + sum(workout_buffers(bike)))).isoformat()
        revised, _ = apply_calendar_timing([bike], [event], set(), self.now, lambda key: None)
        self.assertEqual(revised[0].minutes, 27)
        self.assertTrue(revised[0].duration_locked)
        self.assertEqual(sum(amount for _, _, amount, _ in revised[0].steps), 27 * 60)

    def test_calendar_books_swim_padding_and_avoids_buffer_conflicts(self):
        start, finish = booking_window(self.swim)
        body = calendar_body(self.swim, self.tz)
        self.assertEqual(start, self.swim.start - timedelta(minutes=25))
        self.assertEqual(finish - start, timedelta(minutes=self.swim.minutes + 50))
        self.assertEqual(body["start"]["dateTime"], start.isoformat())
        self.assertIn("Active workout 06:30", body["description"])
        busy = [(start, start + timedelta(minutes=5))]
        shifted = place_sessions(self.plan, self.config, self.now, busy)
        swim = next(s for s in shifted if s.key == self.swim.key)
        self.assertEqual(swim.start.strftime("%H:%M"), "07:30")

    def test_brick_books_transition_once_and_long_padding_at_end(self):
        brick = next(s for s in self.sessions if s.after and s.minutes == 35)
        ride = next(s for s in self.sessions if s.key == brick.after)
        ride_start, ride_end = booking_window(ride)
        brick_start, brick_end = booking_window(brick)
        self.assertEqual(ride_start, ride.start - timedelta(minutes=20))
        self.assertEqual(ride_end, brick_start)
        self.assertEqual(brick_end, brick.start + timedelta(minutes=brick.minutes + 20))

    def test_peak_week_and_early_long_ride_gate(self):
        peak = [s for s in self.plan if date(2027, 3, 1) <= s.day <= date(2027, 3, 7)]
        self.assertTrue(540 <= sum(s.minutes for s in peak) <= 575)
        self.assertTrue(any(s.open_water for s in peak))
        bike = next(s for s in peak if s.title == "Bike race-effort intervals")
        run = next(s for s in peak if s.title == "Run race-effort intervals")
        self.assertGreaterEqual((bike.day - run.day).days, 2)
        near = build_plan(self.config, date(2027, 3, 2), [])
        long = next(s for s in near if s.day == date(2027, 3, 7) and s.sport == "cycling")
        self.assertEqual(long.minutes, 65)

    def test_pinned_ride_keeps_start_and_makes_room_for_brick(self):
        from dataclasses import replace
        run = next(s for s in self.sessions if s.after and s.minutes == 35)
        ride = next(s for s in self.sessions if s.key == run.after)
        fixed_ride = replace(ride, fixed=True, buffers=(20, 20))
        revised = place_sessions([fixed_ride, run], self.config, self.now, [])
        self.assertEqual(revised[0].start, ride.start)
        self.assertEqual(booking_window(revised[0])[1], booking_window(revised[1])[0])

    def test_dashboard_keeps_completed_rescheduled_slot(self):
        bike = next(s for s in self.sessions if s.sport == "cycling")
        now = bike.start + timedelta(days=1)
        history = [Activity(bike.day - timedelta(days=1), "cycling", 36)]
        previous = [{"key": bike.key, "day": bike.day.isoformat(), "sport": "cycling",
                     "minutes": 45, "distance": 0}]
        stats, _ = training_snapshot(self.config, now, history, [], [self.swim], set(), previous)
        self.assertEqual((stats["completed"], stats["required"], stats["execution"]), (1, 2, 80))
        self.assertEqual(stats["active_minutes"], 36)
        self.assertEqual(stats["completed_active_minutes"], 36)
        self.assertEqual(stats["completed_planned_minutes"], 45)

    def test_dashboard_compares_moving_swim_time_to_distance_steps(self):
        now = self.swim.start + timedelta(hours=1)
        history = [Activity(self.swim.day, "swimming", 32, 1000, moving_minutes=20)]
        previous = [{"key": self.swim.key, "day": self.swim.day.isoformat(), "sport": "swimming",
                     "minutes": 35, "distance": 1000,
                     "details": "1000 m — Steady · 1:55–2:05 /100 m\n5 min — Rest at the wall"}]
        stats, _ = training_snapshot(self.config, now, history, [], [], set(), previous)
        self.assertEqual(stats["active_minutes"], 20)
        self.assertEqual(stats["completed_active_minutes"], 20)
        self.assertEqual(stats["completed_planned_minutes"], 20)

    def test_overload_requires_both_planned_overrun_and_recovery(self):
        from unittest.mock import Mock
        from training_status import planned_overload
        now = self.now.replace(hour=16)
        day = now.date().isoformat()
        slots = [{"key": f"{day}-cycling", "day": day, "sport": "cycling", "minutes": 65, "distance": 0}]
        client = Mock()
        client.get_training_readiness.return_value = [
            {"timestampLocal": f"{day}T15:30:00", "recoveryTime": 1800}]
        def overrun(minutes):
            ride = Activity(now.date(), "cycling", minutes, start=f"{day}T08:00:00")
            return planned_overload(client, now, [ride], slots, {})
        self.assertFalse(overrun(67))
        self.assertTrue(overrun(78))
        client.get_training_readiness.return_value[0]["recoveryTime"] = 900
        self.assertFalse(overrun(78))
        client.get_training_readiness.return_value = []
        self.assertFalse(overrun(78))

    def test_dashboard_includes_past_actuals_and_all_campaign_weeks(self):
        history = [Activity(date(2026, 11, 30), "cycling", 65, 23000, "Morning ride")]
        data, _ = training_history(self.config, self.now, history, [], self.sessions, set(), [], {})
        weeks = data["schedule_weeks"]
        self.assertEqual(weeks[0]["week_start"], "2026-11-30")
        entry = weeks[0]["activities"][0]
        self.assertEqual((entry["state"], entry["title"], entry["actual"]["distance"]),
                         ("Recorded", "Morning ride", 23000))
        self.assertEqual(weeks[-1]["week_number"], 15)
        self.assertEqual(data["week_start"], "2026-12-07")

    def test_weather_flags_rain_seven_days_out_and_ignores_pool(self):
        target = self.now + timedelta(days=7, hours=8, minutes=30)
        forecast = {"hourly": {"time": ["2026-12-14T08:00", "2026-12-14T09:00"],
                               "precipitation_probability": [65, 80], "precipitation": [2, 3],
                               "wind_gusts_10m": [10, 12], "temperature_2m": [17, 18],
                               "weather_code": [63, 63]}}
        entry = {"sport": "cycling", "start": target.isoformat(), "minutes": 65}
        self.assertEqual(workout_weather(entry, forecast, self.now)["reasons"], ["Rain risk 80%"])
        self.assertIsNone(workout_weather(entry | {"sport": "swimming"}, forecast, self.now))
        self.assertIsNone(workout_weather(entry | {"start": (target + timedelta(days=1)).isoformat()},
                                         forecast, self.now))

    def test_targets_reach_calendar_and_garmin_in_correct_units(self):
        bike = next(s for s in self.sessions if s.sport == "cycling")
        target = session_target(bike)
        self.assertEqual(target.label, "25–29 km/h")
        self.assertIn("Steady target: 25–29 km/h", calendar_body(bike, self.tz)["description"])
        swim = garmin_body(self.swim, 25)["workoutSegments"][0]["workoutSteps"]
        swim = [child for step in swim for child in step.get("workoutSteps", [step])]
        swim_set = next(step for step in swim if step["stepType"]["stepTypeKey"] == "main")
        self.assertEqual(swim_set["secondaryTargetType"]["workoutTargetTypeKey"], "pace.zone")
        self.assertAlmostEqual(swim_set["secondaryTargetValueOne"], 100 / 120)
        self.assertAlmostEqual(swim_set["secondaryTargetValueTwo"], 100 / 110)
        self.assertNotIn("secondaryTargetType", next(
            step for step in swim if step["stepType"]["stepTypeKey"] == "rest"))
        ride_set = next(step for step in garmin_body(bike, 25)["workoutSegments"][0]["workoutSteps"]
                        if step["stepType"]["stepTypeKey"] == "interval")
        self.assertAlmostEqual(ride_set["targetValueOne"], 25 / 3.6)
        self.assertAlmostEqual(ride_set["targetValueTwo"], 29 / 3.6)

    def test_weekly_review_waits_for_sunday_and_caps_change(self):
        previous = {"through": "2026-12-06", "baselines": BASE, "samples": {}}
        sunday = datetime(2026, 12, 13, 16, tzinfo=self.tz)
        rows = [{"activityId": i, "startTimeLocal": f"2026-12-{day:02d}T09:00:00",
                 "activityType": {"typeKey": kind}, "distance": 10000, "duration": 2400}
                for i, day, kind in ((1, 8, "running"), (2, 10, "running"), (3, 12, "trail_running"))]
        end = sunday + timedelta(hours=1)
        self.assertEqual(review_baselines(self.config, sunday, rows, previous, end), previous)
        reviewed = review_baselines(self.config, end, rows, previous, end)
        self.assertEqual(reviewed["through"], "2026-12-13")
        self.assertEqual(reviewed["baselines"], BASE | {"running": 285})
        self.assertEqual(reviewed["samples"]["running"], 2)
        self.assertEqual(review_baselines(self.config, end + timedelta(hours=3), [], reviewed), reviewed)

    def test_manual_deletion_is_sticky_and_automatic_delete_is_not(self):
        watch = CalendarWatch({}, Mock())
        event = calendar_body(self.club, self.tz) | {"id": "club"}
        watch.published(self.club.key, "club", self.club.day)
        self.assertEqual(watch.deletions([], self.first, commit=True), {self.club.key})
        self.assertEqual(watch.deletions([], self.club.day + timedelta(days=1)), {self.club.key})
        watch.forgetting(event)
        self.assertEqual(watch.deletions([], self.first), set())

    def test_calendar_ignores_existing_exercise_and_matches_race(self):
        calendar = GoogleCalendar(Mock(), "primary", self.tz)
        events = [
            calendar_body(self.swim, self.tz) | {"extendedProperties": {}, "summary": "Swim"},
            calendar_body(self.club, self.tz) | {"extendedProperties": {}, "summary": "Dentist"},
            {"summary": "2XU Triathlon Series 2027 - Race 2 St Kilda",
             "start": {"date": "2027-01-10"}, "end": {"date": "2027-01-11"}},
        ]
        calendar.client.get.return_value.json.return_value = {"items": events}
        busy, existing_races = calendar.availability(self.first, self.last, self.config)
        self.assertEqual(busy, [booking_window(self.club)])
        self.assertEqual(existing_races, {"race-B"})

    def test_calendar_recovers_after_insert_conflict(self):
        calendar = GoogleCalendar(Mock(), "primary", self.tz)
        body = calendar_body(self.club, self.tz)
        calendar.client.post.return_value.status_code = 409
        calendar.client.get.return_value.status_code = 200
        calendar.client.get.return_value.json.return_value = body
        calendar.insert(self.club.key, body)
        calendar.client.post.assert_called_once()
        calendar.client.patch.assert_not_called()

    def test_calendar_combines_brick_keeps_other_guests_and_invitations_are_idempotent(self):
        run = next(s for s in self.sessions if s.after)
        ride = next(s for s in self.sessions if s.key == run.after)
        guest = "work-guest@example.invalid"
        original_guest = {"email": "existing-guest@example.invalid", "responseStatus": "accepted"}
        bike_event = calendar_body(ride, self.tz) | {"id": "bike", "attendees": [original_guest]}
        run_event = calendar_body(run, self.tz) | {"id": "run"}
        client = Mock()
        client.delete.return_value.status_code = 204
        calendar = GoogleCalendar(client, "primary", self.tz, guest)
        calendar.reconcile([ride, run], self.first, [bike_event, run_event])

        command = client.patch.call_args
        body = command.kwargs["json"]
        self.assertTrue(command.args[0].endswith("/bike"))
        self.assertEqual(command.kwargs["params"], {"sendUpdates": "all"})
        self.assertEqual(body["attendees"], [original_guest, {"email": guest}])
        self.assertEqual(body["start"], bike_event["start"])
        self.assertEqual(body["end"], run_event["end"])
        self.assertIn("5 min transition", body["description"])
        self.assertEqual(body["colorId"], "4")
        client.post.assert_not_called()
        self.assertTrue(client.delete.call_args.args[0].endswith("/run"))

        merged = bike_event | body
        self.assertEqual([private(e)["slot"] for e in calendar_legs([merged, run_event], self.tz)],
                         [ride.key, run.key])
        client.reset_mock()
        calendar.reconcile([ride, run], self.first, [merged])
        client.patch.assert_not_called()
        client.delete.assert_not_called()

        moved = merged | {
            field: {"dateTime": (datetime.fromisoformat(merged[field]["dateTime"]) + timedelta(days=1)).isoformat()}
            for field in ("start", "end")
        }
        planned, edited = apply_calendar_timing([ride, run], calendar_legs([moved], self.tz), set(),
                                                self.now, lambda key: None)
        placed = {s.key: s for s in place_sessions(planned, self.config, self.now, [])}
        self.assertEqual(edited, {ride.key, run.key})
        self.assertEqual(placed[ride.key].start, ride.start + timedelta(days=1))
        self.assertEqual(placed[run.key].start, run.start + timedelta(days=1))
        self.assertEqual(placed[run.key].after, ride.key)

    def test_garmin_retry_uses_workout_and_schedule_committed_before_timeout(self):
        client = Mock()
        connector = GarminWorkouts(client)
        pool_length = self.config["pool_length_m"]
        body = garmin_body(self.swim, pool_length)
        steps = body["workoutSegments"][0]["workoutSteps"]
        self.assertEqual(body["poolLengthUnit"], {"unitKey": "meter"})
        first = steps[0].get("workoutSteps", steps)[0]
        self.assertEqual(first["preferredEndConditionUnit"], {"unitKey": "meter"})

        item = {"workoutId": 1, "id": 123, "date": self.swim.day.isoformat(), "itemType": "workout"}
        client.get_workouts.side_effect = [[], [body | {"workoutId": 1}], []]
        client.get_scheduled_workouts.side_effect = [
            {"calendarItems": []}, {"calendarItems": [item]},
        ]
        client.upload_workout.return_value = {"workoutId": 1}
        client.schedule_workout.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            connector.reconcile([self.swim], self.first, self.swim.day, pool_length)
        connector.reconcile([self.swim], self.first, self.swim.day, pool_length)
        client.upload_workout.assert_called_once()
        client.schedule_workout.assert_called_once()
        client.update_workout.assert_not_called()
        client.unschedule_workout.assert_not_called()

    def test_garmin_months_can_overlap(self):
        client = Mock()
        connector = GarminWorkouts(client)
        item = {"workoutId": 1, "id": 123, "date": "2027-01-02", "itemType": "workout"}
        client.get_scheduled_workouts.return_value = {"calendarItems": [item]}
        scheduled = connector.scheduled(date(2026, 12, 30), date(2027, 1, 4), {"1"})
        self.assertEqual(scheduled, {"1": [(date(2027, 1, 2), 123)]})
        self.assertEqual(client.get_scheduled_workouts.call_count, 2)

    def test_garmin_replaces_scheduled_brick_legs_with_one_multisport_workout(self):
        run = next(s for s in self.sessions if s.after)
        ride = next(s for s in self.sessions if s.key == run.after)
        pool = self.config["pool_length_m"]
        bike_body, run_body = [garmin_body(leg, pool) for leg in (ride, run)]
        client = Mock()
        client.get_workouts.side_effect = [[bike_body | {"workoutId": 1},
                                            run_body | {"workoutId": 2}], []]
        client.get_scheduled_workouts.return_value = {"calendarItems": [
            {"workoutId": index, "id": index + 10, "date": ride.day.isoformat(), "itemType": "workout"}
            for index in (1, 2)
        ]}
        client.upload_workout.return_value = {"workoutId": 3}

        GarminWorkouts(client).reconcile([run, ride], ride.day, ride.day, pool)

        client.upload_workout.assert_called_once()
        body = client.upload_workout.call_args.args[0]
        self.assertEqual(body["sportType"]["sportTypeKey"], "multi_sport")
        self.assertTrue(body["isSessionTransitionEnabled"])
        self.assertEqual(body["estimatedDurationInSecs"], (ride.minutes + run.minutes) * 60)
        bike, jog = body["workoutSegments"]
        self.assertEqual([leg["segmentOrder"] for leg in (bike, jog)], [1, 2])
        self.assertEqual([leg["sportType"]["sportTypeKey"] for leg in (bike, jog)], ["cycling", "running"])
        steps = [*bike["workoutSteps"], *jog["workoutSteps"]]
        self.assertEqual([step["stepOrder"] for step in steps], list(range(1, len(steps) + 1)))
        for segment, before in ((bike, bike_body), (jog, run_body)):
            self.assertEqual(segment["workoutSteps"][0]["targetValueOne"],
                             before["workoutSegments"][0]["workoutSteps"][0]["targetValueOne"])
        client.assert_has_calls([call.schedule_workout("3", ride.day.isoformat()),
                                 call.unschedule_workout(11), call.unschedule_workout(12)])

    def test_garmin_schedules_a_detached_brick_run_by_itself(self):
        run = next(s for s in self.sessions if s.after)
        client = Mock()
        client.get_workouts.return_value = []
        client.get_scheduled_workouts.return_value = {"calendarItems": []}
        client.upload_workout.return_value = {"workoutId": 1}
        GarminWorkouts(client).reconcile([run], run.day, run.day, self.config["pool_length_m"])
        client.upload_workout.assert_called_once()
        self.assertEqual(client.upload_workout.call_args.args[0]["sportType"]["sportTypeKey"], "running")
