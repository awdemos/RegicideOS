# RegicideOS Production Readiness Design

## Purpose

Bring RegicideOS to an evidence-backed production-ready state through targeted safety, trust, reliability, test, and documentation improvements. Preserve the current Rust installer, Python update tools, BtrMind agent, and Catalyst/Dagger architecture rather than replacing working subsystems.

This is the first repository certification in a seven-repository program. RegicideOSArch, symbolic_ai_elisp_knowledge_base, zerochain, merlin, cowabungaai, and tiny-lm-rs receive independent designs and plans after this repository reaches its gate or an infrastructure blocker is documented.

## Baseline Evidence

As of 2026-11-22:

- `just ci` passes, including Clippy with warnings denied, Rust tests, and the release build.
- The Python suite reports 217 passed, 1 failed, and 30 skipped tests.
- `BootEntryTests.test_sync_entries_discovers_both_slots` fails because it invokes the host's missing `grub-editenv` binary instead of providing a hermetic test double.
- Many skipped installer tests target the superseded Python installer and do not establish coverage of the Rust installer.
- `STATUS.md` describes the ISO and COSMIC overlay as missing even though current source and README evidence show that those issues were addressed.
- Some installer command call sites accept non-zero child exits as success.
- Image installation permits payloads without a required digest.
- BtrMind loads but does not validate configuration, and its unprivileged systemd service conflicts with privileged cleanup actions.

## Scope

The certification covers:

1. Rust installer command execution, input validation, LUKS key handling, and failure propagation.
2. Python image fetch, verification, extraction, A/B update, and rollback behavior.
3. BtrMind configuration, subprocess execution, action outcomes, persistence, and systemd privilege boundaries.
4. Hermetic unit and integration tests, including replacement of obsolete skipped coverage.
5. Build scripts and documented local quality gates.
6. OS artifact construction and disposable VM validation where host facilities permit.
7. Documentation that accurately distinguishes verified behavior from unsupported claims.

A broad installer rewrite, a new learning algorithm, new package sets, and unrelated feature work are outside this certification. Existing defects found during the audit remain in scope when they affect correctness, security, reliability, or the accuracy of production claims.

## Installer Hardening

### Command execution

All destructive partitioning, formatting, and bootloader commands must treat a non-zero child exit as an error. Spawn success is not operation success. Callers must stop before issuing subsequent destructive operations. Diagnostics must preserve useful sanitized standard error without exposing passphrases, key contents, or unnecessary sensitive paths.

The existing argv-based command helpers remain the preferred interface. Shell interpolation must not be introduced to repair argument handling.

### Input and arithmetic validation

Disk-size conversion must reject invalid input and arithmetic overflow. Installation targets must be validated as intended whole-disk devices rather than relying only on string shape. Existing user confirmation and dry-run safety tests remain mandatory.

### LUKS secret lifecycle

Temporary passphrase files must be created with restrictive permissions, tracked until removed, and wiped or removed on every exit path where possible. Cleanup failures must be reported. Cleanup routines must not claim complete success after ignoring a failed secret removal.

## Image Trust and Installation

### Verification policy

Production installation requires an expected SHA-256 digest before extraction. Missing or mismatched digests abort before modifying the destination. A development-only bypass, if retained, must be explicit, conspicuous, and excluded from production defaults and examples.

Checksum parsing must require a valid digest for the exact artifact name. Verification occurs before archive extraction or A/B activation.

### Downloads

Downloads use bounded network timeouts and streaming rather than unbounded whole-file buffering. Data is written to a unique temporary file in the destination filesystem and atomically renamed only after a complete successful write. Interrupted reads, failed writes, and destination failures remove temporary data and do not replace a previously valid cached artifact.

### Archive extraction

Archive member names, types, and link targets are validated before extraction. Absolute paths, parent traversal, and links capable of escaping the destination are rejected. Extraction occurs only after image verification and cannot modify files outside the selected root.

A/B activation continues to preserve the previous verified slot until the new slot and bootloader configuration pass validation.

## BtrMind Runtime Safety

### Configuration

Configuration is validated during startup and before CLI operations report success. Validation includes nonzero polling intervals, finite and ordered thresholds, bounded learning parameters, valid retention counts, and usable target paths. Invalid persisted model state is rejected or reset with a clear warning rather than causing indexing failures or invalid learning behavior.

### Privilege model

The shipped unprivileged systemd service is monitor-only by default. Actions requiring root, including filesystem balance, cross-user cache deletion, and privileged snapshot deletion, require an explicit privileged invocation. The service configuration and documentation must agree about this boundary. Dry-run mode performs no destructive command.

### Action and learning outcomes

Failed cleanup commands produce failed action outcomes. They are not included in blanket success counts or rewarded as successful cleanup. Manual cleanup reports partial or complete failure to its caller.

### Asynchronous execution and persistence

Blocking subprocess execution does not occupy Tokio asynchronous worker threads. Model and configuration writes use temporary files and atomic replacement so interruption does not leave truncated valid-looking state. Persisted vector lengths and numeric values are checked before use.

## Test Design

Every defect repair starts with a focused regression test that fails on the original implementation.

Installer tests simulate non-zero exits and verify immediate termination of partitioning, formatting, and bootloader sequences. Input tests include overflow, invalid targets, and cleanup failures.

Image tests cover absent and incorrect digests, interrupted downloads, failed writes, atomic cache preservation, absolute and parent-traversal archive members, symlink escapes, and verified successful installation.

BtrMind tests cover invalid configuration, unprivileged destructive-action refusal, failed action outcomes, corrupt persisted state, atomic writes, dry-run behavior, and asynchronous execution.

GRUB tests provide a controlled fake `grub-editenv` and controlled bootloader paths. They do not depend on host GRUB installation.

Relevant behavior from obsolete skipped Python-installer tests is ported to the Rust installer and its integration tests. Obsolete tests are removed only after equivalent current coverage exists. Safety tests are never disabled to obtain a green suite.

Development test dependencies, including `pytest` and `toml`, are declared in project configuration so a clean checkout has a reproducible test setup.

## Required Verification

Local source gates:

```bash
just ci
uv run --with pytest --with toml python -m pytest
cargo fmt --all -- --check
```

The Python command may be replaced by the project's documented reproducible development environment once dependency configuration is updated. The suite must finish with no failures and no unexpected skips. Changed shell scripts must pass `bash -n` and ShellCheck when ShellCheck is available.

Real CLI smoke tests exercise dry-run and failure paths. Tests never target host block devices.

Image certification uses the Dagger pipeline with a rootful container runtime to build stage4, SquashFS, QCOW2, and ISO artifacts. Disposable VM tests verify unencrypted and encrypted boot, login, `systemd-logind`, COSMIC greeter, networking, and update/rollback behavior. Installer tests use only disposable loop-backed or VM disks.

A/B certification covers successful update, interrupted or invalid update preservation, failed-new-root recovery, and rollback. Artifact checksums, commands, and observed results are recorded in the repository's status evidence.

## Documentation

`STATUS.md`, README instructions, BtrMind service documentation, and test documentation are reconciled with implemented behavior. Historical claims about missing ISO support and empty COSMIC overlays are removed or clearly marked as historical. Documentation identifies required image verification and the privileged cleanup boundary.

## Production-Ready Gate

RegicideOS is production ready only when:

- No confirmed critical or high-severity correctness or security defect remains open.
- All source quality gates and regression tests pass.
- No unexpected skipped test hides required safety coverage.
- Real command-line failure and dry-run behavior has been exercised.
- OS artifacts build and disposable VM boot/update/rollback checks pass.
- Documentation matches the verified result.

If rootful container, QEMU, firmware, encryption, or other infrastructure is unavailable, the corresponding certification item remains an explicit blocker. Source-only success is not represented as full production certification. Bare-metal installation requires separate hardware evidence and is not inferred from VM success.

## Safety and Change Management

Changes are small, test-first, and limited to the owning subsystem. Existing user work is preserved. Destructive integration tests use disposable devices only. Commits are grouped by coherent fixes with their regression tests. No external deployment, real disk operation, or irreversible release action occurs without explicit user approval at that step.
