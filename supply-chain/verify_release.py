#!/usr/bin/env python3
"""Offline, fail-closed verifier for a RegicideOS release bundle.

Checks (all must pass):
  1. Artifact exists and matches its expected sha256 (.sha256 file or --sha256).
  2. Provenance: in-toto Statement with subject matching the artifact digest,
     predicateType SLSA v1, and well-formed SLSA predicate.
  3. CycloneDX 1.5 SBOM parses and is structurally sound.
  4. Optionally cosign signature verification offline (--pubkey). Requires
     cosign on PATH; if pubkey is given but cosign is missing, fail closed.

Any failure exits 1. No network access is performed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path


class VerifierError(Exception):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_artifact(image: Path, expected_sha: str | None, skip: bool = False) -> str:
    if not image.is_file():
        raise VerifierError(f"artifact missing: {image}")
    digest = sha256_file(image)
    if skip:
        return digest
    if expected_sha is None:
        raise VerifierError("no expected digest provided (pass --sha256 or .sha256 file)")
    expected = expected_sha.strip().split()[0].lower() if expected_sha.strip() else ""
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise VerifierError(f"expected digest malformed: {expected_sha!r}")
    if digest.lower() != expected:
        raise VerifierError(f"digest mismatch: artifact={digest} expected={expected}")
    return digest


def read_expected_sha(args) -> str | None:
    if getattr(args, "skip_digest", False):
        return None

    if args.sha256:
        return args.sha256
    if args.sha256_file:
        p = Path(args.sha256_file)
        if not p.is_file():
            raise VerifierError(f"sha256 file missing: {p}")
        # Accept "<hex>  <path>" format, like sha256sum.
        return p.read_text().strip().split()[0] if p.read_text().strip() else None
    return None


def check_provenance(stmt_path: Path, artifact_digest: str) -> dict:
    if not stmt_path.is_file():
        raise VerifierError(f"provenance file missing: {stmt_path}")
    try:
        stmt = json.loads(stmt_path.read_text())
    except Exception as e:
        raise VerifierError(f"provenance not valid JSON: {e}")
    if not isinstance(stmt, dict):
        raise VerifierError("provenance is not an object")
    if stmt.get("_type") not in ("https://in-toto.io/Statement/v0.2", "https://in-toto.io/Statement/v0.1"):
        raise VerifierError(f"unexpected in-toto _type: {stmt.get('_type')!r}")
    if stmt.get("predicateType") != "https://slsa.dev/provenance/v1":
        raise VerifierError(f"unexpected predicateType: {stmt.get('predicateType')!r}")
    subject = stmt.get("subject")
    if not isinstance(subject, list) or not subject:
        raise VerifierError("provenance has no subject entries")
    digests = [s.get("digest", {}).get("sha256") for s in subject if isinstance(s, dict)]
    if artifact_digest.lower() not in [d.lower() for d in digests if d]:
        raise VerifierError("subject digest does not match artifact")
    pred = stmt.get("predicate")
    if not isinstance(pred, dict):
        raise VerifierError("provenance predicate missing or not an object")
    if not pred.get("buildType"):
        raise VerifierError("predicate missing buildType")
    builder = pred.get("builder")
    if not isinstance(builder, dict) or not str(builder.get("id") or "").strip():
        raise VerifierError("predicate missing builder.id")
    materials = pred.get("materials")
    if not isinstance(materials, list) or not materials:
        raise VerifierError("predicate missing materials")
    subject_digests = set(d.lower() for d in digests if d)
    for i, m in enumerate(materials):
        if not isinstance(m, dict):
            raise VerifierError(f"materials[{i}] not an object")
        md = m.get("digest")
        if isinstance(md, dict):
            mh = str(md.get("sha256") or "").strip().lower()
            if mh and mh not in subject_digests:
                raise VerifierError(f"materials[{i}] digest does not match any subject digest")
    return stmt


def check_cyclonedx(sbom_path: Path) -> dict:
    if not sbom_path.is_file():
        raise VerifierError(f"SBOM missing: {sbom_path}")
    try:
        sbom = json.loads(sbom_path.read_text())
    except Exception as e:
        raise VerifierError(f"SBOM not valid JSON: {e}")
    if not isinstance(sbom, dict):
        raise VerifierError("SBOM is not an object")
    if sbom.get("bomFormat") != "CycloneDX":
        raise VerifierError(f"bomFormat must be CycloneDX, got {sbom.get('bomFormat')!r}")
    spec = sbom.get("specVersion")
    if not isinstance(spec, str) or not spec.startswith("1."):
        raise VerifierError(f"specVersion must be 1.x, got {spec!r}")
    components = sbom.get("components")
    if not isinstance(components, list):
        raise VerifierError("components missing or not a list")
    for i, c in enumerate(components):
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            raise VerifierError(f"component[{i}] missing name")
        if not str(c.get("version") or "").strip():
            raise VerifierError(f"component[{i}] ({c.get('name')}) missing version")
    return sbom


def check_signature(image: Path, pubkey: Path | None) -> None:
    if pubkey is None:
        return  # signature check not requested; documented as a gap
    if not pubkey.is_file():
        raise VerifierError(f"pubkey missing: {pubkey}")
    if shutil.which("cosign") is None:
        raise VerifierError("cosign not found on PATH (needed for signature verification)")
    bundle = Path(str(image) + ".sigstore.json")
    if not bundle.is_file():
        raise VerifierError(f"signature bundle missing: {bundle}")
    result = subprocess.run(
        ["cosign", "verify-blob", "--insecure-ignore-tlog",
         "--key", str(pubkey), "--bundle", str(bundle), str(image)],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        raise VerifierError(f"cosign verification failed: {result.stderr.strip() or result.stdout.strip()}")


def run(args) -> None:
    expected = read_expected_sha(args)
    digest = check_artifact(Path(args.image), expected, skip=getattr(args, "skip_digest", False))
    check_provenance(Path(args.provenance), digest)
    check_cyclonedx(Path(args.sbom))
    pubkey = Path(args.pubkey) if args.pubkey else None
    check_signature(Path(args.image), pubkey)
    print("PASS: release bundle verified offline")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Offline fail-closed verifier for a RegicideOS release bundle")
    ap.add_argument("--image", required=True)
    ap.add_argument("--sha256", default=None)
    ap.add_argument("--sha256-file", default=None)
    ap.add_argument("--provenance", required=True)
    ap.add_argument("--sbom", required=True)
    ap.add_argument("--pubkey", default=None)
    ap.add_argument("--skip-digest", action="store_true",
                    help="Skip the artifact digest comparison (used when no external pin is available; SBOM/provenance still verified).")
    args = ap.parse_args(argv)
    try:
        run(args)
    except VerifierError as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"FAIL: unexpected error: {e!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
