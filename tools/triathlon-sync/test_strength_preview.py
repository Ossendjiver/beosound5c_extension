from datetime import date, datetime, timezone
import unittest

from plan import Session
from strength_preview import strength_preview


class StrengthPreviewTest(unittest.TestCase):
    config = {"start": "2026-12-07", "recovery_days": 7,
              "races": {"A": {"date": "2027-02-07"}, "B": {"date": "2027-01-10"}},
              "strength_preview": {"enabled": True, "duration_minutes": 45,
                                   "before_minutes": 10, "after_minutes": 5,
                                   "weekday_times": ["17:30"], "weekend_times": []}}
    sunday = datetime(2026, 12, 13, 16, tzinfo=timezone.utc)

    def test_three_spaced_visits_with_full_booking(self):
        result = strength_preview(self.config, self.sunday, "2026-12-13", [], [])
        self.assertEqual(result["week_start"], "2026-12-14")
        self.assertTrue(result["minimum_met"])
        self.assertEqual([visit["start"][:10] for visit in result["visits"]],
                         ["2026-12-14", "2026-12-16", "2026-12-18"])
        self.assertEqual(result["visits"][0]["start"][11:16], "17:20")
        self.assertEqual(result["visits"][0]["end"][11:16], "18:20")

    def test_falls_back_to_one_and_respects_triathlon_padding(self):
        day = date(2026, 12, 14)
        run_start = datetime(2026, 12, 14, 16, 30, tzinfo=timezone.utc)
        run = Session("run", day, "running", "Endurance", 45, "", (), start=run_start, buffers=(10, 10))
        busy = [(datetime(2026, 12, day, 17, tzinfo=timezone.utc),
                 datetime(2026, 12, day, 19, tzinfo=timezone.utc)) for day in (15, 16, 17)]
        result = strength_preview(self.config, self.sunday, "2026-12-13", [run], busy)
        self.assertEqual([visit["start"][:10] for visit in result["visits"]], ["2026-12-18"])
        self.assertTrue(result["minimum_met"])

    def test_reports_shortfall_when_no_slot_fits(self):
        busy = [(datetime(2026, 12, 14, tzinfo=timezone.utc), datetime(2026, 12, 21, tzinfo=timezone.utc))]
        result = strength_preview(self.config, self.sunday, "2026-12-13", [], busy)
        self.assertFalse(result["minimum_met"])
        self.assertEqual(result["visits"], [])
