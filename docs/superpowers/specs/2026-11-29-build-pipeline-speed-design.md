# RegicideOS Speed-First Build Pipeline Design

**Date:** 2026-11-29
**Status:** Approved for implementation planning

## Goal

Make the RegicideOS Dagger/Catalyst pipeline as fast as practical by default. All nine identified optimizations apply to normal builds without an `--extreme` option. Larger intermediate and final artifacts, higher disk use, and near-full CPU utilization are accepted tradeoffs. The host retains one idle CPU whenever more than one CPU is available.

## Non-Goals

- Changing package selections, image architecture, installer behavior, signing policy, or release verification requirements.
- Requiring an external HTTP binhost or other hosted service.
- Removing the existing named Dagger cache volumes.
- Claiming a performance target before same-source measurements exist.
- Running destructive installer or block-device tests.

## Architecture

Add a small `build-system/performance.py` module for resource calculation, compression arguments, portable-cache paths, and build metrics. The Dagger pipeline and stage scripts consume explicit values from this module or matching environment variables. Speed-first behavior is the default. Resource overrides remain available for hosts that need lower limits.

The default worker count is `max(1, os.cpu_count() - 1)`. `REGICIDE_BUILD_JOBS` can lower or raise that value explicitly. Export concurrency defaults to `min(4, build_jobs)` and remains capped at four through `REGICIDE_EXPORT_JOBS`.

## Components

### 1. Portable binary-package cache

Retain the existing arch-specific Dagger binpkg volume for fast repeated local builds. Add an uncompressed, arch-specific tar archive under `build-system/catalyst/output/` as the portable representation. Binpkgs are already compressed, so another compression pass would waste CPU.

At build start, import an existing archive into the dedicated cache-volume synchronization step before seeding the rootfs. Validate archive member paths before extraction. After package construction, compare a deterministic file metadata manifest with the previous manifest. Export a replacement archive and manifest only when package contents changed. The archive contains its own manifest for self-consistent imports. Write the archive to a temporary path and atomically rename it before atomically replacing the external change-detection manifest. Reuse the bounded chunked-export path for the archive.

The existing `--usepkg`, `--rebuilt-binaries`, and `--binpkg-respect-use=y` behavior remains unchanged. Copying the archive and manifest to another checkout is the supported cold-runner transfer mechanism.

### 2. Portage scheduling

Within each existing stage, pass the stage's package array to one `emerge` invocation rather than invoking Portage separately for every package. Keep the existing stage boundaries so Dagger caching and failure localization do not regress.

Set `MAKEOPTS`, `NINJAFLAGS`, `SAMUFLAGS`, and `CARGO_BUILD_JOBS` from the selected build-worker count. Give Portage explicit `--jobs` and `--load-average` values derived from that count. Binary-package behavior and the optional btrfs-assistant fallback remain unchanged.

### 3. Narrow Dagger source upload

Restrict the host source directory with an allowlist for only the pipeline inputs: Catalyst stage scripts and overlays, the RegicideOS overlay, update-tooling sources, data, and `pyproject.toml`. Unrelated documentation, images, release assets, tool state, and test artifacts must not be uploaded.

### 4. One Portage snapshot

Synchronize the outer Gentoo tooling container once. Reuse that synchronized tree when preparing the inner rootfs instead of downloading and extracting a second snapshot. Skip the stage 2 `emerge-webrsync` only when the pipeline records that the reused tree came from the outer synchronization. Manual builds without that marker retain their existing synchronization fallback.

### 5. Parallel xz compression

Create the stage4 tarball with xz level 1 and the selected worker count through `XZ_OPT`. Preserve tar metadata, ownership, exclusion rules, and the `.tar.xz` artifact contract.

### 6. Fast SquashFS compression

Use SquashFS zstd level 1 and the selected worker count by default in Dagger, local SquashFS creation, and the Catalyst wrapper. CLI resource overrides remain available where already present. The image format and verification commands remain unchanged.

### 7. Bounded parallel exports

Extend chunked export with ordered, bounded concurrent downloads. Preserve retry behavior, deterministic reassembly, cleanup after partial failure, and sequential operation when `export_jobs=1`. Use the same helper for stage4, SquashFS, and portable binpkg archives.

### 8. Reuse the build rootfs

When the pipeline built stage4 in the current Dagger graph, create SquashFS directly from the existing stage 6 rootfs container. Install the required SquashFS tooling in that container and apply the same cache and transient-path exclusions used for tarball creation. Retain the current tarball extraction implementation for `--from-tarball`.

For `--iso`, generate the live kernel and initramfs from the same rootfs container when available. Retain the existing tarball-based initrd builder as the fallback. ISO assembly and boot configuration remain unchanged.

### 9. Shared SBOM and verification extraction

Replace separate host-side SBOM and verification entry points in the main pipeline with a wrapper that extracts the stage4 tarball once. Run SBOM generation first, then all existing verification checks against that same extracted tree. Preserve unprivileged ownership validation from tarball metadata and cleanup of temporary files. Standalone SBOM and verification scripts remain usable with their own extraction fallback.

### 10. Defer the remaining heavy Flatpak applications

Keep the Flathub and COSMIC remotes and Rio terminal in the image. Move OpenCode and ungoogled-chromium into the existing first-boot deferred Flatpak list, alongside the applications already deferred. When `REGICIDE_DEFER_FLATPAKS=0`, install them at build time with the rest of the non-deferred set. Update the affected documentation so it no longer describes those two applications as pre-installed.

## Oracle Findings Disposition

The supplied Arch-oriented findings were checked against the active RegicideOS sources:

1. QEMU guest agent and SPICE vdagent are installed in `stage3-base-f.sh`. Moving them into VM-only construction would change default rootfs capabilities and merely shift installation work for VM builds, so it is outside this plan. `linux-firmware` remains required for bare-metal hardware.
2. There is no `mkinitcpio` or guestfish builder in RegicideOS. The dracut invocations generate distinct normal, live, and installed-LUKS initramfs images and are not interchangeable duplicate runs.
3. `archlinux:base` and `base-devel` are not used by this Gentoo pipeline.
4. The active Dagger stages do not install an NVIDIA DKMS package. The conditional dracut handling only includes NVIDIA modules when already present.
5. This applies partially and is included as component 10. Heavy applications were already deferred; OpenCode and ungoogled-chromium now join that set while Rio remains installed.
6. No `build-qemu-image-guestfish.sh` exists.
7. No `80-cleanup.sh` exists. UID 1000 and recovery UID 1001 ownership blocks serve different users and must not be merged blindly.
8. No guestfish home extraction exists. The QCOW2 builder copies the already extracted home directory into its dedicated subvolume.
9. No `npm install -g opencode-ai` layer exists in the active pipeline. OpenCode is installed through Flatpak and is covered by component 10.
10. This applies and is covered by component 3's source allowlist.
11. No duplicate `pacman` installation exists. The Gentoo stage installs podman and distrobox once, in `stage3-base-d.sh`.

## Metrics

Write `build-system/catalyst/output/regicide-build-metrics.json` after successful builds. Record worker counts, export concurrency, per-stage wall times available to the Python orchestrator, total wall time, and artifact sizes. Do not include host paths, secrets, or environment dumps. Existing JSONL stage status remains intact.

## Error Handling and Compatibility

- Missing portable-cache archives are normal on the first build. Malformed archives fail before extraction.
- Cache export occurs only after package stages succeed. A failed later image step does not invalidate an already exported cache.
- Direct-rootfs paths are used only for artifacts produced by the current graph. User-supplied tarballs always use the tarball fallback.
- Any failed SBOM or verification gate fails the build as before.
- Release signing remains enabled by default. The local verification build may use `--skip-sign` to avoid external signing dependencies.
- No existing artifact is overwritten by the portable-cache export until its replacement has exported successfully.

## Testing

Add focused tests to the existing Python ISO suite for:

- Default worker calculation, explicit overrides, and validation.
- xz and SquashFS argument generation.
- Bounded export concurrency, ordering, retries, and cleanup.
- Portable-cache manifest changes, atomic replacement, and archive-path rejection.
- Stage package batching while retaining optional-package behavior.
- Source allowlisting and single-snapshot wiring.
- Direct-rootfs and tarball fallback construction.
- Shared SBOM/verification extraction and standalone fallbacks.
- Deferred Flatpak membership in both default and build-time installation modes.
- Metrics contents and path exclusion.

Run the complete Python suite and shell syntax checks. Compare default and previous-compression behavior using the same source artifact when one is available. Validate generated tar, SquashFS, and optional ISO structures without touching host block devices.

## Build Launch

After focused and complete tests pass, start a new default amd64 Dagger build with plain logging and `--skip-sign` for local verification. Use a background task so the multi-hour build can continue without blocking the session. Inspect initial output to confirm that Dagger starts and the new fast path is exercised. Report any runtime or credential blocker exactly rather than claiming that a build completed.
