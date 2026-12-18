import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import scheduler_health as health


class SchedulerHealthTest(unittest.TestCase):
    def test_running_idle_and_degraded_states_follow_scan_outcome(self):
        with TemporaryDirectory() as directory, patch.object(health, "start_ticks", return_value=10):
            path = Path(directory) / "state.json"
            state = health.SchedulerState(path)

            def scan(_):
                self.assertEqual(health.read_status(path)["phase"], "scanning")
                return True

            state.run(scan, None)
            completed = health.read_status(path)["last_completed_scan"]
            self.assertIsNotNone(completed)
            self.assertEqual(health.read_status(path)["phase"], "idle")
            state.run(lambda _: False, None)
            self.assertEqual(health.read_status(path), {"phase": "degraded", "last_completed_scan": completed})

    def test_stale_checkpoint_refuses_reused_process_id(self):
        with TemporaryDirectory() as directory, patch.object(health, "start_ticks", return_value=11):
            path = Path(directory) / "state.json"
            path.write_text(json.dumps({"pid": 5, "started": 10, "phase": "idle", "last_completed_scan": 20.0}))
            with self.assertRaises(ValueError):
                health.read_status(path)

    def test_idle_flag_differentiates_active_and_idle_scheduler(self):
        with patch.object(health, "read_status", return_value={"phase": "scanning"}):
            with patch.object(sys, "argv", ["scheduler_health.py"]):
                self.assertEqual(health.main(), 0)
            with patch.object(sys, "argv", ["scheduler_health.py", "--idle"]):
                self.assertEqual(health.main(), 1)
