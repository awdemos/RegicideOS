# RegicideOS Project Status

> **Last Updated**: November 22, 2026
> **Assessment**: Task 12 source inspection and reproducible host-side tests
> **Certification boundary**: This is not full production certification. The complete source gate and disposable OS-image certification remain separate Tasks 13 and 14, and bare-metal installation remains unverified.

## Current component status

| Component | Current source status | Verified evidence | Remaining certification boundary |
|-----------|-----------------------|-------------------|----------------------------------|
| Rust installer | Modular implementation with orchestrated install flow in `main.rs` and separate library, command, validation, filesystem, and logging modules | 48 Rust tests pass; 17 active Python installer tests pass | No current bare-metal installation evidence |
| Image update tools | Mandatory install verification choice, atomic downloads, contained numeric-owner archive extraction, staged transactional handoff | Covered by the complete Python suite | Disposable VM update, rollback, and negative-digest checks pending |
| BtrMind | Monitoring and optional cleanup with validated configuration, async subprocess deadlines, and explicit privilege checks | 39 Rust tests pass; Python BtrMind tests included below | No service or destructive-action certification on an OS image |
| Build pipeline | Catalyst/Dagger sources support stage4, SquashFS, QCOW2, and live ISO artifacts | ISO pipeline and asset tests included below | Fresh artifact build, checksums, and boot checks pending Task 14 |
| COSMIC desktop | `build-system/catalyst/cosmic-overlay/` is populated with COSMIC and dependency ebuilds; finalization enables the greeter | Source overlay and pipeline are present | Fresh COSMIC image and greeter verification pending Task 14 |
| AI package agent | Not implemented | No current implementation | Future work |

The previous claims that the ISO was non-existent, the COSMIC overlay was empty, and the installer was a single-file monolith are obsolete. Historical QCOW2 serial-console and greeter results remain historical evidence only; they do not replace fresh image certification for the current source.

## Verified test evidence

Commands were run from the repository root on November 22, 2026.

| Command | Result |
|---------|--------|
| `cargo test -p installer -- --list` | Listed 48 tests: 11 library tests and 37 binary tests, with no doc tests |
| `cargo build --workspace --release` | Passed; release binaries were written under `.cargo-targets/target/release/` |
| `test -x .cargo-targets/target/release/installer && test -x .cargo-targets/target/release/btrmind` | Both configured release-binary assertions passed |
| `./.cargo-targets/target/release/btrmind --dry-run --config ai-agents/btrmind/config/btrmind.toml config` and `cleanup` | Both safe smoke commands passed without destructive actions |
| `cargo test -p installer -p btrmind -- --test-threads=1` | 87 passed, 0 failed: 48 installer tests and 39 BtrMind tests |
| `uv run --extra dev python -m pytest tests/iso/unit/test_homepage_assets.py tests/installer -v` | 25 passed, 0 failed, 0 skipped |
| `uv run --extra dev python -m pytest -rs` | 248 passed, 0 failed, 3 skipped |

A parallel combined Cargo run exposed an intermittent test-isolation failure in `test_validate_safe_path_nonexistent`. The three safe-path tests share `/tmp/test_base_<process-id>` and can remove one another's directory. The final serial run passed all 87 tests. No installer source was changed in Task 12, so parallel-safe test isolation remains a follow-up for the Task 13 source gate.

The complete Python suite's skips are explicit environment or optional-dependency boundaries:

- `tests/iso/unit/test_dagger_pipeline_export.py`: the optional `dagger` Python module is unavailable.
- `tests/regicide_update/test_ab_root_integration.py`: requires root for loop-device mounts.
- `tests/regicide_update/test_integration.py`: requires root for loop-device mounts.

Before deletion, `uv run --extra dev python -m pytest tests/installer -v` reported 17 passed and 27 skipped. All 27 skips came from `test_config_validation.py` and `test_disk_operations.py`, which imported the superseded Python installer. Those two files were removed after confirming current Rust coverage. The active Python installer integration, safety, and Rust CLI suites remain and now report 17 passed with no skips.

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

The extraction path rejects absolute paths, traversal, special files, unsafe links, and destination escapes. It extracts with numeric owners into staging on the destination Btrfs filesystem, then transactionally hands off entries. Handoff errors trigger rollback, and incomplete rollback retains the recovery backup. These source tests do not certify update and rollback on a newly built OS image.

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

### Task 13: complete source gate

The following complete gate has not been certified by Task 12:

- Workspace formatting and Clippy with warnings denied.
- Complete Rust workspace tests and release build.
- Safe compiled BtrMind CLI checks.
- Syntax and lint review for all shell files changed by the production-readiness plan.

Task 12 ran the installer and BtrMind Rust tests, the complete Python suite, the workspace release build, configured-path assertions, and safe BtrMind CLI smoke commands. It does not claim the remaining Task 13 checks passed.

### Task 14: disposable OS-image certification

No fresh current-source OS artifacts were built or exercised in this task. The following remain unverified:

- Stage4, SquashFS, QCOW2, and ISO build completion with recorded SHA256 digests.
- Disposable ISO and VM boot checks, including the COSMIC greeter.
- Checksummed A/B image installation, reboot into the standby slot, rollback, and incorrect-digest non-modification checks in a disposable VM.

### Bare metal

Bare-metal installer certification is unverified. No real hardware installation, hardware compatibility matrix, or installation success rate is claimed. Source tests, mocked safety tests, and historical VM boots are not substitutes for this evidence.

## Release statement

RegicideOS has current source-level safety and regression evidence, an implemented ISO-capable build pipeline, and a populated COSMIC overlay. Full production readiness remains unclaimed until Tasks 13 and 14 complete. Bare-metal evidence remains a separate requirement even after disposable image certification.
