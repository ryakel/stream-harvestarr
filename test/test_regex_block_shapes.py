"""Regression tests for the shapes a series' regex block may take (SH-14).

The wiki documents ``replace`` as optional for both regex.sonarr and
regex.site, but filterseries() subscripted it, so leaving it out raised a
KeyError that escaped the per-series skip and stopped the scan for every
series. A malformed block must cost only its own series.
"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'app'))
sys.path.insert(0, APP_DIR)
os.environ.setdefault('CONFIGPATH', os.path.join(APP_DIR, '..', 'config', 'config.yml'))
os.makedirs(os.path.join(APP_DIR, '..', 'logs'), exist_ok=True)
sys.argv = sys.argv[:1]

import stream_harvestarr as app  # noqa: E402


class RegexBlockShapeTests(unittest.TestCase):
    def setUp(self):
        self.client = object.__new__(app.StreamHarvester)
        self.client.services = {}
        self.client.series = [
            {'title': 'Show', 'url': 'https://www.youtube.com/@Show'},
            {'title': 'Other', 'url': 'https://www.youtube.com/@Other'},
        ]
        # filterseries() empties the list it is given, so hand out a new one each call.
        self.client.get_series = Mock(side_effect=lambda: [
            {'id': 1, 'title': 'Show', 'path': '/tv/Show', 'monitored': True},
            {'id': 2, 'title': 'Other', 'path': '/tv/Other', 'monitored': True},
        ])

    def test_oversized_repeat_skips_only_its_series(self):
        for key in ("require", "site", "sonarr"):
            with self.subTest(key=key):
                pattern = "a{4294967296}"
                self.client.series[0]["regex"] = {
                    key: pattern if key == "require" else {"match": pattern}
                }
                with self.assertLogs("stream_harvestarr", level="ERROR") as logs:
                    matched = self.client.filterseries()
                self.assertEqual([s["title"] for s in matched], ["Other"])
                self.assertIn('Skipping series "Show"', '\n'.join(logs.output))

    def test_compiler_recursion_limit_skips_only_its_series(self):
        for key in ("require", "site", "sonarr"):
            with self.subTest(key=key):
                self.client.series[0]["regex"] = {
                    key: "episode" if key == "require" else {"match": "episode"}
                }
                # Simulate the compiler limit without relying on the host's stack depth.
                with self.assertLogs("stream_harvestarr", level="ERROR") as logs:
                    with patch.object(app.re, "compile", side_effect=RecursionError):
                        matched = self.client.filterseries()
                self.assertEqual([s["title"] for s in matched], ["Other"])
                self.assertIn('Skipping series "Show"', '\n'.join(logs.output))

    def test_site_replace_is_optional(self):
        self.client.series[0]['regex'] = {'site': {'match': r'\s*\|.*$'}}
        show = self.client.filterseries()[0]
        self.assertEqual(show['site_regex_replace'], '')
        self.assertEqual(app.apply_site_regex('Title | Channel', show['site_regex']), 'Title')

    def test_sonarr_replace_is_optional(self):
        self.client.series[0]['regex'] = {'sonarr': {'match': r' \(Extended\)$'}}
        show = self.client.filterseries()[0]
        self.assertEqual(show['sonarr_regex_replace'], '')

    def test_explicit_replace_still_used(self):
        self.client.series[0]['regex'] = {'site': {'match': 'a', 'replace': 'b'}}
        self.assertEqual(self.client.filterseries()[0]['site_regex_replace'], 'b')

    def test_malformed_blocks_skip_only_their_series(self):
        for regex in (
            {'site': {'replace': ''}},
            {'sonarr': {'replace': ''}},
            {'site': 'not a mapping'},
            {'site': {'match': 'a', 'replace': 5}},
            {'sonarr': {'match': 'a', 'replace': 5}},
            {'require': {'not': 'a string'}},
            {'require': b'episode'},
            'not a mapping',
        ):
            with self.subTest(regex=regex):
                self.client.series[0]['regex'] = regex
                with self.assertLogs('stream_harvestarr', level='ERROR') as logs:
                    matched = self.client.filterseries()
                self.assertEqual([series['title'] for series in matched], ['Other'])
                self.assertIn('Skipping series "Show"', '\n'.join(logs.output))

    def test_mixed_unknown_keys_do_not_interrupt_later_warnings(self):
        # BaseLoader returns strings for scalar keys, but direct mappings may not.
        for bad in ({1: 'unused'}, {1: 'unused', 'sight': {}}):
            for entry in (bad, {'regex': bad}):
                with self.subTest(entry=entry), self.assertLogs('stream_harvestarr', level='WARNING') as logs:
                    app.warn_unknown_keys(
                        [entry, {'title': 'Other', 'typo': True}], app.KNOWN_SERIES_KEYS, 'Series'
                    )
                    self.assertEqual(len(logs.output), 2)
                    self.assertIn('<non-string>', logs.output[0])
                    self.assertNotIn('unused', logs.output[0])
                    if 'sight' in bad:
                        self.assertIn('sight', logs.output[0])
                    self.assertIn('typo', logs.output[1])

    def test_unknown_regex_key_warning_lists_require(self):
        with self.assertLogs('stream_harvestarr', level='WARNING') as logs:
            app.warn_unknown_keys(
                [{'title': 'Show', 'regex': {'sight': {}}}], app.KNOWN_SERIES_KEYS, 'Series'
            )
        self.assertIn('Valid keys: require, site, sonarr', '\n'.join(logs.output))


if __name__ == '__main__':
    unittest.main()
