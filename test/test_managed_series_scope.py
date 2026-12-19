"""A managed scan validates Sonarr ownership before it can write or rescan."""

from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


APP_DIR = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP_DIR))
os.environ.setdefault("CONFIGPATH", str(APP_DIR.parent / "config" / "config.yml"))
(APP_DIR.parent / "logs").mkdir(exist_ok=True)

import stream_harvestarr as app


REVIEWED_PATH = "/media/TV Shows/Synthetic"
SPEC = {"series_id": 17, "series_path_sha256": sha256(REVIEWED_PATH.encode()).hexdigest()}
SERIES = {"id": 17, "path": REVIEWED_PATH, "monitored": True}
ENVIRONMENT = {"STREAM_HARVESTARR_MANAGED_SCOPE": json.dumps(SPEC)}


def fixture(rows):
    client = Mock(root_folder="/sonarr_root", sonarr_naming_ready=True, scan_interval=60,
                  download_failures=0, rescan_failures=0)
    client.filterseries.return_value = rows
    client.getseriesepisodes.return_value = []
    return client


class ManagedSeriesScopeTest(unittest.TestCase):
    def test_exact_monitored_id_and_path_allow_a_managed_scan(self):
        client = fixture([SERIES])
        evidence = app.ScanEvidence()
        with patch.dict(os.environ, ENVIRONMENT), patch.object(app, "StreamHarvester", return_value=client):
            self.assertTrue(app.main(Mock(), evidence=evidence))
        self.assertTrue(evidence.managed_scope_verified)
        client.start_scan.assert_called_once_with([SERIES])
        client.download.assert_called_once_with([SERIES], [])

    def test_missing_or_different_scope_stops_before_episode_reads_and_download(self):
        cases = (
            [],
            [SERIES, SERIES],
            [{**SERIES, "id": 19}],
            [{**SERIES, "monitored": False}],
            [{**SERIES, "path": REVIEWED_PATH + "/nested"}],
            [{**SERIES, "path": REVIEWED_PATH + "/../Other"}],
        )
        for rows in cases:
            with self.subTest(rows=rows):
                client = fixture(rows)
                evidence = app.ScanEvidence()
                with (
                    patch.dict(os.environ, ENVIRONMENT),
                    patch.object(app, "StreamHarvester", return_value=client),
                    self.assertLogs(app.logger, level="WARNING") as messages,
                ):
                    self.assertFalse(app.main(Mock(), evidence=evidence))
                self.assertFalse(evidence.managed_scope_verified)
                self.assertNotIn(REVIEWED_PATH, "\n".join(messages.output))
                client.start_scan.assert_not_called()
                client.getseriesepisodes.assert_not_called()
                client.download.assert_not_called()
                client.rescanseries.assert_not_called()

    def test_bad_configuration_is_not_an_unmanaged_scope(self):
        for value in ("", "[]", "{", json.dumps({**SPEC, "series_id": True})):
            with self.subTest(value=value):
                client = fixture([SERIES])
                with (
                    patch.dict(os.environ, {"STREAM_HARVESTARR_MANAGED_SCOPE": value}),
                    patch.object(app, "StreamHarvester", return_value=client),
                    self.assertLogs(app.logger, level="WARNING"),
                ):
                    self.assertFalse(app.main(Mock()))
                client.download.assert_not_called()

    def test_dependency_check_attests_managed_scope(self):
        for row, expected in ((SERIES, True), ({**SERIES, "id": 19}, False)):
            client = fixture([row])
            output = io.StringIO()
            with (
                patch.dict(os.environ, ENVIRONMENT),
                patch.object(app, "StreamHarvester", return_value=client),
                redirect_stdout(output),
            ):
                self.assertEqual(app.check_dependencies(Mock(), False), int(not expected))
            result = json.loads(output.getvalue())
            self.assertEqual(result["managed_scope_verified"], expected)
            self.assertEqual(result["sonarr_verified"], expected)
            self.assertEqual(client.getseriesepisodes.call_count, int(expected))


if __name__ == "__main__":
    unittest.main()
