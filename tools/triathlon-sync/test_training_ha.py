import json
import unittest

from training_ha import messages, training_graphs


class TrainingGraphExportTest(unittest.TestCase):
    def test_exports_chart_data_without_unrelated_snapshot_details(self):
        graphs = training_graphs({
            "week_start": "2026-12-07",
            "activities": [{"title": "Endurance", "state": "Completed", "gps": "private", "details": "private"}],
            "training_level": {"current": {"start": "2026-11-12", "end": "2026-12-09",
                                          "metrics": {"swim": 122, "unrelated": "private"}}},
            "race_estimates": [{"date": "2026-12-09", "formats": {
                "sprint": {"total": 5000, "legs": {"swim": 900}, "private_detail": "private"}}}],
        })
        self.assertNotIn("private", json.dumps(graphs))
        self.assertEqual(graphs["trend"], [["2026-12-09", 5000, None, None]])
        self.assertEqual(graphs["estimates"]["sprint"]["legs"], {"swim": 900})
        self.assertEqual(graphs["comparison"]["current"]["metrics"], {"swim": 122})
        published = {topic: payload for topic, payload, _, _ in messages({"completed": 3}, graphs)}
        self.assertEqual(json.loads(published["beosound5c/training/summary"]), {"completed": 3})
        self.assertEqual(json.loads(published["beosound5c/training/graphs"]), graphs)
