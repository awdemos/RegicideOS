# Speed-First Build Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every RegicideOS Dagger build use the nine speed optimizations by default, defer the remaining heavy Flatpaks, and prove the result with tests and a full from-source rebuild.

**Architecture:** A shared performance module owns worker defaults, compression arguments, cache paths, and metrics. The existing stage and Dagger boundaries remain intact, while direct-rootfs and tarball code paths share explicit fallbacks. Implementation occurs in an isolated worktree and uses focused failing tests before each change.

**Tech Stack:** Python 3.12+, Dagger Python SDK, Bash, Gentoo Portage, xz, SquashFS zstd, pytest.

---

## File Map

- Create `build-system/performance.py`: workers, compression, cache validation, metrics.
- Create `build-system/binpkg_cache.py`: portable-cache import/export orchestration.
- Create `build-system/catalyst/stages/stage7-check.sh`: shared verification extraction.
- Modify `build-system/dagger_pipeline.py`: allowlisted source, parallel exports, cache integration, direct rootfs, metrics.
- Modify `build-system/catalyst/stages/{common,stage1-setup,stage2-sync,stage3-base-a,stage3-base-b,stage3-base-c,stage3-base-d,stage3-base-e,stage3-base-f,stage4-cosmic-a,stage4-cosmic-b,stage5-regicide,stage6-finalize,stage7-sbom,stage7-verify}.sh`.
- Modify `build-system/catalyst/build.sh`: speed-first local compression defaults.
- Create `tests/iso/unit/test_performance.py` and `tests/iso/unit/test_speed_pipeline.py`.
- Modify `tests/iso/unit/test_dagger_pipeline_export.py`: concurrency and regression coverage.
- Modify `build-system/README.md`, `build-system/catalyst/AGENTS.md`, `AGENTS.md`, and `Handbook.md` for new defaults and Flatpak behavior.

### Task 1: Performance Primitives

- [ ] **Step 1: Write failing performance tests**

Create `tests/iso/unit/test_performance.py` with tests equivalent to:

```python
import json, os, sys
from pathlib import Path
from unittest import mock
import pytest
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "build-system"))
import performance

def test_speed_first_defaults_leave_one_cpu_idle():
    with mock.patch.dict(os.environ, {}, clear=True), mock.patch("os.cpu_count", return_value=16):
        profile = performance.PerformanceProfile.from_environment()
    assert profile.build_jobs == 15
    assert profile.export_jobs == 4
    assert performance.tar_compression_environment(profile) == {"XZ_OPT": "-T15 -1"}
    assert performance.squashfs_arguments(profile)[-2:] == ["-processors", "15"]

def test_single_cpu_and_overrides():
    with mock.patch.dict(os.environ, {"REGICIDE_BUILD_JOBS": "3", "REGICIDE_EXPORT_JOBS": "2"}, clear=True):
        profile = performance.PerformanceProfile.from_environment()
    assert (profile.build_jobs, profile.export_jobs) == (3, 2)
    with mock.patch.dict(os.environ, {}, clear=True), mock.patch("os.cpu_count", return_value=1):
        assert performance.PerformanceProfile.from_environment().build_jobs == 1

def test_metrics_have_no_host_paths(tmp_path):
    artifact = tmp_path / "image.img"
    artifact.write_bytes(b"1234")
    metrics = performance.BuildMetrics(performance.PerformanceProfile(3, 2), tmp_path / "metrics.json")
    with metrics.stage("squashfs"):
        pass
    metrics.record_artifact("squashfs", artifact)
    metrics.write()
    payload = json.loads((tmp_path / "metrics.json").read_text())
    assert payload["build_jobs"] == 3 and payload["artifacts_bytes"] == {"squashfs": 4}
    assert str(tmp_path) not in json.dumps(payload)
```

- [ ] **Step 2: Verify the tests fail**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_performance.py -v`.
Expected: collection fails because `build-system/performance.py` does not exist.

- [ ] **Step 3: Implement the performance module**

Implement `PerformanceProfile`, `BuildMetrics`, and these public functions exactly:

```python
@dataclass(frozen=True)
class PerformanceProfile:
    build_jobs: int
    export_jobs: int

    @classmethod
    def from_environment(cls):
        jobs = _positive_int_env("REGICIDE_BUILD_JOBS", max(1, (os.cpu_count() or 2) - 1))
        exports = _positive_int_env("REGICIDE_EXPORT_JOBS", min(4, jobs))
        if exports > 4:
            raise ValueError("REGICIDE_EXPORT_JOBS must be between 1 and 4")
        return cls(jobs, exports)

def tar_compression_environment(profile):
    return {"XZ_OPT": f"-T{profile.build_jobs} -1"}

def squashfs_arguments(profile):
    return ["-comp", "zstd", "-Xcompression-level", "1", "-processors", str(profile.build_jobs)]

def portable_cache_paths(output_dir: Path, arch: str):
    stem = f"regicide-binpkgs-{arch}"
    return output_dir / f"{stem}.tar", output_dir / f"{stem}.manifest"
```

Use a monotonic clock and atomic `NamedTemporaryFile` replacement for metrics. Reject non-positive or non-integer overrides.

- [ ] **Step 4: Verify the tests pass and commit**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_performance.py -v`, then commit `build-system/performance.py` and its tests with `test: add speed-first performance primitives` after green.

### Task 2: Parallel Exports and Portable Binpkg Cache

- [ ] **Step 1: Add failing export and cache tests**

Extend the fake exporter in `test_dagger_pipeline_export.py` to track active calls. Assert default concurrency reaches three for three chunks, reassembly remains ordered, `export_jobs=1` is sequential, and failed concurrent exports remove all chunks and output.

Create cache tests for:

```python
archive, manifest = performance.portable_cache_paths(tmp_path, "amd64")
assert archive.name == "regicide-binpkgs-amd64.tar"
assert manifest.name == "regicide-binpkgs-amd64.manifest"
performance.validate_binpkg_archive(archive)  # accepts ordinary relative members
```

Also create archives containing `../escape`, `/absolute`, and escaping link targets and assert `ValueError`. Test `cache_manifest_changed()` byte comparison and `install_cache_archive()` replacement order using temporary files.

- [ ] **Step 2: Verify the new tests fail**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_dagger_pipeline_export.py tests/iso/unit/test_speed_pipeline.py -v`.
Expected: failures for missing `export_jobs`, cache validation, and cache helpers.

- [ ] **Step 3: Implement bounded ordered exports**

Add `export_jobs: int = 4` to `export_tarball_in_chunks`, validate `1 <= export_jobs <= 4`, and use this bounded worker shape:

```python
semaphore = asyncio.Semaphore(export_jobs)
completed: dict[str, Path] = {}
async def export_one(name):
    async with semaphore:
        destination = local_path.parent / name
        await _export_file_with_retry(split_container.file(f"{chunk_dir}/{name}"), destination)
        completed[name] = destination
async with asyncio.TaskGroup() as group:
    for name in chunk_names:
        group.create_task(export_one(name))
chunk_files = [completed[name] for name in chunk_names]
```

Keep sequential operation for `export_jobs=1`, and clean every created chunk on any `BaseException`.

- [ ] **Step 4: Implement cache validation and orchestration**

In `performance.py`, validate tar members with `PurePosixPath`: reject absolute paths, `..` components, and link targets that escape the archive root. Add byte-based manifest comparison and atomic cache replacement helpers.

Create `binpkg_cache.py` with:

```python
async def import_binpkg_cache(client, container, archive: Path | None, cache_volume):
    if archive is None:
        return container
    performance.validate_binpkg_archive(archive)
    return container.with_mounted_cache("/cache/binpkgs-import", cache_volume).with_file(
        "/tmp/regicide-binpkgs.tar", client.host().file(str(archive))
    ).with_exec(["sh", "-c", "if [ -z \"$(ls -A /cache/binpkgs-import)\" ]; then tar -C /cache/binpkgs-import -xf /tmp/regicide-binpkgs.tar; fi; rm -f /tmp/regicide-binpkgs.tar"]).without_mount("/cache/binpkgs-import")
```

Generate sorted file metadata manifests with `find . -type f ! -name .regicide-cache-manifest -printf '%P|%s|%T@\\n' | LC_ALL=C sort`. Export the new manifest first and skip archive creation when unchanged. When changed, write the manifest inside the cache, create an uncompressed tar, chunk-export to a temporary archive, atomically rename the archive, then atomically install the external manifest.

- [ ] **Step 5: Verify and commit**

Run both test files, `python -m py_compile build-system/performance.py build-system/binpkg_cache.py build-system/dagger_pipeline.py`, then commit with `perf: parallelize exports and add portable binpkg cache`.

### Task 3: Speed-First Gentoo Stages

- [ ] **Step 1: Add failing static stage tests**

In `test_speed_pipeline.py`, read the stage scripts and assert:

- No required package loop contains `run_in_chroot emerge -q "$pkg"`.
- Each required stage calls `run_in_chroot emerge -q "${PACKAGES[@]}"` or `run_in_chroot emerge -q "${COSMIC_PACKAGES[@]}"` exactly once after logging.
- `stage2-sync.sh` contains explicit `--jobs=${BUILD_JOBS}` and `--load-average=${BUILD_JOBS}` and writes all four worker settings.
- Stage 1 supports `REGICIDE_HOST_PORTAGE_TREE`; stage 2 skips synchronization only for `REGICIDE_PORTAGE_SYNCED=1`.
- Stage 6 uses `XZ_OPT="-T${BUILD_JOBS} -1"`.
- Rio remains in the immediate Flatpak install, while OpenCode and ungoogled-chromium appear only in deferred and `REGICIDE_DEFER_FLATPAKS=0` lists.
- `stage5-regicide.sh` retains its independent optional btrfs-assistant command.

- [ ] **Step 2: Verify stage tests fail**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_speed_pipeline.py -k stage -v`.
Expected: failures for per-package emerges, fixed workers, duplicate snapshot handling, xz defaults, and Flatpak membership.

- [ ] **Step 3: Implement stage changes**

Resolve workers once in `common.sh`:

```bash
BUILD_JOBS="${REGICIDE_BUILD_JOBS:-$(( $(nproc) > 1 ? $(nproc) - 1 : 1 ))}"
export BUILD_JOBS
```

Batch each required package array into one emerge while retaining the logging loop. Set:

```bash
EMERGE_OPTS="--jobs=${BUILD_JOBS} --load-average=${BUILD_JOBS}"
MAKEOPTS="-j${BUILD_JOBS}"
NINJAFLAGS="-j${BUILD_JOBS}"
SAMUFLAGS="-j${BUILD_JOBS}"
CARGO_BUILD_JOBS="${BUILD_JOBS}"
```

Copy `REGICIDE_HOST_PORTAGE_TREE` into an empty rootfs repository in stage 1. Otherwise use the existing snapshot fallback. Skip stage 2 `emerge-webrsync` only when `REGICIDE_PORTAGE_SYNCED=1`.

Prefix stage 6 tar with `XZ_OPT="-T${BUILD_JOBS} -1"`. Change the immediate Flatpak command to Rio only, and add `ai.opencode.opencode` and `io.github.ungoogled_software.ungoogled_chromium` to both deferred-mode and build-time-mode lists.

- [ ] **Step 4: Run shell and Python checks**

Run `bash -n` on every modified stage script, the focused tests, and the complete ISO suite. Commit with `perf: batch portage work and speed stage compression`.

### Task 4: Dagger Integration and Direct Rootfs Reuse

- [ ] **Step 1: Add failing Dagger construction tests**

Use fake containers to assert `build_iso` accepts `rootfs_container` and issues direct `mksquashfs` without `tar -xpJf`; the tarball fallback still extracts. Assert `build_live_iso` accepts a rootfs container and the fallback remains present. Statically assert `client.host().directory` uses `include=[...]` and no longer relies only on broad excludes.

- [ ] **Step 2: Verify integration tests fail**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_speed_pipeline.py -k dagger -v`.
Expected: signature and construction failures.

- [ ] **Step 3: Wire speed-first Dagger behavior**

Create one default `PerformanceProfile`. Set `REGICIDE_HOST_PORTAGE_TREE=/var/db/repos/gentoo` and `REGICIDE_PORTAGE_SYNCED=1` on the outer container. Add `sys-fs/squashfs-tools` to the tooling emerge.

Replace broad source excludes with an allowlist covering:

```python
include=[
    "build-system/catalyst/stages/**",
    "build-system/catalyst/seed-overlays.sh",
    "build-system/catalyst/overlay/**",
    "build-system/catalyst/cosmic-overlay/**",
    "overlays/regicide-rust/**",
    "src/**", "data/**", "pyproject.toml",
]
```

Import the portable archive before seeding the named volume. Pass `export_jobs=profile.export_jobs` to all chunked exports and export the portable cache after package stages.

Add optional `rootfs_container` to `build_iso` and `build_live_iso`. The direct SquashFS path executes `mksquashfs` against `/var/tmp/regicide-build/rootfs` with `var/tmp/*`, `tmp/*`, `var/cache/distfiles/*`, and `var/cache/binpkgs/*` exclusions. The direct live-initrd path uses `run_in_chroot dracut` and copies matching kernel/initrd files to `/work`. Keep current tarball implementations unchanged as fallbacks.

Instrument rootfs, cache export, SquashFS, checks, optional ISO/QCOW2, and signing with `BuildMetrics`; write metrics and artifact sizes after successful completion.

- [ ] **Step 4: Verify integration and commit**

Run focused tests, the complete ISO suite, and `python -m py_compile build-system/dagger_pipeline.py`. Commit with `perf: reuse rootfs and minimize dagger inputs`.

### Task 5: Shared SBOM and Verification Extraction

- [ ] **Step 1: Write failing shared-extraction tests**

Assert `stage7-check.sh` performs one full tar extraction, exports `REGICIDE_SBOM_ROOTFS` and `REGICIDE_VERIFY_ROOTFS`, and calls SBOM before verification. Assert both existing scripts retain standalone extraction fallbacks and skip extraction when their supplied rootfs exists. Assert the Dagger pipeline calls the wrapper once.

- [ ] **Step 2: Verify the tests fail**

Run `uv run --extra dev python -m pytest tests/iso/unit/test_speed_pipeline.py -k verify -v`.
Expected: missing wrapper and missing supplied-rootfs support.

- [ ] **Step 3: Implement the wrapper and script hooks**

Create `stage7-check.sh` with a temporary root, full tar extraction, cleanup trap, then:

```bash
REGICIDE_SBOM_ROOTFS="${ROOTS_DIR}" "${SCRIPT_DIR}/stage7-sbom.sh"
REGICIDE_VERIFY_ROOTFS="${ROOTS_DIR}" "${SCRIPT_DIR}/stage7-verify.sh"
```

In each existing script, allocate and clean its own temporary extraction only when the corresponding rootfs variable is absent. Keep all current gates and unprivileged owner-dump behavior. Move the main pipeline's SBOM call into the combined post-SquashFS check invocation.

- [ ] **Step 4: Verify and commit**

Run `bash -n` on all three scripts and the focused plus complete ISO tests. Commit with `perf: share stage seven rootfs extraction`.

### Task 6: Local Compression and Documentation

- [ ] **Step 1: Update local defaults**

Set `build.sh` defaults to `REGICIDE_SQUASHFS_COMP_LEVEL:-1` and `REGICIDE_SQUASHFS_PROCESSORS:-${BUILD_JOBS}` where `BUILD_JOBS` defaults to `nproc - 1` with a single-CPU floor. Run `bash -n build.sh`.

- [ ] **Step 2: Update documentation**

Document speed-first compression, worker overrides, portable archive names, metrics, direct-rootfs behavior, and the deferred OpenCode/chromium applications in the files listed in the file map. Remove statements that describe level 15/four processors or those two Flatpaks as pre-installed.

- [ ] **Step 3: Verify docs and commit**

Run `git diff --check`, documentation searches for stale defaults, and the complete Python suite. Commit with `docs: describe speed-first build behavior`.

### Task 7: Full Verification and From-Source Rebuild

- [ ] **Step 1: Run all deterministic checks**

Run:

```bash
uv run --extra dev python -m pytest
python -m py_compile build-system/performance.py build-system/binpkg_cache.py build-system/dagger_pipeline.py
bash -n build-system/catalyst/build.sh build-system/catalyst/stages/*.sh
git diff --check
```

Expected: all tests pass, compilation succeeds, and no whitespace errors remain.

- [ ] **Step 2: Start a full rebuild**

From the isolated worktree, run in a background task:

```bash
REGICIDE_USE_BINPKGS=0 DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --skip-sign
```

Expected: Dagger starts, the allowlisted source upload completes, all packages compile from source, the portable cache exports, SquashFS is created directly from rootfs, and shared verification passes.

- [ ] **Step 3: Inspect the build to completion**

Read background output and `output/build-status.jsonl`. A successful rebuild must end with valid stage4 and SquashFS artifacts, passing stage 7 gates, and `regicide-build-metrics.json`. If the container runtime or Dagger transport fails, preserve logs and report the exact blocker without claiming success.

- [ ] **Step 4: Validate final artifacts and workspace**

On successful artifacts run `tar -tf` for stage4, `unsquashfs -s` for SquashFS, inspect metrics JSON, and run `git status --short`. Do not run installer or block-device operations. Commit any remaining tested changes with `perf: make regicideos builds speed-first`.
