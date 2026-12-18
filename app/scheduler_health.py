"""Record scan evidence and coordinate the worker with its deployment lock."""

import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from time import time


STATUS = Path("/tmp/stream-harvestarr-scheduler.json")


def start_ticks(pid):
    raw = Path(f"/proc/{pid}/stat").read_text()
    return int(raw.rsplit(")", 1)[1].split()[19])


@contextmanager
def scan_lock(path):
    """Join the coordinator's existing lock file before touching scan state."""
    import fcntl

    if not Path(path).is_absolute():
        raise ValueError("Scan lock path must be absolute")
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Scan lock must be a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@dataclass
class ScanEvidence:
    interval_seconds: int | None = None
    sonarr_verified: bool = False
    managed_scope_verified: bool | None = None
    matched_series: int | None = None
    wanted_episodes: int | None = None
    download_failures: int = 0
    rescan_failures: int = 0


class SchedulerState:
    def __init__(self, path=STATUS, lock_path=None):
        self.path = path
        self.lock_path = lock_path
        self.pid = os.getpid()
        self.started = start_ticks(self.pid)
        self.completed = None
        self.completed_interval = None
        self.completed_matches = None
        self.completed_managed_scope = None

    def record(self, phase, scan_started, scan_finished, evidence):
        payload = {
            "pid": self.pid,
            "started": self.started,
            "phase": phase,
            "scan_started_at": scan_started,
            "scan_finished_at": scan_finished,
            "last_completed_scan": self.completed,
            "last_completed_interval_seconds": self.completed_interval,
            "last_completed_matches": self.completed_matches,
            "last_completed_managed_scope_verified": self.completed_managed_scope,
            **asdict(evidence),
        }
        with NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(payload, stream)
                stream.flush()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def run(self, scan, cache, **kwargs):
        guarded = self.lock_path is not None
        lock = scan_lock(self.lock_path) if guarded else nullcontext()
        with lock:
            started = time()
            evidence = ScanEvidence()
            self.record("scanning", started, None, evidence)
            healthy = False
            try:
                outcome = scan(
                    cache, evidence=evidence,
                    require_sonarr_naming=guarded, **kwargs,
                )
                healthy = (
                    outcome is True and evidence.sonarr_verified
                    and evidence.download_failures == 0 and evidence.rescan_failures == 0
                )
                return outcome
            finally:
                finished = time()
                if healthy:
                    self.completed = finished
                    self.completed_interval = evidence.interval_seconds
                    self.completed_matches = evidence.matched_series
                    self.completed_managed_scope = evidence.managed_scope_verified
                self.record("idle" if healthy else "degraded", started, finished, evidence)


def read_status(path=STATUS):
    saved = json.loads(path.read_text())
    pid, started, phase = saved["pid"], saved["started"], saved["phase"]
    if (type(pid) is not int or pid < 1 or type(started) is not int
            or phase not in {"scanning", "idle", "degraded"} or start_ticks(pid) != started):
        raise ValueError("Scheduler status belongs to an unavailable process")
    return {key: saved[key] for key in (
        "phase", "scan_started_at", "scan_finished_at", "last_completed_scan",
        "last_completed_interval_seconds", "last_completed_matches",
        "last_completed_managed_scope_verified", *asdict(ScanEvidence()),
    )}


def is_healthy(state, now, *, idle, grace_seconds, min_matches):
    if state["phase"] == "degraded" or (idle and state["phase"] != "idle"):
        return False
    completed = state["last_completed_scan"]
    interval = state["last_completed_interval_seconds"]
    if (type(completed) not in (int, float) or not math.isfinite(completed)
            or type(interval) is not int or interval <= 0
            or not 0 <= now - completed <= interval + grace_seconds):
        return False
    matches = state["last_completed_matches"]
    return type(matches) is int and matches >= min_matches


def nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", action="store_true", help="require no scan in progress")
    parser.add_argument("--grace-seconds", type=nonnegative, default=300,
                        help="allow this much time beyond the configured scan interval")
    parser.add_argument("--min-matches", type=nonnegative, default=0,
                        help="require at least this many matched sources on an idle scan")
    args = parser.parse_args(argv)
    try:
        state = read_status()
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        print(json.dumps({"phase": "unavailable", "healthy": False}))
        return 1
    state["healthy"] = is_healthy(state, time(), idle=args.idle, grace_seconds=args.grace_seconds,
                                  min_matches=args.min_matches)
    print(json.dumps(state))
    return int(not state["healthy"])


if __name__ == "__main__":
    raise SystemExit(main())
