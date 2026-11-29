import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "build-system"))

import performance


def test_speed_first_defaults_leave_one_cpu_idle():
    with mock.patch.dict(os.environ, {}, clear=True), mock.patch("os.cpu_count", return_value=16):
        profile = performance.PerformanceProfile.from_environment()

    assert profile.build_jobs == 15
    assert profile.export_jobs == 4
    assert performance.tar_compression_environment(profile) == {"XZ_OPT": "-T15 -1"}
    assert performance.squashfs_arguments(profile) == [
        "-comp", "zstd", "-Xcompression-level", "1", "-processors", "15",
    ]


def test_single_cpu_and_overrides():
    with mock.patch.dict(
        os.environ,
        {"REGICIDE_BUILD_JOBS": "3", "REGICIDE_EXPORT_JOBS": "2"},
        clear=True,
    ):
        profile = performance.PerformanceProfile.from_environment()
    assert (profile.build_jobs, profile.export_jobs) == (3, 2)

    with mock.patch.dict(os.environ, {}, clear=True), mock.patch("os.cpu_count", return_value=1):
        profile = performance.PerformanceProfile.from_environment()
    assert profile.build_jobs == 1
    assert profile.export_jobs == 1


@pytest.mark.parametrize("name", ["REGICIDE_BUILD_JOBS", "REGICIDE_EXPORT_JOBS"])
@pytest.mark.parametrize("value", ["0", "-1", "invalid"])
def test_worker_overrides_must_be_positive_integers(name, value):
    with mock.patch.dict(os.environ, {name: value}, clear=True):
        with pytest.raises(ValueError, match="positive integer"):
            performance.PerformanceProfile.from_environment()


def test_export_workers_are_capped():
    with mock.patch.dict(os.environ, {"REGICIDE_EXPORT_JOBS": "5"}, clear=True):
        with pytest.raises(ValueError, match="between 1 and 4"):
            performance.PerformanceProfile.from_environment()


def test_metrics_have_no_host_paths(tmp_path):
    artifact = tmp_path / "image.img"
    artifact.write_bytes(b"1234")
    metrics = performance.BuildMetrics(
        performance.PerformanceProfile(3, 2), tmp_path / "metrics.json"
    )
    with metrics.stage("squashfs"):
        pass
    metrics.record_artifact("squashfs", artifact)
    metrics.write()

    payload = json.loads((tmp_path / "metrics.json").read_text())
    assert payload["build_jobs"] == 3
    assert payload["export_jobs"] == 2
    assert payload["artifacts_bytes"] == {"squashfs": 4}
    assert payload["stages_seconds"]["squashfs"] >= 0
    assert payload["total_seconds"] >= 0
    assert str(tmp_path) not in json.dumps(payload)
