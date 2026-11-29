import json
import os
import tarfile
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


def _positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True)
class PerformanceProfile:
    build_jobs: int
    export_jobs: int

    @classmethod
    def from_environment(cls) -> "PerformanceProfile":
        build_jobs = _positive_int_env(
            "REGICIDE_BUILD_JOBS", max(1, (os.cpu_count() or 2) - 1)
        )
        export_jobs = _positive_int_env(
            "REGICIDE_EXPORT_JOBS", min(4, build_jobs)
        )
        if export_jobs > 4:
            raise ValueError("REGICIDE_EXPORT_JOBS must be between 1 and 4")
        return cls(build_jobs=build_jobs, export_jobs=export_jobs)


def tar_compression_environment(profile: PerformanceProfile) -> dict[str, str]:
    return {"XZ_OPT": f"-T{profile.build_jobs} -1"}


def squashfs_arguments(
    profile: PerformanceProfile,
    compression_level: int | None = None,
    processors: int | None = None,
) -> list[str]:
    return [
        "-comp",
        "zstd",
        "-Xcompression-level",
        str(compression_level if compression_level is not None else 1),
        "-processors",
        str(processors if processors is not None else profile.build_jobs),
    ]


def portable_cache_paths(output_dir: Path, arch: str) -> tuple[Path, Path]:
    stem = f"regicide-binpkgs-{arch}"
    return output_dir / f"{stem}.tar", output_dir / f"{stem}.manifest"


def _unsafe_archive_path(path: str) -> bool:
    member_path = PurePosixPath(path)
    return member_path.is_absolute() or ".." in member_path.parts


def validate_binpkg_archive(path: Path) -> None:
    with tarfile.open(path, mode="r:") as archive:
        for member in archive:
            if _unsafe_archive_path(member.name):
                raise ValueError(f"unsafe archive member: {member.name}")
            if member.issym() or member.islnk():
                if _unsafe_archive_path(member.linkname):
                    raise ValueError(f"unsafe archive link: {member.name} -> {member.linkname}")


def cache_manifest_changed(current: Path, previous: Path) -> bool:
    if not previous.exists():
        return True
    return current.read_bytes() != previous.read_bytes()


def install_cache_archive(
    new_archive: Path,
    new_manifest: Path,
    archive: Path,
    manifest: Path,
) -> None:
    archive.parent.mkdir(parents=True, exist_ok=True)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    new_archive.replace(archive)
    new_manifest.replace(manifest)


class BuildMetrics:
    def __init__(self, profile: PerformanceProfile, output_path: Path):
        self.profile = profile
        self.output_path = output_path
        self.started = time.monotonic()
        self.stages: dict[str, float] = {}
        self.artifacts: dict[str, int] = {}

    @contextmanager
    def stage(self, name: str):
        started = time.monotonic()
        try:
            yield
        finally:
            self.stages[name] = round(time.monotonic() - started, 3)

    def record_artifact(self, name: str, path: Path) -> None:
        self.artifacts[name] = path.stat().st_size

    def write(self) -> None:
        payload = {
            "build_jobs": self.profile.build_jobs,
            "export_jobs": self.profile.export_jobs,
            "stages_seconds": self.stages,
            "total_seconds": round(time.monotonic() - self.started, 3),
            "artifacts_bytes": self.artifacts,
        }
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.output_path.parent,
                prefix=f".{self.output_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(payload, stream, indent=2, sort_keys=True)
                stream.write("\n")
            temporary.replace(self.output_path)
        except BaseException:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise
