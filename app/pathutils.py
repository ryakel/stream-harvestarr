"""Pure path helpers shared between the app and its unit tests.

This module is deliberately free of import-time side effects (no env-var
reads, no argument parsing) so it can be imported directly from tests --
unlike ``stream_harvestarr.py`` and ``utils.py``, which both read
``os.environ['CONFIGPATH']`` at module load and therefore can't be imported
in a bare test environment.
"""

from hashlib import sha256
import json
from pathlib import PurePosixPath
import re


# Default download-path prefix, preserved for backward compatibility with the
# original hardcoded ``/sonarr_root`` mount point (see issue #137).
DEFAULT_ROOT_FOLDER = '/sonarr_root'


def normalize_root_folder(raw_value):
    """Normalize a configured ``root_folder`` value.

    - An explicit empty string stays ``''`` -- meaning "use Sonarr's absolute
      path directly, with no prefix" (the TRaSH Guides same-path layout).
    - Any other value has its trailing slashes stripped so that ``/data`` and
      ``/data/`` behave identically.
    """
    return '' if raw_value == '' else raw_value.rstrip('/')


def managed_series_matches(specification, matches, root_folder):
    """Validate a managed Sonarr series before a scan reads episodes or downloads."""
    if specification is None:
        return None

    try:
        expected = json.loads(specification)
        if set(expected) != {"series_id", "series_path_sha256"}:
            return False
        expected_id = expected["series_id"]
        expected_path = expected["series_path_sha256"]
        if (type(expected_id) is not int or expected_id <= 0
                or not isinstance(expected_path, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_path)
                or root_folder != DEFAULT_ROOT_FOLDER):
            return False
        series, = matches
        path = series["path"]
        canonical = PurePosixPath(path)
        if canonical.root != "/" or ".." in canonical.parts or str(canonical) != path:
            return False
        series_id = series["id"]
        return (type(series_id) is int and series_id == expected_id and series["monitored"] is True
                and sha256(path.encode("utf-8")).hexdigest() == expected_path)
    except (KeyError, TypeError, ValueError):
        return False
