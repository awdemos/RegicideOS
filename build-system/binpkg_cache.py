from collections.abc import Awaitable, Callable
from pathlib import Path

import dagger

import performance

_CACHE_MOUNT = "/cache/binpkgs-export"
_MANIFEST_PATH = "/tmp/regicide-binpkgs.manifest"
_ARCHIVE_PATH = "/tmp/regicide-binpkgs.tar"
_MANIFEST_COMMAND = (
    f"cd {_CACHE_MOUNT} && "
    "find . -type f ! -name .regicide-cache-manifest "
    "-printf '%P|%s|%T@\\n' | LC_ALL=C sort > "
    f"{_MANIFEST_PATH}"
)

ExportChunks = Callable[
    [dagger.Container, str, Path],
    Awaitable[Path],
]


async def import_binpkg_cache(
    client: dagger.Client,
    container: dagger.Container,
    archive: Path | None,
    cache_volume: dagger.CacheVolume,
) -> dagger.Container:
    if archive is None:
        return container
    performance.validate_binpkg_archive(archive)
    return (
        container.with_mounted_cache("/cache/binpkgs-import", cache_volume)
        .with_file("/tmp/regicide-binpkgs.tar", client.host().file(str(archive)))
        .with_exec([
            "sh",
            "-c",
            "if [ -z \"$(ls -A /cache/binpkgs-import)\" ]; then "
            "tar -C /cache/binpkgs-import -xf /tmp/regicide-binpkgs.tar; fi; "
            "rm -f /tmp/regicide-binpkgs.tar",
        ])
        .without_mount("/cache/binpkgs-import")
    )


async def export_binpkg_cache(
    container: dagger.Container,
    cache_volume: dagger.CacheVolume,
    archive_path: Path,
    manifest_path: Path,
    export_chunks: Callable[..., Awaitable[Path]],
    export_jobs: int,
) -> bool:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_container = (
        container.with_mounted_cache(_CACHE_MOUNT, cache_volume)
        .with_exec(["sh", "-c", _MANIFEST_COMMAND])
        .without_mount(_CACHE_MOUNT)
    )
    new_manifest = manifest_path.with_name(manifest_path.name + ".tmp")
    await manifest_container.file(_MANIFEST_PATH).export(str(new_manifest))
    if not performance.cache_manifest_changed(new_manifest, manifest_path):
        new_manifest.unlink()
        return False

    archive_container = (
        manifest_container.with_mounted_cache(_CACHE_MOUNT, cache_volume)
        .with_exec([
            "sh",
            "-c",
            f"cp {_MANIFEST_PATH} {_CACHE_MOUNT}/.regicide-cache-manifest && "
            f"tar -C {_CACHE_MOUNT} -cf {_ARCHIVE_PATH} .",
        ])
        .without_mount(_CACHE_MOUNT)
    )
    new_archive = archive_path.with_name(archive_path.name + ".tmp")
    await export_chunks(
        archive_container,
        _ARCHIVE_PATH,
        new_archive,
        export_jobs=export_jobs,
    )
    performance.install_cache_archive(
        new_archive,
        new_manifest,
        archive_path,
        manifest_path,
    )
    return True
