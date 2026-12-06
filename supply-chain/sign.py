#!/usr/bin/env python3
"""Sign a release artifact with cosign (offline key mode).

Usage:
    python3 supply-chain/sign.py --image <path> --key <cosign.key> \
        [--pub-key <cosign.pub>]

Requires cosign on PATH and a cosign.key (and optional cosign.pub). Never
signs without --key; keyless/Sigstore mode is deliberately out of scope for
the offline/fail-closed flex.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sign a release artifact with cosign (offline key mode)")
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--key", required=True, type=Path)
    ap.add_argument("--pub-key", default=None, type=Path)
    args = ap.parse_args(argv)

    if shutil.which("cosign") is None:
        print("ERROR: cosign not found on PATH", file=sys.stderr)
        return 2
    if not args.image.is_file():
        print(f"ERROR: image missing: {args.image}", file=sys.stderr)
        return 2
    if not args.key.is_file():
        print(f"ERROR: key missing: {args.key}", file=sys.stderr)
        return 2

    signing_config = args.image.parent / "signing-config.json"
    if not signing_config.is_file():
        # No tlog services: fail closed offline, do NOT fall back to the network.
        signing_config = Path(__file__).resolve().parent / "signing-config.json"

    result = subprocess.run(
        ["cosign", "sign-blob", "--yes", "--key", str(args.key),
         "--signing-config", str(signing_config),
         "--bundle", f"{args.image}.sigstore.json", str(args.image)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"ERROR: cosign sign-blob failed: {result.stderr.strip() or result.stdout.strip()}", file=sys.stderr)
        return 1

    if args.pub_key is None:
        print("ERROR: pass --pub-key to derive the public key for offline verification", file=sys.stderr)
        return 2
    result = subprocess.run(
        ["cosign", "public-key", "--key", str(args.key)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"ERROR: cosign public-key failed: {result.stderr.strip()}", file=sys.stderr)
        return 1
    args.pub_key.write_text(result.stdout)
    print(f"Signed {args.image} (bundle={args.image}.sigstore.json, pubkey={args.pub_key})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
