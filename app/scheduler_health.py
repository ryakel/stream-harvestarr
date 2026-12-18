"""Report the state of the current scheduler process without network calls."""

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time


STATUS = Path("/tmp/stream-harvestarr-scheduler.json")


def start_ticks(pid):
    stat = Path(f"/proc/{pid}/stat").read_text()
    return int(stat.rsplit(")", 1)[1].split()[19])


class SchedulerState:
    def __init__(self, path=STATUS):
        self.path = path
        self.pid = os.getpid()
        self.started = start_ticks(self.pid)
        self.completed = None

    def record(self, phase):
        if phase == "idle":
            self.completed = time()
        payload = {"pid": self.pid, "started": self.started, "phase": phase,
                   "last_completed_scan": self.completed}
        with NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(payload, stream)
                stream.flush()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def run(self, scan, cache, **kwargs):
        self.record("scanning")
        outcome = scan(cache, **kwargs)
        self.record("degraded" if outcome is False else "idle")
        return outcome


def read_status(path=STATUS):
    saved = json.loads(path.read_text())
    pid, started, phase = saved["pid"], saved["started"], saved["phase"]
    if (type(pid) is not int or pid < 1 or type(started) is not int
            or phase not in {"scanning", "idle", "degraded"} or start_ticks(pid) != started):
        raise ValueError("Scheduler status belongs to an unavailable process")
    return {"phase": phase, "last_completed_scan": saved["last_completed_scan"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", action="store_true", help="require no scan in progress")
    args = parser.parse_args()
    try:
        state = read_status()
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        print(json.dumps({"phase": "unavailable"}))
        return 1
    print(json.dumps(state))
    return int(state["phase"] == "degraded" or (args.idle and state["phase"] != "idle"))


if __name__ == "__main__":
    raise SystemExit(main())
