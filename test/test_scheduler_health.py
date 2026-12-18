from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import scheduler_health as health


def idle(_cache, *, evidence, require_sonarr_naming):
    evidence.interval_seconds = 720 * 60
    evidence.sonarr_verified = True
    evidence.matched_series = 1
    evidence.wanted_episodes = 0
    return True


class SchedulerHealthTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "state.json"
        self.enterContext(patch.object(health, "start_ticks", return_value=10))

    def test_running_idle_and_degraded_states_follow_scan_outcome(self):
        state = health.SchedulerState(self.path)

        def scan(cache, **kwargs):
            active = health.read_status(self.path)
            self.assertEqual(active["phase"], "scanning")
            self.assertIsNone(active["scan_finished_at"])
            return idle(cache, **kwargs)

        state.run(scan, None)
        completed = health.read_status(self.path)
        self.assertEqual(completed["phase"], "idle")
        self.assertTrue(completed["sonarr_verified"])
        self.assertEqual(completed["wanted_episodes"], 0)
        self.assertEqual(completed["matched_series"], 1)
        self.assertEqual(completed["last_completed_scan"], completed["scan_finished_at"])
        self.assertLessEqual(completed["scan_started_at"], completed["scan_finished_at"])

        state.run(lambda _cache, **_kwargs: False, None)
        failed = health.read_status(self.path)
        self.assertEqual(failed["phase"], "degraded")
        self.assertFalse(failed["sonarr_verified"])
        self.assertEqual(failed["last_completed_scan"], completed["last_completed_scan"])

    def test_last_successful_scope_evidence_stays_available_during_later_scan(self):
        state = health.SchedulerState(self.path)

        def managed(cache, *, evidence, require_sonarr_naming):
            evidence.managed_scope_verified = True
            return idle(cache, evidence=evidence, require_sonarr_naming=require_sonarr_naming)

        def refused(_cache, *, evidence, require_sonarr_naming):
            active = health.read_status(self.path)
            self.assertIsNone(active["managed_scope_verified"])
            self.assertIs(active["last_completed_managed_scope_verified"], True)
            evidence.managed_scope_verified = False
            return False

        state.run(managed, None)
        state.run(refused, None)
        degraded = health.read_status(self.path)
        self.assertEqual(degraded["phase"], "degraded")
        self.assertIs(degraded["managed_scope_verified"], False)
        self.assertIs(degraded["last_completed_managed_scope_verified"], True)

    def test_exception_finishes_evidence_without_claiming_success(self):
        state = health.SchedulerState(self.path)

        def scan(_cache, **_kwargs):
            raise ValueError("private details")

        with self.assertRaises(ValueError):
            state.run(scan, None)
        failed = health.read_status(self.path)
        self.assertEqual(failed["phase"], "degraded")
        self.assertIsNone(failed["last_completed_scan"])
        self.assertIsNotNone(failed["scan_finished_at"])
        self.assertNotIn("private details", self.path.read_text())

    def test_partial_download_or_rescan_failure_is_degraded(self):
        state = health.SchedulerState(self.path)
        for failure in ("download_failures", "rescan_failures"):
            with self.subTest(failure=failure):
                def scan(cache, **kwargs):
                    idle(cache, **kwargs)
                    setattr(kwargs["evidence"], failure, 1)
                    return True

                state.run(scan, None)
                saved = health.read_status(self.path)
                self.assertEqual(saved["phase"], "degraded")
                self.assertEqual(saved[failure], 1)
                self.assertIsNone(saved["last_completed_scan"])

    def test_stale_checkpoint_refuses_reused_process_id(self):
        self.path.write_text(json.dumps({"pid": 5, "started": 11, "phase": "idle"}))
        with self.assertRaises(ValueError):
            health.read_status(self.path)

    def test_freshness_and_idle_checks_distinguish_active_work(self):
        self.enterContext(patch.object(health, "time", return_value=100.0))
        state = health.SchedulerState(self.path)

        def status_healthy(snapshot, now, *, idle_only=False, matches=1):
            return health.is_healthy(snapshot, now, idle=idle_only, grace_seconds=60,
                                     min_matches=matches)

        def startup(cache, **kwargs):
            self.assertFalse(status_healthy(health.read_status(self.path), 100.0))
            return idle(cache, **kwargs)

        state.run(startup, None)
        snapshot = health.read_status(self.path)
        self.assertTrue(status_healthy(snapshot, 100.0, idle_only=True))
        self.assertTrue(status_healthy(snapshot, 100.0 + 720 * 60 + 60, idle_only=True))
        self.assertFalse(status_healthy(snapshot, 100.0 + 720 * 60 + 61))
        self.assertFalse(status_healthy(snapshot, 99.0))
        self.assertFalse(status_healthy(snapshot, 100.0, matches=2))

        def active(cache, **kwargs):
            snapshot = health.read_status(self.path)
            self.assertTrue(status_healthy(snapshot, 100.0))
            self.assertFalse(status_healthy(snapshot, 100.0, idle_only=True))
            return idle(cache, **kwargs)

        state.run(active, None)

    def test_release_lock_excludes_startup_and_subsequent_scans(self):
        lock = self.path.with_name("scan.lock")
        lock.touch()
        state = health.SchedulerState(self.path, lock_path=lock)
        original_flock = fcntl.flock
        attempted = Event()
        entered = Event()

        def observed_flock(fd, flags):
            attempted.set()
            return original_flock(fd, flags)

        def scan(cache, **kwargs):
            with lock.open("r+") as contender:
                with self.assertRaises(BlockingIOError):
                    original_flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertTrue(kwargs["require_sonarr_naming"])
            entered.set()
            return idle(cache, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as worker:
            for name in ("startup", "scheduled"):
                with self.subTest(path=name):
                    attempted.clear()
                    entered.clear()
                    before = self.path.read_bytes() if self.path.exists() else None
                    with lock.open("r+") as release:
                        original_flock(release, fcntl.LOCK_EX)
                        with patch.object(fcntl, "flock", side_effect=observed_flock):
                            result = worker.submit(state.run, scan, None)
                            self.assertTrue(attempted.wait(2))
                            self.assertFalse(entered.is_set())
                            status = self.path.read_bytes() if self.path.exists() else None
                            self.assertEqual(status, before)
                    self.assertTrue(result.result(timeout=2))
                    self.assertTrue(entered.is_set())

    def test_lock_does_not_create_or_follow_a_replacement(self):
        with self.assertRaises(ValueError):
            health.SchedulerState(self.path, "").run(idle, None)
        missing = self.path.with_name("missing.lock")
        with self.assertRaises(FileNotFoundError):
            health.SchedulerState(self.path, missing).run(idle, None)
        self.assertFalse(missing.exists())
        existing = self.path.with_name("existing.lock")
        existing.touch()
        missing.symlink_to(existing)
        with self.assertRaises(OSError):
            health.SchedulerState(self.path, missing).run(idle, None)
        self.assertFalse(self.path.exists())
