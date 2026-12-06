"""Unit tests for the CycloneDX generator and provenance builder."""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CYCLONEDX = REPO / "supply-chain" / "cyclonedx.py"
PROVENANCE = REPO / "supply-chain" / "provenance.py"


def test_cyclonedx_from_portage_db(tmp_path):
    pkgdb = tmp_path / "pkg"
    (pkgdb / "app-misc" / "hello-2.1").mkdir(parents=True)
    (pkgdb / "sys-fs" / "squashfs-tools-1.5.0-r1").mkdir(parents=True)
    out = tmp_path / "sbom.json"
    result = subprocess.run(
        [sys.executable, str(CYCLONEDX), "--pkgdb", str(pkgdb),
         "--name", "RegicideOS", "--version", "0.0.2",
         "--output", str(out), "--fixed-timestamp", "2026-12-05T00:00:00Z"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    doc = json.loads(out.read_text())
    assert doc["bomFormat"] == "CycloneDX"
    assert doc["specVersion"] == "1.5"
    assert doc["metadata"]["timestamp"] == "2026-12-05T00:00:00Z"
    names = {c["name"] for c in doc["components"]}
    assert names == {"hello", "squashfs-tools"}
    hello = next(c for c in doc["components"] if c["name"] == "hello")
    assert hello["version"] == "2.1"
    assert hello["purl"] == "pkg:ebuild/app-misc/hello@2.1"


def test_cyclonedx_missing_pkgdb(tmp_path):
    result = subprocess.run(
        [sys.executable, str(CYCLONEDX), "--pkgdb", str(tmp_path / "nope"),
         "--output", str(tmp_path / "o.json")],
        capture_output=True, text=True,
    )
    assert result.returncode == 2


def test_provenance_builder(tmp_path):
    img = tmp_path / "image.img"
    img.write_bytes(b"fake-image")
    out = tmp_path / "prov.json"
    result = subprocess.run(
        [sys.executable, str(PROVENANCE), "--image", str(img), "--arch", "amd64",
         "--output", str(out)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    stmt = json.loads(out.read_text())
    assert stmt["_type"] == "https://in-toto.io/Statement/v0.2"
    assert stmt["predicateType"] == "https://slsa.dev/provenance/v1"
    assert "sha256" in stmt["subject"][0]["digest"]
    assert len(stmt["subject"][0]["digest"]["sha256"]) == 64
    assert stmt["predicate"]["metadata"]["invocationId"]


def test_provenance_missing_image(tmp_path):
    result = subprocess.run(
        [sys.executable, str(PROVENANCE), "--image", str(tmp_path / "nope"),
         "--output", str(tmp_path / "p.json")],
        capture_output=True, text=True,
    )
    assert result.returncode == 2
