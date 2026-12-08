from datetime import date, timedelta
import unittest
from unittest.mock import Mock

from training_level import refresh_training_level


class TrainingLevelTest(unittest.TestCase):
    def test_uses_a_single_peak_training_window_and_real_current_readings(self):
        today, race = date(2026, 12, 10), date(2026, 3, 22)

        def activity(key, day, kind, distance, seconds):
            return {"activityId": key, "startTimeLocal": f"{day}T08:00:00", "distance": distance,
                    "duration": seconds, "activityType": {"typeKey": kind}, "averageHR": 145}

        past = [activity(1, race - timedelta(days=53), "lap_swimming", 1000, 1200),
                activity(2, race - timedelta(days=32), "cycling", 30_000, 4000),
                activity(3, race, "multi_sport", 112_000, 21000) | {"parent": True}]
        recent = [activity(4, today, "lap_swimming", 1500, 1800),
                  activity(5, today - timedelta(days=2), "running", 5000, 1500)]
        client = Mock()
        client.get_activities_by_date.return_value = past
        client.get_body_composition.return_value = {"dateWeightList": [
            {"calendarDate": today.isoformat(), "weight": 75_000, "bodyFat": 17.2}]}
        client.get_rhr_daily.return_value = [{"value": 48}]
        client.get_hrv_data_range.return_value = {"hrvSummaries": [{"lastNightAvg": 71}]}
        client.get_max_metrics_range.return_value = [{"generic": {"calendarDate": today.isoformat(),
                                                                  "sport": "RUNNING", "vo2MaxValue": 52}}]
        result = refresh_training_level(client, today, recent, {}, {})
        self.assertEqual(result["race"], "2026-03-22")
        self.assertEqual(result["peak"]["end"], "2026-02-24")
        self.assertEqual(result["peak"]["metrics"]["bike"], 27)
        self.assertNotIn("activityId", result["current"])
        current = result["current"]["metrics"]
        self.assertEqual((current["mass"], current["fat"], current["run"], current["vo2_run"]),
                         (75, 17.2, 300, 52))
        self.assertIsNone(current["vo2_bike"])
        self.assertIsNone(current["brick"])
        self.assertIs(refresh_training_level(client, today, recent, {}, result), result)
