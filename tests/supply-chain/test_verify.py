"""Property-based fail-closed tests for the supply-chain verifier.

The verifier must never succeed open and must never leak an unhandled
exception on adversarial input.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, strategies as st, settings, HealthCheck

REPO = Path(__file__).resolve().parents[2]
VERIFY = REPO / "supply-chain" / "verify_release.py"


def _write_artifact(tmp_path: Path, data: bytes) -> Path:
    art = tmp_path / "image.img"
    art.write_bytes(data)
    return art


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_verify(args):
    return subprocess.run(
        [sys.executable, str(VERIFY)] + args,
        capture_output=True, text=True,
    )


@settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    data=st.binary(min_size=0, max_size=4096),
    fuzz=st.text(min_size=0, max_size=500),
    mode=st.sampled_from(["bad-sha", "bad-provenance", "bad-sbom"]),
)
def test_never_succeeds_open_on_garbage(tmp_path, data, fuzz, mode):
    art = _write_artifact(tmp_path, data)
    prov = tmp_path / "prov.json"
    sbom = tmp_path / "sbom.json"
    digest = _sha(data)

    if mode == "bad-sha":
        prov.write_text(json.dumps({
            "_type": "https://in-toto.io/Statement/v0.2",
            "subject": [{"name": "image.img", "digest": {"sha256": digest}}],
            "predicateType": "https://slsa.dev/provenance/v1",
            "predicate": {"buildType": "x", "builder": {"id": "regicide-dagger-pipeline"}, "materials": [{"digest": {"sha256": digest}}]},
        }))
        sbom.write_text(json.dumps({
            "bomFormat": "CycloneDX", "specVersion": "1.5",
            "components": [{"name": "a", "version": "1"}],
        }))
        # wrong expected digest
        result = run_verify([
            "--image", str(art), "--sha256", "0" * 64,
            "--provenance", str(prov), "--sbom", str(sbom),
        ])
    elif mode == "bad-provenance":
        # garbage provenance
        prov.write_text(fuzz)
        sbom.write_text(json.dumps({
            "bomFormat": "CycloneDX", "specVersion": "1.5",
            "components": [{"name": "a", "version": "1"}],
        }))
        result = run_verify([
            "--image", str(art), "--sha256", digest,
            "--provenance", str(prov), "--sbom", str(sbom),
        ])
    else:  # bad-sbom
        prov.write_text(json.dumps({
            "_type": "https://in-toto.io/Statement/v0.2",
            "subject": [{"name": "image.img", "digest": {"sha256": digest}}],
            "predicateType": "https://slsa.dev/provenance/v1",
            "predicate": {"buildType": "x", "builder": {"id": "regicide-dagger-pipeline"}, "materials": [{"digest": {"sha256": digest}}]},
        }))
        sbom.write_text(fuzz)
        result = run_verify([
            "--image", str(art), "--sha256", digest,
            "--provenance", str(prov), "--sbom", str(sbom),
        ])

    # Must exit non-zero and must not print PASS
    assert result.returncode != 0
    assert "PASS" not in result.stdout


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    fuzz_name=st.text(min_size=0, max_size=200),
    missing_version=st.booleans(),
)
def test_garbage_sbom_rejected(tmp_path, fuzz_name, missing_version):
    art = _write_artifact(tmp_path, b"artifact-bytes")
    digest = _sha(b"artifact-bytes")
    sbom = tmp_path / "sbom.json"
    comp = {"name": fuzz_name}
    if not missing_version:
        comp["version"] = "1"
    sbom.write_text(json.dumps({
        "bomFormat": "CycloneDX", "specVersion": "1.5", "components": [comp],
    }))
    prov = tmp_path / "prov.json"
    prov.write_text(json.dumps({
        "_type": "https://in-toto.io/Statement/v0.2",
        "subject": [{"name": "image.img", "digest": {"sha256": digest}}],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {"buildType": "x", "builder": {"id": "regicide-dagger-pipeline"}, "materials": [{"digest": {"sha256": digest}}]},
    }))
    result = run_verify([
        "--image", str(art), "--sha256", digest,
        "--provenance", str(prov), "--sbom", str(sbom),
    ])
    # An empty component name or missing version must fail; a valid 1.5 with valid components may pass.
    if not fuzz_name.strip() or missing_version:
        assert result.returncode != 0
        assert "PASS" not in result.stdout


def test_missing_artifact_fails(tmp_path):
    result = run_verify([
        "--image", str(tmp_path / "nope.img"), "--sha256", "0" * 64,
        "--provenance", str(tmp_path / "p.json"), "--sbom", str(tmp_path / "s.json"),
    ])
    assert result.returncode != 0
    assert "PASS" not in result.stdout


def test_valid_bundle_passes(tmp_path):
    data = b"hello-release"
    art = _write_artifact(tmp_path, data)
    digest = _sha(data)
    prov = tmp_path / "prov.json"
    prov.write_text(json.dumps({
        "_type": "https://in-toto.io/Statement/v0.2",
        "subject": [{"name": "image.img", "digest": {"sha256": digest}}],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildType": "https://regicideos.dev/build-type/catalyst-stage4/v1",
            "builder": {"id": "regicide-dagger-pipeline"},
            "materials": [{"uri": "sha256-file:///image.img", "digest": {"sha256": digest}}],
        },
    }))
    sbom = tmp_path / "sbom.json"
    sbom.write_text(json.dumps({
        "bomFormat": "CycloneDX", "specVersion": "1.5",
        "components": [{"name": "hello", "version": "1"}],
    }))
    result = run_verify([
        "--image", str(art), "--sha256", digest,
        "--provenance", str(prov), "--sbom", str(sbom),
    ])
    assert result.returncode == 0
    assert "PASS" in result.stdout
