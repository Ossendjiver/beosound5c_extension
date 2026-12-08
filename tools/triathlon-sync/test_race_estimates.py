from datetime import date, timedelta
import unittest
from unittest.mock import Mock

from race_estimates import HISTORY_DAYS, refresh_estimates


class RaceEstimateTest(unittest.TestCase):
    day = date(2026, 12, 8)

    def activity(self, kind, metres, seconds, days_ago=0, hour=8):
        stamp = self.day - timedelta(days=days_ago)
        return {"activityType": {"typeKey": kind}, "distance": metres,
                "movingDuration": seconds, "startTimeLocal": f"{stamp} {hour:02}:00:00"}

    def predictor(self, day):
        return {"calendarDate": day.isoformat(), "time5K": 1200, "time10K": 2500, "timeHalfMarathon": 5800}

    def test_bootstrap_uses_dated_garmin_predictions_and_no_future_activities(self):
        garmin = Mock()
        yesterday = self.day - timedelta(days=1)
        garmin.get_race_predictions.side_effect = [[self.predictor(yesterday)], self.predictor(self.day)]
        events = [self.activity("lap_swimming", 1500, 1800), self.activity("cycling", 40_000, 5400),
                  self.activity("virtual_cycling", 90_000, 8700)]
        cache = refresh_estimates(garmin, self.day, events, {})
        self.assertEqual(len(cache["points"]), HISTORY_DAYS)
        past, current = cache["points"][-2:]
        self.assertIsNone(past["formats"]["olympic"]["total"])
        olympic = current["formats"]["olympic"]
        half = current["formats"]["half"]
        self.assertEqual(olympic["legs"]["run"], 2700)
        self.assertEqual(olympic["total"], sum(olympic["legs"].values()))
        self.assertLess(olympic["low"], olympic["total"])
        self.assertLess(olympic["total"], olympic["high"])
        self.assertTrue(half["bike_input"]["short"])
        self.assertEqual(half["bike_input"]["longest"], 40_000)
        self.assertGreater(half["high"] / half["low"], olympic["high"] / olympic["low"])
        self.assertIs(refresh_estimates(garmin, self.day, events, cache), cache)
        self.assertEqual(garmin.get_race_predictions.call_count, 2)

    def test_a_later_swim_replaces_the_current_day_and_keeps_history(self):
        garmin = Mock()
        garmin.get_race_predictions.side_effect = [[], self.predictor(self.day),
                                                    [self.predictor(self.day)], self.predictor(self.day)]
        activities = [self.activity("cycling", 20_000, 2600)]
        cache = refresh_estimates(garmin, self.day, activities, {})
        self.assertIsNone(cache["points"][-1]["formats"]["sprint"]["total"])
        completed = activities + [self.activity("open_water_swimming", 1000, 1050, hour=10)]
        updated = refresh_estimates(garmin, self.day, completed, cache)
        current = updated["points"][-1]["formats"]["sprint"]
        self.assertEqual(current["swim_input"]["source"], "open water")
        self.assertEqual(current["garmin_run"], 1200)
        self.assertTrue(current["total"])
        self.assertEqual(len(updated["points"]), HISTORY_DAYS)
