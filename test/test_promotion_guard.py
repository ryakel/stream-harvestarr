"""Exercise the promotion workflow's actual Python guard with synthetic reads only."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/cron-promote-rc.yaml"
REPO = "registry.invalid/fixture"
GET = ["manifest", "get", REPO + ":latest", "--format", "raw-body"]
DIGEST = ["image", "digest", REPO + ":latest"]
RC = "sha256:" + "a" * 64
INDEX = json.dumps({
    "schemaVersion": 2,
    "mediaType": "application/vnd.oci.image.index.v1+json",
    "manifests": [{
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "size": 120,
        "digest": "sha256:" + "b" * 64,
    }],
}).encode()
LATEST = "sha256:" + hashlib.sha256(INDEX).hexdigest()
PREFIX = f"failed to get manifest {REPO}:latest: request failed: not found [http 404]: "
MISSING = '{"errors":[{"code":"MANIFEST_UNKNOWN","message":"manifest unknown"}]}\n\n'


@pytest.fixture
def guard(tmp_path):
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["promote"]["steps"]
    step, = [s for s in steps if s["name"] == "Refuse to promote a stale :rc"]
    # Only run the reviewed Python heredoc. Recheck the fake CLI contract on changes.
    script = step["run"]
    if hashlib.sha256(script.encode()).hexdigest() != (
        "c937d3520cbdbf77a7c7d6f14be614d134a90ae2bcb446ada3fcec8c47391c7b"
    ):
        pytest.fail("Review the changed guard before updating its digest")
    body = script.split("python3 - <<'PYTHON'\n", 1)[1].removesuffix("PYTHON\n")
    cli = tmp_path / "regctl"
    cli.write_text(f"#!{sys.executable} -I\n" + """
import json, pathlib, sys
args = sys.argv[1:]
with open("calls", "a") as log:
    print(json.dumps(args), file=log)
if args[:2] == ["manifest", "get"]:
    sys.stdout.buffer.write(pathlib.Path("manifest").read_bytes())
    error = pathlib.Path("error").read_bytes()
    sys.stderr.buffer.write(error)
    sys.exit(1 if error else 0)
if args[:2] == ["image", "digest"]:
    print(pathlib.Path("digest").read_text())
    sys.exit(0)
sys.exit(70)
""")
    cli.chmod(0o700)

    def run(manifest=INDEX, error="", digest=LATEST, rc=RC):
        (tmp_path / "manifest").write_bytes(manifest)
        (tmp_path / "error").write_text(error)
        (tmp_path / "digest").write_text(digest)
        result = subprocess.run(
            [sys.executable, "-I", "-c", body], cwd=tmp_path, capture_output=True,
            env={"PATH": str(tmp_path), "REPO": REPO, "RC_DIGEST": rc}, timeout=10,
        )
        calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
        return result, calls

    return run


def test_confirmed_absence(guard):
    result, calls = guard(b"", PREFIX + MISSING)
    assert calls == [GET]
    assert result.returncode == 0 and b"confirmed :latest is absent" in result.stdout


@pytest.mark.parametrize("error", [
    "denied [http 403]", "timeout", PREFIX + "not JSON",
    PREFIX + MISSING.replace("MANIFEST_UNKNOWN", "DENIED"),
    PREFIX + MISSING.replace('"code":', '"code":"DENIED","code":'),
])
def test_read_failure_is_not_absence(guard, error):
    result, calls = guard(b"", error)
    assert calls == [GET]
    assert result.returncode != 0 and b"::error::" in result.stderr


@pytest.mark.parametrize("rc,digest,expected", [
    (RC, LATEST, b"differs from :latest"),
    (LATEST, LATEST, b"already matches"),
    (RC, RC, b"Cannot confirm"),
])
def test_present_tag_requires_stable_distinct_digest(guard, rc, digest, expected):
    result, calls = guard(rc=rc, digest=digest)
    assert calls == [GET, DIGEST]
    assert expected in result.stdout + result.stderr
    assert (result.returncode == 0) == (rc == RC and digest == LATEST)
