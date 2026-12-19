"""Regression tests for scheduled scan lifecycle behavior."""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, call, patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'app'))
sys.path.insert(0, APP_DIR)

os.environ.setdefault('CONFIGPATH', os.path.join(APP_DIR, '..', 'config', 'config.yml'))
os.makedirs(os.path.join(APP_DIR, '..', 'logs'), exist_ok=True)
sys.argv = sys.argv[:1]

import stream_harvestarr  # noqa: E402


SERIES = [{'id': 1, 'title': 'Show', 'path': '/tv/Show'}]
EPISODE = {'seriesId': 1, 'title': 'Episode', 'seasonNumber': 1, 'episodeNumber': 1}


class ScanLifecycleTests(unittest.TestCase):
    def test_each_scan_reloads_the_harvester_around_shared_cache(self):
        cache = Mock()
        clients = []
        for _ in range(2):
            client = Mock()
            client.playlist_cache = cache
            client.filterseries.return_value = []
            client.getseriesepisodes.return_value = []
            clients.append(client)

        with patch.object(stream_harvestarr, 'StreamHarvester', side_effect=clients) as constructor:
            stream_harvestarr.main(cache)
            stream_harvestarr.main(cache)

        self.assertEqual(
            constructor.call_args_list,
            [call(cache, debug=False), call(cache, debug=False)],
        )
        for client in clients:
            client.start_scan.assert_called_once_with([])
            client.getseriesepisodes.assert_called_once_with([])
            client.download.assert_called_once_with([], [])
        self.assertEqual(cache.end_scan.call_count, 2)

    def test_read_only_check_collects_sonarr_data_without_running_a_scan(self):
        client = Mock(scan_interval=720, sonarr_naming_ready=True)
        client.filterseries.return_value = SERIES
        client.getseriesepisodes.return_value = []
        output = io.StringIO()
        with (
            patch.object(stream_harvestarr, 'StreamHarvester', return_value=client),
            redirect_stdout(output),
        ):
            self.assertEqual(stream_harvestarr.check_dependencies(Mock(), False), 0)
        self.assertEqual(json.loads(output.getvalue()), {
            'sonarr_verified': True, 'matched_series': 1,
            'wanted_episodes': 0, 'interval_seconds': 720 * 60,
        })
        client.getseriesepisodes.assert_called_once_with(SERIES)
        client.start_scan.assert_not_called()
        client.download.assert_not_called()

    def test_read_only_check_fails_if_sonarr_denies_episodes(self):
        client = Mock(scan_interval=720, sonarr_naming_ready=True)
        client.filterseries.return_value = SERIES
        client.getseriesepisodes.side_effect = stream_harvestarr.requests.HTTPError(
            'private request detail',
        )
        output = io.StringIO()
        with (
            patch.object(stream_harvestarr, 'StreamHarvester', return_value=client),
            redirect_stdout(output),
            self.assertLogs(stream_harvestarr.logger, level='WARNING') as logs,
        ):
            self.assertEqual(stream_harvestarr.check_dependencies(Mock(), False), 1)
        self.assertFalse(json.loads(output.getvalue())['sonarr_verified'])
        self.assertNotIn('private request detail', '\n'.join(logs.output))
        client.download.assert_not_called()

    def test_guarded_scan_holds_downloads_if_sonarr_naming_failed(self):
        client = Mock(sonarr_naming_ready=False)
        client.filterseries.return_value = SERIES
        evidence = stream_harvestarr.ScanEvidence()
        with (
            patch.object(stream_harvestarr, 'StreamHarvester', return_value=client),
            self.assertLogs(stream_harvestarr.logger, level='WARNING'),
        ):
            self.assertFalse(stream_harvestarr.main(
                Mock(), evidence=evidence, require_sonarr_naming=True,
            ))
        self.assertEqual(evidence.matched_series, 1)
        self.assertFalse(evidence.sonarr_verified)
        client.start_scan.assert_not_called()
        client.download.assert_not_called()

    def test_sonarr_rescan_failure_stays_inside_download_error_boundary(self):
        client = object.__new__(stream_harvestarr.StreamHarvester)
        client.find_episode = Mock(return_value='https://youtu.be/video')
        client.download_options = Mock(return_value={})
        client.download_video = Mock()
        client.rescanseries = Mock(side_effect=RuntimeError('Sonarr unavailable'))
        client.handle_download_error = Mock(return_value=False)

        series = SERIES[0]
        with self.assertLogs(stream_harvestarr.logger, level='WARNING'):
            result = client.download_episode(series, EPISODE, 1)

        self.assertFalse(result)
        client.rescanseries.assert_called_once_with(series['id'])
        client.handle_download_error.assert_not_called()
        self.assertEqual(client.rescan_failures, 1)


if __name__ == '__main__':
    unittest.main()
