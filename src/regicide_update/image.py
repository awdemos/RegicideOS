#!/usr/bin/env python3
"""Helpers for fetching and installing RegicideOS release images."""

import contextlib
import hashlib
import http.client
import os
import posixpath
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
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


@contextlib.contextmanager
def _staged_image(source: Path) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="regicide-image-", dir="/var/tmp") as staging:
        staged = Path(staging) / source.name
        with source.open("rb") as source_file:
            descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as staged_file:
                shutil.copyfileobj(source_file, staged_file, length=1024 * 1024)
                staged_file.flush()
                os.fsync(staged_file.fileno())
        yield staged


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


def _validate_archive_member(
    member: tarfile.TarInfo,
    destination: Path,
    archive_symlinks: set[str],
    archive_members: set[str],
    excluded_names: set[str],
) -> None:
    member_path = PurePosixPath(member.name)
    if member_path.is_absolute():
        raise tarfile.AbsolutePathError(member)
    if ".." in member_path.parts:
        raise tarfile.OutsideDestinationError(member, str(destination / member_path))
    if member_path.parts and member_path.parts[0] in excluded_names:
        raise tarfile.OutsideDestinationError(member, str(destination / member_path))
    if not (member.isreg() or member.isdir() or member.issym() or member.islnk()):
        raise tarfile.SpecialFileError(member)

    for parent in member_path.parents:
        if parent == PurePosixPath("."):
            continue
        if str(parent) in archive_symlinks or (destination / parent).is_symlink():
            raise tarfile.OutsideDestinationError(member, str(destination / parent))

    target = (destination / member_path.parent).resolve() / member_path.name
    try:
        relative_target = target.relative_to(destination)
    except ValueError as e:
        raise tarfile.OutsideDestinationError(member, str(target)) from e
    if relative_target.parts and relative_target.parts[0] in excluded_names:
        raise tarfile.OutsideDestinationError(member, str(target))

    if member.islnk() or member.issym():
        link_path = PurePosixPath(member.linkname)
        if member.islnk() and ".." in link_path.parts:
            raise tarfile.LinkOutsideDestinationError(member, member.linkname)
        base = destination / member_path.parent if member.issym() else destination
        if link_path.is_absolute():
            base = destination
            link_path = link_path.relative_to(link_path.anchor)
        target = Path(posixpath.normpath(base / link_path))
        try:
            relative_target = target.relative_to(destination)
        except ValueError as e:
            raise tarfile.LinkOutsideDestinationError(member, str(target)) from e
        if relative_target.parts and relative_target.parts[0] in excluded_names:
            raise tarfile.LinkOutsideDestinationError(member, str(target))
        if member.islnk():
            archive_target = PurePosixPath(posixpath.normpath(link_path))
            target_paths = (archive_target, *archive_target.parents)
            for target_path in target_paths:
                if target_path == PurePosixPath("."):
                    continue
                if str(target_path) in archive_symlinks:
                    raise tarfile.LinkOutsideDestinationError(member, str(target))
            if str(archive_target) not in archive_members:
                for target_path in target_paths:
                    if target_path == PurePosixPath("."):
                        continue
                    if (destination / target_path).is_symlink():
                        raise tarfile.LinkOutsideDestinationError(member, str(target))


class _HandoffError(OSError):
    def __init__(self, message: str, rollback_complete: bool):
        super().__init__(message)
        self.rollback_complete = rollback_complete


def _restore_root_metadata(roots_path: Path, metadata: os.stat_result) -> None:
    os.chown(roots_path, metadata.st_uid, metadata.st_gid)
    os.chmod(roots_path, metadata.st_mode & 0o7777)
    os.utime(roots_path, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))


def _handoff_staged_entries(
    staging_path: Path, backup_path: Path, roots_path: Path, metadata: os.stat_result
) -> None:
    container_names = {staging_path.name, backup_path.name}
    with os.scandir(roots_path) as entries:
        original_names = [entry.name for entry in entries if entry.name not in container_names]
    with os.scandir(staging_path) as entries:
        staged_names = [entry.name for entry in entries]
    moved_originals: list[str] = []
    installed: list[str] = []
    try:
        for name in original_names:
            os.rename(roots_path / name, backup_path / name)
            moved_originals.append(name)
        for name in staged_names:
            os.rename(staging_path / name, roots_path / name)
            installed.append(name)
        _restore_root_metadata(roots_path, metadata)
    except OSError as primary_error:
        rollback_errors: list[str] = []
        for name in reversed(installed):
            installed_path = roots_path / name
            try:
                if not os.path.lexists(installed_path):
                    continue
                if installed_path.is_dir() and not installed_path.is_symlink():
                    shutil.rmtree(installed_path)
                else:
                    installed_path.unlink()
            except OSError as e:
                rollback_errors.append(f"remove {installed_path}: {e}")
        for name in reversed(moved_originals):
            try:
                os.rename(backup_path / name, roots_path / name)
            except OSError as e:
                rollback_errors.append(f"restore {name}: {e}")
        try:
            _restore_root_metadata(roots_path, metadata)
        except OSError as e:
            rollback_errors.append(f"restore root metadata: {e}")
        message = str(primary_error)
        rollback_complete = not rollback_errors
        if rollback_errors:
            message += "; rollback errors: " + "; ".join(rollback_errors)
            message += f"; recovery backup retained at {backup_path}"
        raise _HandoffError(message, rollback_complete) from primary_error


def install_tarball(image: Path, roots_mount: str, reseed: bool = True) -> None:
    roots_path = validation.safe_path(roots_mount, must_be_absolute=True)
    if not rc.is_btrfs(str(roots_path)):
        rc.die(f"{roots_path} is not a btrfs filesystem")
    root_metadata = roots_path.stat()
    rc.info(f"Extracting {image} into {roots_path}")
    try:
        # Internal containers keep every rename within the destination Btrfs subvolume.
        with tempfile.TemporaryDirectory(
            prefix=".regicide-image-", dir=roots_path
        ) as staging:
            staging_path = Path(staging)
            backup_path = Path(
                tempfile.mkdtemp(prefix=".regicide-backup-", dir=roots_path)
            )
            container_names = {staging_path.name, backup_path.name}
            try:
                with tarfile.open(image, mode="r:*") as archive:
                    members = archive.getmembers()
                    archive_symlinks = set()
                    archive_non_symlinks = set()
                    for member in members:
                        member_name = str(PurePosixPath(member.name))
                        if member.issym():
                            if member_name in archive_symlinks:
                                raise tarfile.TarError(
                                    f"Duplicate archive symlink path: {member_name}"
                                )
                            archive_symlinks.add(member_name)
                        else:
                            archive_non_symlinks.add(member_name)
                    conflicting_paths = archive_symlinks & archive_non_symlinks
                    if conflicting_paths:
                        raise tarfile.TarError(
                            "Archive symlink path conflicts with another member: "
                            f"{min(conflicting_paths)}"
                        )
                    archive_members = archive_symlinks | archive_non_symlinks
                    for member in members:
                        _validate_archive_member(
                            member,
                            roots_path,
                            archive_symlinks,
                            archive_members,
                            container_names,
                        )
                        if member.islnk():
                            link_path = PurePosixPath(member.linkname)
                            if link_path.is_absolute():
                                member.linkname = str(
                                    link_path.relative_to(link_path.anchor)
                                )

                    def containment_filter(member: tarfile.TarInfo, dest_path: str):
                        destination = Path(dest_path).resolve()
                        _validate_archive_member(
                            member,
                            destination,
                            archive_symlinks,
                            archive_members,
                            container_names,
                        )
                        return member

                    archive.extractall(
                        staging_path, numeric_owner=True, filter=containment_filter
                    )
                _handoff_staged_entries(
                    staging_path, backup_path, roots_path, root_metadata
                )
            except _HandoffError as e:
                if e.rollback_complete:
                    shutil.rmtree(backup_path)
                raise
            except (tarfile.TarError, OSError):
                shutil.rmtree(backup_path)
                raise
            else:
                shutil.rmtree(backup_path)
    except (tarfile.TarError, OSError) as e:
        message = str(e)
        try:
            _restore_root_metadata(roots_path, root_metadata)
        except OSError as cleanup_error:
            message += f"; failed to restore root metadata after cleanup: {cleanup_error}"
        rc.die(f"Failed to extract {image} safely: {message}")
    try:
        _restore_root_metadata(roots_path, root_metadata)
    except OSError as e:
        rc.die(f"Failed to restore {roots_path} metadata after installation: {e}")
    if reseed:
        seed_script = os.path.join(
            str(roots_path), "usr", "lib", "regicide-update", "seed-overlays.sh"
        )
        if os.path.isfile(seed_script):
            rc.execute("bash", [seed_script, str(roots_path), "/overlay"])
    rc.info("Tarball install complete.")
