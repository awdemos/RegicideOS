#!/usr/bin/env python3
"""Helpers for fetching and installing RegicideOS release images."""

import hashlib
import http.client
import os
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from regicide_update import common as rc
from regicide_update import validation


CACHE_DIR = Path("/var/cache/regicide-image")


def ensure_cache() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _download(url: str, dest: Path, timeout: float = 300) -> None:
    temporary: Path | None = None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=timeout) as response:
            content_length = response.headers.get("Content-Length")
            expected_length: int | None = None
            if content_length is not None:
                try:
                    expected_length = int(content_length)
                except (TypeError, ValueError) as e:
                    raise OSError(f"Invalid Content-Length header: {content_length!r}") from e
                if expected_length < 0:
                    raise OSError(f"Invalid Content-Length header: {content_length!r}")
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{dest.name}.", suffix=".tmp",
                dir=dest.parent, delete=False,
            ) as out:
                temporary = Path(out.name)
                bytes_read = 0
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                    bytes_read += len(chunk)
                if expected_length is not None and bytes_read != expected_length:
                    raise OSError(
                        f"Content-Length mismatch: expected {expected_length} bytes, "
                        f"received {bytes_read}"
                    )
                out.flush()
                os.fsync(out.fileno())
        os.replace(temporary, dest)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        message = f"Failed to download {url}: {e}"
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup_error:
                message += f"; failed to remove temporary file {temporary}: {cleanup_error}"
        rc.die(message)


def fetch(url: str) -> Path:
    ensure_cache()
    validated = validation.safe_url(url)
    name = os.path.basename(validated)
    if not name:
        rc.die(f"Cannot determine filename from URL: {validated}")
    dest = CACHE_DIR / name
    rc.info(f"Downloading {validated} ...")
    _download(validated, dest, timeout=300)
    return dest


def verify_checksum(image: Path, checksum_url: str | None) -> bool:
    if checksum_url is None:
        rc.warn("No checksum URL provided; skipping verification.")
        return True
    validated_url = validation.safe_url(checksum_url)
    sum_file = CACHE_DIR / f"checksums-{image.name}.sha256"
    rc.info(f"Downloading checksums from {validated_url} ...")
    _download(validated_url, sum_file, timeout=60)
    expected: str | None = None
    with open(sum_file) as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) == 2 and parts[1] == image.name:
                expected = parts[0]
    if not expected:
        rc.die(f"No checksum found for {image.name}")
    expected = expected.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        rc.die(f"Invalid SHA256 digest for {image.name}")
    hasher = hashlib.sha256()
    with open(image, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    if hasher.hexdigest() != expected:
        rc.die(f"Checksum mismatch for {image.name}")
    rc.info("Checksum verified.")
    return True


def verify_sha256(image: Path, expected: str) -> bool:
    """Verify a local image against an expected SHA256 hex digest."""
    normalized = expected.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", normalized) is None:
        rc.die(f"Invalid SHA256 digest for {image.name}")
    hasher = hashlib.sha256()
    with open(image, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    if hasher.hexdigest().lower() != normalized:
        rc.die(f"SHA256 mismatch for {image.name}")
    rc.info("SHA256 verified.")
    return True


def install_tarball(image: Path, roots_mount: str, reseed: bool = True) -> None:
    roots_path = validation.safe_path(roots_mount, must_be_absolute=True)
    if not rc.is_btrfs(str(roots_path)):
        rc.die(f"{roots_path} is not a btrfs filesystem")
    rc.info(f"Extracting {image} into {roots_path}")
    flags = ["-x", "-p", "-J", "-f"] if str(image).endswith(".xz") else ["-x", "-p", "-f"]
    rc.execute("tar", ["-C", str(roots_path), *flags, str(image)])
    if reseed:
        seed_script = os.path.join(
            str(roots_path), "usr", "lib", "regicide-update", "seed-overlays.sh"
        )
        if os.path.isfile(seed_script):
            rc.execute("bash", [seed_script, str(roots_path), "/overlay"])
    rc.info("Tarball install complete.")
