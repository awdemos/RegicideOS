# RegicideOS Project Status

> **Last Updated**: November 22, 2026
> **Assessment**: Raw-parent hardlink guard source gates passed and final review is pending; Task 14 blocked before image build by unavailable rootful container runtime
> **Certification boundary**: This is not full production certification. Disposable OS-image certification is blocked by the missing Docker daemon socket, and bare-metal installation remains unverified.

## Current component status

| Component | Current source status | Verified evidence | Remaining certification boundary |
|-----------|-----------------------|-------------------|----------------------------------|
| Rust installer | Modular implementation with orchestrated install flow in `main.rs` and separate library, command, validation, filesystem, and logging modules | 52 Rust tests pass; 17 active Python installer tests pass | No current bare-metal installation evidence |
| Image update tools | Mandatory install verification choice, private staged input bytes, atomic downloads, contained numeric-owner archive extraction, lexically contained links, archive-aware hardlink pivot and raw-parent rejection, duplicate symlink rejection, staged transactional handoff | 51 focused image tests and 35 subtests pass; complete Python suite included below | Final review and disposable VM update, rollback, and negative-digest checks pending |
| BtrMind | Monitoring and optional cleanup with validated configuration, async subprocess deadlines, explicit privilege checks, and Rust 1.70-compatible source | 40 Rust tests pass; Python BtrMind tests included below | No service or destructive-action certification on an OS image |
| Build pipeline | Catalyst/Dagger sources support stage4, SquashFS, QCOW2, and live ISO artifacts | ISO pipeline and asset tests included below | Task 14 build blocked by missing `/var/run/docker.sock`; fresh artifacts, checksums, and boot checks remain unverified |
| COSMIC desktop | `build-system/catalyst/cosmic-overlay/` is populated with COSMIC and dependency ebuilds; finalization enables the greeter | Source overlay and pipeline are present | Fresh COSMIC image and greeter verification blocked with the Task 14 image build |
| AI package agent | Not implemented | No current implementation | Future work |

The previous claims that the ISO was non-existent, the COSMIC overlay was empty, and the installer was a single-file monolith are obsolete. Historical QCOW2 serial-console and greeter results remain historical evidence only; they do not replace fresh image certification for the current source.

## Verified test evidence

Commands were run from the repository root on November 22, 2026.

| Command | Result |
|---------|--------|
| `cargo fmt --all -- --check` | Passed |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | Passed with no warnings |
| `cargo test --workspace` | Passed after the final source fixes: 92 passed, 0 failed, comprising 52 installer tests and 40 BtrMind tests |
| `cargo test -p installer --bin installer tests_main::staged_root_image_log_matches_verification -- --exact` | Passed with local unverified, local checksummed, and remote `Config` cases exercising the production message predicate |
| `uv run --extra dev python -m pytest tests/regicide_update/test_image.py -q` | 51 passed, 0 failed, 35 subtests passed after raw-parent hardlink target hardening |
| `uv run --extra dev python -m pytest` | 267 passed, 0 failed, 3 skipped after raw-parent hardlink target hardening |
| `cargo build --workspace --release` | Passed; release binaries were written under `.cargo-targets/target/release/` |
| `.cargo-targets/target/release/btrmind --dry-run --config ai-agents/btrmind/config/btrmind.toml config` | Passed; configuration loaded successfully |
| `.cargo-targets/target/release/btrmind --dry-run --config ai-agents/btrmind/config/btrmind.toml cleanup` | Passed without destructive actions |
| `just ci` | Previously passed, including Clippy, the release build, and a normal parallel Cargo test run; current individual gate results are listed above |
| `bash -n ai-agents/btrmind/install.sh system-integration/btrmind/scripts/install-btrmind.sh` | Passed for every shell file changed from base `5d4b0be2` |
| `shellcheck ai-agents/btrmind/install.sh system-integration/btrmind/scripts/install-btrmind.sh` | Passed with no findings |
| `uv run --extra dev python -m pytest -rs` | Confirmed 267 passed, 0 failed, and the same 3 explicitly justified skips |

The image-link regressions followed two test-first cycles. The absolute-link cycle initially reported 3 failed and 37 passed: absolute symlinks and hardlinks resolved against the host root, and validation followed an existing final `opt` symlink outside the image root. Resolving only member parents, interpreting absolute targets relative to the image root, and normalizing absolute hardlink targets to archive-relative names produced 40 passed with 3 subtests. The duplicate-member cycle then reported 7 failed and 42 passed: all six absolute, relative, `./`, and trailing-slash symlink/file variants in both orders, plus duplicate symlinks, extracted without the required exit. Rejecting duplicate normalized symlink paths and conflicts with every other member type before extraction produced 43 passed with 9 subtests. The tests preserve external target and original destination bytes on rejection and retain regular duplicate-file behavior.

A follow-up review regression cycle initially reported 3 failed, 47 passed, and 14 passing subtests. A target-first absolute symlink chain failed after its first link was extracted, while absolute symlink and hardlink preflight checks followed old-root targets that their archives replaced with regular files. Link targets now use `posixpath.normpath` for lexical image-root and excluded-container containment without filesystem resolution. Both chain orders and both old-root replacement variants pass, producing 47 passed with 17 subtests. Symlink collisions with directories and hardlinks remain rejected, and an explicit absolute-hardlink escape regression remains contained.

The hardlink-pivot regression cycle initially reported 6 failed, 50 passed, and 17 passing subtests. Pivot-first `pivot`, hardlink `payload`, and duplicate regular `payload` archives installed without rejection, allowing the duplicate to overwrite the external inode. Pivot-last and old-root absent-target variants reached tarfile lookup errors instead of the required managed rejection. Hardlink validation now normalizes archive target paths and rejects archive symlinks at the target or any parent during preflight and runtime filtering. Targets absent from the archive also reject old-root symlinks at the target or parents, while archive-supplied regular files retain the valid replacement behavior. Exact and nested-parent cases pass in both meaningful orders, producing 50 passed with 23 subtests. The exact pivot regression compares complete external inode metadata and bytes and verifies that destination entries and restorable root metadata remain unchanged.

The raw-parent hardlink regression initially reported 12 failed and 1 passed. Every relative, normalized, nested, and absolute variant installed without the required rejection in both member orders because lexical normalization hid the archive symlink pivot. Hardlink validation now rejects every raw `PurePosixPath(member.linkname).parts` parent component before absolute-target handling or normalization in the shared preflight and runtime filter. The focused suite then produced 51 passed with 35 subtests. The regressions verify external inode bytes, inode number, link count, ctime where available, mode, and mtime remain unchanged, and that destination originals and directory entries remain unchanged. Valid contained hardlinks, absolute symlink chains, and archive regular-file replacement remain covered and green. Final review of this guard is pending.

Before the earlier parallel-test isolation fix, the focused three-test parallel loop failed on run 24 of 30, and the new 100-iteration concurrent regression failed with `No such file or directory` and a failed safe-path assertion. The three tests previously shared `/tmp/test_base_<process-id>` and removed one another's directory. They now use distinct randomized directories with drop-based cleanup, while retaining their original assertions. The regression and all complete workspace runs pass after the fix. A configuration-level regression passes local unverified, local checksummed, and remote `Config` values through the production message helper. It verifies that local image staging without a checksum and with explicit `allow_unverified` logs `UNVERIFIED`, while local checksummed and remote staging retain the verified message. The configuration-based test initially failed against the previous boolean helper with three `E0308` argument errors, then passed after the helper accepted `&Config` with the production predicate unchanged.

## Final independent source review fixes

Focused regressions were run before each fix. The direct and A/B image-install tests both failed because the terminal installer received replacement bytes after checksum verification. They now prove that verification and installation use the same staged original bytes from a 0700 temporary directory under `/var/tmp`, with a 0600 input copy and cleanup after installation. The BtrMind real-temporary-directory cleanup test failed with GNU `find` reporting `invalid argument '+' to '-atime'`; it now passes with the combined `+7` argument, and the nonexistent-path failure test remains green. The installer preflight registration test initially did not compile because no per-call registration existed; it now observes registered staging while a real HTTP body download is paused, then verifies success transfer and cleanup. A separate cancellation regression pauses a loopback download after partial bytes arrive, aborts and joins preflight, yields, and verifies removal of the registered directory and partial file while preserving the original image. It failed with `cancelled staging directory was retained` when drop cleanup was disabled, then passed after the guard was restored. The Rust 1.70 compatibility regression failed on the missing remainder idiom and now passes with `self.step_count % 100 == 0`.

Rust preflight staging is registered immediately after directory creation. A drop guard removes it on ordinary errors or future cancellation, success transfers the staged image while retaining signal-visible registration, and normal installer cleanup remains unchanged. These are source and test results only. They do not alter the Task 14 Docker blocker or certify OS, VM, or bare-metal behavior.

The complete Python suite's skips are explicit environment or optional-dependency boundaries:

- `tests/iso/unit/test_dagger_pipeline_export.py`: the optional `dagger` Python module is unavailable.
- `tests/regicide_update/test_ab_root_integration.py`: requires root for loop-device mounts.
- `tests/regicide_update/test_integration.py`: requires root for loop-device mounts.

Before deletion, `uv run --extra dev python -m pytest tests/installer -v` reported 17 passed and 27 skipped. All 27 skips came from `test_config_validation.py` and `test_disk_operations.py`, which imported the superseded Python installer. Those two files were removed after confirming current Rust coverage. The active Python installer integration, safety, and Rust CLI suites remain and now report 17 passed with no skips.

## Task 14 disposable OS-image certification attempt

The required facility checks were run from the repository root on November 22, 2026. Exact results, with terminal color codes omitted, were:

| Command | Exit status | Exact output |
|---------|-------------|--------------|
| `./scripts/check-container-runtime.sh` | 0 | `[INFO] Container runtime: unknown (default context)` |
| `command -v dagger` | 0 | `/home/a/.local/bin/dagger` |
| `command -v qemu-system-x86_64` | 0 | `/home/a/.local/bin/qemu-system-x86_64` |

The runtime script exits successfully for anything other than detected rootless Podman. Its `unknown` result did not establish that a rootful daemon was reachable. The requested build command was therefore attempted:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --iso --skip-sign
```

It exited 1 after 0.842 seconds, before any image build stage. The exact Dagger connection failure was:

```text
1   : connect ERROR [0.0s]
1   : ! start engine: failed to run command [docker version]: exit status 1
2   : ┆ exec docker version ERROR [0.0s]
2   : ┆ ! failed to run command [docker version]: exit status 1
2   : ┆ [0.0s] | failed to connect to the docker API at unix:///var/run/docker.sock; check if the path is correct and if the daemon is running: dial unix /var/run/docker.sock: connect: no such file or directory
```

**Certification blocker:** a reachable rootful Docker-compatible container runtime is unavailable at `unix:///var/run/docker.sock`. Dagger and QEMU are installed, but Dagger cannot start its engine. No runtime startup, alternate socket, privilege escalation, or other infrastructure workaround was attempted.

The output directory contained only the captured build log after this failure. No fresh stage4, SquashFS, QCOW2, or ISO artifact was produced, so there are no Task 14 SHA-256 artifact checksums to record. Historical or stale artifacts were not substituted.

The following downstream checks were not run because Task 14 requires stopping after an infrastructure blocker:

- `./tests/run-iso-tests.sh`
- `sudo ./build-system/catalyst/stages/stage8-vm-test.sh`
- Unencrypted and encrypted VM boot, login, `systemd-logind`, COSMIC greeter, and networking checks
- Checksummed A/B update, reboot, health and active-slot checks, rollback, and incorrect-digest preservation in a disposable VM

There is no new VM console evidence and no disposable image certification pass to claim.

## Installer behavior verified in source and tests

Rust installer tests cover:

- Overflow-safe human-readable size parsing and whole-disk-only target validation.
- Checked external command failures and safe path validation.
- LUKS key-file creation, cleanup, wipe failures, and retry behavior.
- Local image checksum requirements and the explicit development-only unverified override.
- Remote `Manifest.toml` parsing, including mandatory valid `sha256` values in selected version entries.
- CLI-over-TOML precedence and checksum/override conflict rejection.
- Local and remote image staging and verification before partitioning.
- Download replacement, interruption, digest mismatch, timeout, and staging cleanup behavior.

Local verified invocation:

```bash
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
```

Remote metadata and reachability requests use total deadlines. Image downloads use connection and stalled-response/chunk deadlines, but no total body deadline, so a healthy slow download can continue. Failed downloads preserve an existing destination where applicable, and preflight failures occur before partitioning.

`--allow-unverified` is development-only and must not be presented as the normal production path.

## Image update behavior verified in source and tests

Normal tarball installation requires an explicit digest:

```bash
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
```

The explicit development-only alternative is:

```bash
regicide-image install /path/to/image.tar.xz --allow-unverified
```

The extraction path rejects absolute member paths, traversal, special files, unsafe links, destination escapes, duplicate normalized symlink paths, and symlink conflicts with any other member type before extraction. Every hardlink target with a raw `..` path component is rejected before absolute-target handling or lexical normalization during preflight and runtime filtering. Absolute link targets are validated relative to the image root with lexical `.` and `..` normalization, without resolving old-root or partially extracted filesystem links. Absolute hardlink targets are normalized to archive-relative names. Every normalized hardlink target rejects archive symlinks at the target or any parent, and targets absent from the archive reject old-root symlinks at the target or parents. Archive-supplied regular files can still replace old-root symlinks. Member-path validation resolves parents without following the final member. Contained absolute and relative links retain their original symlink bytes. Extraction uses numeric owners and staging on the destination Btrfs filesystem, then transactionally hands off entries. Handoff errors trigger rollback, and incomplete rollback retains the recovery backup. These source tests do not certify update and rollback on a newly built OS image.

## BtrMind behavior verified in source and tests

The installed binary and runtime configuration paths are `/usr/bin/btrmind` and `/etc/btrmind/config.toml`. The source template `config/btrmind.toml` is installed under the runtime name `config.toml`. Repository builds use `.cargo-targets/target/release/btrmind`; `install.sh` derives the repository root from its own location before building and uses absolute source paths for the binary, configuration, and service unit.

The shipped TOML sets `dry_run = true`, and the systemd unit runs as the unprivileged `btrmind` user with:

```bash
btrmind --dry-run --config /etc/btrmind/config.toml run
```

Thus the service is monitor-only by default. Dry-run skips action execution and learning updates. Real cleanup requires `dry_run = false`, reviewed enabled actions, and explicit root invocation:

```bash
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

BtrMind system commands use asynchronous subprocesses with deadlines. Timed-out children are terminated, and command or action failures are propagated rather than reported as successful cleanup.

## Certification still required

### Task 14: disposable OS-image certification

Task 14 is blocked before the image build by the missing Docker daemon socket documented above. No fresh current-source OS artifacts were built or exercised. The following remain unverified:

- Stage4, SquashFS, QCOW2, and ISO build completion with recorded SHA256 digests.
- ISO safety test execution for this task and disposable unencrypted and encrypted VM boot checks, including login, `systemd-logind`, COSMIC greeter, and networking.
- Checksummed A/B image installation, reboot into the standby slot, system health and active-slot verification, rollback, and incorrect-digest non-modification checks in a disposable VM.

Certification can resume with the same requested commands after a reachable rootful container runtime is provided. Infrastructure availability must be demonstrated by a successful Dagger connection and build, not inferred from the preliminary runtime script alone.

### Bare metal

Bare-metal installer certification is unverified. No real hardware installation, hardware compatibility matrix, or installation success rate is claimed. Source tests, mocked safety tests, and historical VM boots are not substitutes for this evidence.

## Release statement

RegicideOS has passed the complete Task 13 source gate and has an implemented ISO-capable build pipeline and populated COSMIC overlay. Task 14 was attempted on November 22, 2026, but is explicitly blocked before image creation because Dagger cannot connect to a rootful container runtime at `/var/run/docker.sock`. Full production readiness and disposable OS-image certification remain unclaimed. Bare-metal evidence remains a separate requirement even after disposable image certification.
