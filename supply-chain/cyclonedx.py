#!/usr/bin/env python3
"""Generate a CycloneDX 1.5 JSON SBOM from a Portage package database.

Usage:
    python3 supply-chain/cyclonedx.py --pkgdb <path-to-/var/db/pkg> \
        --name RegicideOS-stage4-amd64-systemd-cosmic --version 0.0.2 \
        --output cyclonedx.json

Reads the Portage DB (category/name-version dirs) like the existing
stage7-sbom script does, and writes a CycloneDX 1.5 document. Metadata-level:
no file enumeration, so the output is not a per-file inventory.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CYCLONEDX_VERSION = "1.5"


def split_name_version(name_version: str) -> tuple[str, str]:
    m = re.match(r"^(.*)-([0-9].*)$", name_version)
    if m:
        return m.group(1), m.group(2)
    return name_version, ""


def iter_packages(pkgdb: Path):
    entries = []
    for category_dir in sorted(pkgdb.iterdir()):
        if not category_dir.is_dir():
            continue
        for pkg_dir in sorted(category_dir.iterdir()):
            if not pkg_dir.is_dir():
                continue
            name_version = pkg_dir.name
            name, version = split_name_version(name_version)
            entries.append({"category": category_dir.name, "name": name, "version": version, "dir": name_version})
    return entries


def build_document(pkgdb: Path, name: str, version: str, timestamp: str | None = None) -> dict:
    stamp = timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    packages = []
    for i, e in enumerate(iter_packages(pkgdb)):
        purl = f"pkg:ebuild/{e['category']}/{e['name']}@{e['version']}"
        packages.append({
            "type": "library",
            "bom-ref": f"pkg-{i:05d}",
            "name": e["name"],
            "version": e["version"],
            "purl": purl,
            "properties": [
                {"name": "regicide:category", "value": e["category"]},
                {"name": "regicide:portage-dir", "value": e["dir"]},
            ],
        })
    return {
        "bomFormat": "CycloneDX",
        "specVersion": CYCLONEDX_VERSION,
        "serialNumber": "urn:uuid:00000000-0000-0000-0000-000000000000",
        "version": 1,
        "metadata": {
            "timestamp": stamp,
            "tools": [{"vendor": "RegicideOS", "name": "supply-chain/cyclonedx.py", "version": "0.1.0"}],
            "component": {
                "type": "operating-system",
                "bom-ref": "root",
                "name": name,
                "version": version,
            },
        },
        "components": packages,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate CycloneDX 1.5 JSON from a Portage package DB")
    ap.add_argument("--pkgdb", required=True, type=Path)
    ap.add_argument("--name", default="RegicideOS")
    ap.add_argument("--version", default="0.0.0")
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--fixed-timestamp", default=None, help="Override timestamp for reproducible output")
    args = ap.parse_args(argv)

    if not args.pkgdb.is_dir():
        print(f"ERROR: pkgdb not found: {args.pkgdb}", file=sys.stderr)
        return 2

    doc = build_document(args.pkgdb, args.name, args.version, args.fixed_timestamp)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, indent=2, sort_keys=False) + "\n")
    print(f"Wrote CycloneDX 1.5 SBOM ({len(doc['components'])} packages) to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
