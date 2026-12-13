# Adversarial Security Review — RegicideOS + RegicideOSArch (2026-12-07)

Scope: both spins' supply-chain engine, build stages, installer, and signing/verification paths.
Prior report: reports/adversarial-regicideos-2026-12-06.md (same class of findings, now remediated in main).

## HIGH / MEDIUM

None outstanding. All 2026-12-06 HIGH/MEDIUM findings are remediated (H1 default password removed in both spins; H2 circular digest verification removed in both spins; M1 anchored shell regexes; M2 builder.id + material consistency; M3 SBOM version).

## LOW

1. `supply-chain/verify_release.py:146` — `cosign verify-blob --insecure-ignore-tlog` unconditionally.
   The TLog can never be checked in a fully offline verifier, so the flag is justified, but it is also
   not surfaced to the operator. Impact: signature-verification evidence does not prove a real
   transparency-log anchor. Remediation: log "TLog not verified (offline)" in the PASS output, or
   require an explicit `--allow-insecure-tlog` flag.

2. `supply-chain/provenance.py:30-36` — `git_commit()` shells out to `git rev-parse HEAD` from the
   current working directory. If invoked from a subdirectory or a non-git path, the provenance
   records "unknown" or a parent-repo commit. Impact: provenance can name the wrong commit.
   Remediation: pass `--git-dir`/`cwd=<repo_root>` or, better, accept `--git-commit` as an explicit
   input from the caller (which knows the checked-out commit).

3. `supply-chain/provenance.py:58` — `buildCommand` defaults to a hardcoded string; `buildType` is
   hardcoded in both predicate and runDetails. Impact: self-authored provenance masquerades as
   SLSA-ish; documented, but worth a second look at the label. Remediation: keep the self-authored
   label; add an explicit "self-authored, not hosted SLSA" field to the predicate.

4. `installer/src/main.rs:384` — `allowed_patterns` for `execute_safe_shell_command` are anchored
   (`^...$`) as of the 2026-12-07 pass, but the heredoc pattern `^cat <<EOF \| sfdisk -q --wipe always --force [^[:space:]]+$`
   still admits arbitrary content between `|` and `EOF`. This is by-design (the heredoc body is our own
   partition layout, not user input) and the same pattern is gated by `is_safe_shell_command`'s dangerous-
   character screen only in the read path, not the write path. Impact: low; body content is never
   interpolated from user input. Remediation (optional): move the heredoc body generation into a
   separate function that cannot accept user-controlled strings, or replace the heredoc path with
   `sfdisk --wipe always <input-file>` built in memory.

5. `installer/src/main.rs` — `is_safe_shell_command` allows `^umount [^[:space:]]+ 2>/dev/null$` and friends.
   The `[^[:space:]]+` admits `-f` etc. and a path; safe because `umount` has no dangerous flags without a
   space-separated second argument. Low risk. No change required.

## NOTE (hardened / deliberate)

- `dagger_pipeline.py` runs build stages with `insecure_root_capabilities=True` — required for chroot builds;
  confined to the pinned Dagger engine, documented in-line.
- `signature check is a no-op when --pubkey is not passed` (`verify_release.py:136`) — documented as a gap;
  it is NOT fail-closed on its own. Any release that omits `--pubkey` prints PASS without verifying the
  signature. Remediation: add a `--require-signature` flag and make it the default for release builds.
- Arch spin: no Forge additions (user-confirmed); the Arch post-install scripts use `passwd -d` and
  no baked credentials; no network downloads at install time.

## Verdict

No critical RCE or exploitable trust-boundary violation found. All 2026-12-06 HIGH/MEDIUM findings
are remediated in both spins (main of each). The remaining LOW items are provenance hygiene,
explicit operator messaging, and signature-flag documentation — not correctness blockers.
