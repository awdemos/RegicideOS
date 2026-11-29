import asyncio
import io
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "build-system"))

import binpkg_cache
import performance


def _write_archive(path: Path, name: str, link: tuple[str, str] | None = None) -> None:
    with tarfile.open(path, "w") as archive:
        member = tarfile.TarInfo(name)
        if link is None:
            payload = b"package"
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        else:
            member.type = tarfile.SYMTYPE if link[0] == "sym" else tarfile.LNKTYPE
            member.linkname = link[1]
            archive.addfile(member)


def test_portable_cache_paths_and_valid_archive(tmp_path):
    archive, manifest = performance.portable_cache_paths(tmp_path, "amd64")
    assert archive.name == "regicide-binpkgs-amd64.tar"
    assert manifest.name == "regicide-binpkgs-amd64.manifest"

    _write_archive(archive, "app-admin/example/example-1.0.tbz2")
    performance.validate_binpkg_archive(archive)


@pytest.mark.parametrize("name", ["../escape", "/absolute"])
def test_cache_archive_rejects_escaping_members(tmp_path, name):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, name)
    with pytest.raises(ValueError, match="unsafe"):
        performance.validate_binpkg_archive(archive)


@pytest.mark.parametrize("kind", ["sym", "hard"])
def test_cache_archive_rejects_escaping_links(tmp_path, kind):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, "app-admin/example/link", (kind, "../escape"))
    with pytest.raises(ValueError, match="unsafe"):
        performance.validate_binpkg_archive(archive)


def test_cache_manifest_change_detection(tmp_path):
    previous = tmp_path / "previous.manifest"
    current = tmp_path / "current.manifest"
    previous.write_bytes(b"package|10|1\n")
    current.write_bytes(b"package|10|1\n")
    assert not performance.cache_manifest_changed(current, previous)

    current.write_bytes(b"package|11|2\n")
    assert performance.cache_manifest_changed(current, previous)
    previous.unlink()
    assert performance.cache_manifest_changed(current, previous)


def test_install_cache_archive_replaces_both_files(tmp_path):
    archive = tmp_path / "cache.tar"
    manifest = tmp_path / "cache.manifest"
    new_archive = tmp_path / "new.tar"
    new_manifest = tmp_path / "new.manifest"
    archive.write_bytes(b"old")
    manifest.write_bytes(b"old")
    new_archive.write_bytes(b"new")
    new_manifest.write_bytes(b"new")

    performance.install_cache_archive(new_archive, new_manifest, archive, manifest)

    assert archive.read_bytes() == b"new"
    assert manifest.read_bytes() == b"new"
    assert not new_archive.exists()
    assert not new_manifest.exists()


def test_cache_import_without_archive_is_a_noop():
    container = object()
    result = asyncio.run(
        binpkg_cache.import_binpkg_cache(None, container, None, None)
    )
    assert result is container


def test_cache_import_rejects_unsafe_archive_before_dagger(tmp_path):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, "../escape")
    with pytest.raises(ValueError, match="unsafe"):
        asyncio.run(
            binpkg_cache.import_binpkg_cache(None, None, archive, None)
        )
