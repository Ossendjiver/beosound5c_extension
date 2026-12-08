from datetime import date, datetime, time, timedelta
import unittest
from unittest.mock import Mock

from race_estimates import refresh_estimates
from race_fatigue import compare_fatigue, fatigue_inputs, run_factors


class RaceFatigueTest(unittest.TestCase):
    today = date(2026, 12, 8)
    prior = (1.04, 1.08, 1.15)

    def row(self, key, kind, offset, hour, seconds, metres, heart_rate=146):
        stamp = datetime.combine(self.today + timedelta(days=offset), time(hour))
        return {"activityId": key, "activityType": {"typeKey": kind}, "startTimeLocal": stamp.isoformat(),
                "distance": metres, "duration": seconds, "elapsedDuration": seconds,
                "averageHR": heart_rate, "elevationGain": 20}

    def test_calibrates_brick_and_recovery_separately_with_matched_runs(self):
        rows, readiness = [], {}
        for index, offset in enumerate((-24, -17, -10)):
            rows.extend([
                self.row(f"ride{index}", "cycling", offset, 8, 3480, 25_000),
                self.row(f"brick{index}", "running", offset, 9, 1730, 5_000),
                self.row(f"control{index}", "running", offset + 1, 9, 1500, 5_000),
                self.row(f"low{index}", "running", offset + 2, 9, 1600, 5_000),
            ])
            for day, score in ((offset, 76), (offset + 1, 75), (offset + 2, 35)):
                stamp = self.today + timedelta(days=day)
                readiness[stamp.isoformat()] = {"score": score, "when": f"{stamp}T07:00:00"}
        inputs = fatigue_inputs(Mock(), self.today, rows)
        evidence = compare_fatigue(self.today, readiness, inputs)
        self.assertEqual([len(part) for part in evidence], [3, 3])
        _, normal = run_factors(self.prior, 5600, 2500, 76, evidence)
        recovered, low = run_factors(self.prior, 5600, 2500, 35, evidence)
        self.assertGreater(normal["brick_pct"], 8)
        self.assertEqual(low["brick_pct"], normal["brick_pct"])
        self.assertEqual(normal["recovery_pct"], 0)
        self.assertGreater(low["recovery_pct"], 0)
        self.assertGreater(recovered[1], 1.08)
        _, half = run_factors((1.06, 1.12, 1.23), 13_000, 5800, 76, evidence)
        self.assertEqual(half["brick_pairs"], 0)
        self.assertEqual(half["brick_pct"], 12)

    def test_reads_multisport_children_and_skips_a_late_run(self):
        parent = self.row("p", "multi_sport", 0, 8, 5600, 23_000) | {"parent": True}
        ride = self.row("b", "cycling", 0, 8, 3540, 21_000)
        run = self.row("r", "running", 0, 9, 1600, 5_000)
        other = self.row("s", "running", 0, 11, 1550, 5_000)
        garmin = Mock()
        garmin.get_activity.side_effect = [
            {"metadataDTO": {"childIds": ["b", "t", "r"], "childActivityTypes": ["CYCLING", "TRANSITION", "RUNNING"]}},
            {"summaryDTO": ride, "activityTypeDTO": ride["activityType"]},
            {"summaryDTO": run, "activityTypeDTO": run["activityType"]},
        ]
        standalone, bricks = fatigue_inputs(garmin, self.today, [parent, other])
        self.assertEqual([leg.key for leg in standalone], ["s"])
        self.assertEqual([(bike.key, run.key) for bike, run in bricks], [("b", "r")])
        self.assertEqual(garmin.get_activity.call_count, 3)

    def test_sparse_low_readiness_widens_range_and_preserves_garmin_baseline(self):
        day = self.today.isoformat()
        garmin = Mock()
        garmin.get_training_readiness_range.return_value = [
            {"inputContext": "AFTER_POST_EXERCISE_RESET", "timestampLocal": f"{day}T10:00:00", "score": 10},
            {"inputContext": "AFTER_WAKEUP_RESET", "timestampLocal": f"{day}T07:00:00", "score": 38},
        ]
        garmin.get_race_predictions.return_value = {"calendarDate": day, "time10K": 2500}
        rows = [self.row("b", "cycling", 0, 8, 5350, 38_000),
                self.row("s", "lap_swimming", 0, 12, 1850, 1500)]
        result = refresh_estimates(garmin, self.today, rows, {"backfilled": True})
        olympic = result["points"][-1]["formats"]["olympic"]
        self.assertEqual(olympic["fatigue"]["readiness"], 38)
        self.assertEqual(olympic["garmin_run"], 2500)
        self.assertEqual(olympic["legs"]["run"], 2700)
        normal, _ = run_factors(self.prior, 5600, 2500, 75, ([], []))
        low, _ = run_factors(self.prior, 5600, 2500, 38, ([], []))
        self.assertEqual(normal[:2], low[:2])
        self.assertGreater(low[2], normal[2])
