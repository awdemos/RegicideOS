#!/usr/bin/env python3
"""Build an in-toto Statement wrapping an SLSA v1-style provenance predicate.

This is provenance *authored by our own pipeline* (SLSA-style), not hosted
SLSA provenance. It is intentionally minimal and self-contained.

Usage:
    python3 supply-chain/provenance.py --image <path> --arch amd64 \
        --output provenance.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


def build_statement(image_path: Path, arch: str, build_command: str) -> dict:
    image_path = Path(image_path)
    digest = sha256_file(image_path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    predicate = {
        "buildType": "https://regicideos.dev/build-type/catalyst-stage4/v1",
        "builder": {"id": "regicide-dagger-pipeline"},
        "buildConfig": {
            "arch": arch,
            "buildCommand": build_command,
            "gitCommit": git_commit(),
            "timestamp": now,
        },
        "metadata": {
            "invocationId": f"regicide-{now.replace(':', '').replace('-', '')}",
        },
        "materials": [
            {
                "uri": f"sha256-file:///{image_path}",
                "digest": {"sha256": digest},
            }
        ],
        "runDetails": {
            "builder": {"id": "regicide-dagger-pipeline"},
        },
    }
    statement = {
        "_type": "https://in-toto.io/Statement/v0.2",
        "subject": [{"name": image_path.name, "digest": {"sha256": digest}}],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": predicate,
        "signatures": [],
    }
    return statement


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build in-toto Statement (SLSA v1-style) for a release artifact")
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--arch", default="amd64")
    ap.add_argument("--build-command", default="dagger run python build-system/dagger_pipeline.py --plain")
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args(argv)

    if not args.image.is_file():
        print(f"ERROR: image not found: {args.image}", file=sys.stderr)
        return 2

    stmt = build_statement(args.image, args.arch, args.build_command)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(stmt, indent=2) + "\n")
    print(f"Wrote in-toto/SLSA provenance for {args.image.name} (sha256={stmt['subject'][0]['digest']['sha256'][:16]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
