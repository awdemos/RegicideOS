# Design: RegicideOS README branding and writing style

Date: 2026-11-27

Authority: owner request on 2026-11-27 to apply the regicideos.com branding guidelines and writing style to the RegicideOS README, using the same treatment specified for RegicideOSArch: sparser of edge cases and architecture detail, benefit-first, and inclusive of regicideDB, the shared Dagger build system, and the security-focused approach.

Scope: `README.md` in the `awdemos/RegicideOS` repository only. No source code, build scripts, tests, site files, DNS, provider, or deployment changes.

## Goals

1. Rewrite the README in the established regicideos.com voice: concise, plain, benefit-first, built in the open, and careful about what is verified.
2. Remove the architecture component table, directory-layout block, key-design-decisions list, and non-safety edge-case exposition that dominate the current document.
3. Keep every command block and every table that remains outside the removed architecture section. Tighten headings and surrounding prose, not the commands themselves.
4. Add clear, truthful sections on the shared Dagger/Catalyst build system across RegicideOS and RegicideOSArch, the role of regicideDB, and the security-focused approach with explicit status gates.
5. Preserve the existing technical badge row and all release/status links.

## Non-goals

- Rewriting build scripts, pipelines, installer code, or tests.
- Making claims about hosted services, billing, a public API endpoint, disposable OS-image certification, or bare-metal installation.
- Changing the project identity: Gentoo-based RegicideOS remains the primary distribution, with Rust-first and AI-native direction.
- Removing safety-critical notes needed to use commands correctly or avoid unverified images.
- Touching `STATUS.md`, `AGENTS.md`, or any other repository file.

## Source style

The regicideos.com visual and editorial identity is the authority:

- Near-black, square-cornered, hairline-grid, restrained red signal.
- Monospace micro-labels and short uppercase eyebrow lines.
- Plain, declarative sentences. Benefits before mechanisms.
- "Built in the open" and "Keep the receipts" are used sparingly, at most once each.
- No emoji in headings. No em dashes in new prose. No decorative `---` separators in new prose.
- Claims are bounded by what can be built, booted, read, or tested. Plans are labelled as plans.

## Target structure

1. **Header** — Plain centered title, one-line tagline, `Converge and conquer.`, compact development status, latest release link, existing badges, and plain text navigation links. No emoji and no decorative separators.
2. **Why RegicideOS** — Replaces the current motivation, core principles, architecture, and key design decisions. Benefits: Gentoo stage4 with COSMIC, read-only Btrfs root, offline-verified atomic updates and rollback, Rust-first migration, AI-native direction, Dagger caching. State plainly that full production certification is not claimed.
3. **One family, one build system** — RegicideOS is the primary Gentoo base; RegicideOSArch is the faster Arch variant with WSL and ARM64 paths; regicideDB is the Turso-backed per-agent database and audit substrate. Dagger is the shared, repeatable build discipline. Catalyst and Dagger produce the stage4, SquashFS, QCOW2, and ISO artifacts. Published images carry SHA256 checksums.
4. **Security is a practice** — Name real mechanisms: immutable Btrfs root, snapshot and rollback tooling, SHA256-verified images and installer preflight, staging and validated archive extraction, monitor-only BtrMind defaults, rootless container direction. State plainly that final security review, disposable OS-image certification, fresh current-source image certification, and bare-metal installation are not claimed. Link `STATUS.md`.
5. **Install and build** — Keep all existing installation commands, dependencies, Catalyst and Dagger build commands, QCOW2 commands, ISO reassembly and flashing commands, bare-metal installer commands, configuration commands, and agent procedures. Tighten notes into short lines beside the command they affect.
6. **Operate** — Keep all maintenance and verification commands if present. Tighten prose only.
7. **Roadmap, Contributing, License** — Keep content and all tables, remove emoji and decorative separators, keep links.

Removed from the README: the architecture component table, directory-layout block, key-design-decisions list, the long troubleshooting narrative, and other non-safety edge-case exposition. Safety-critical notes (rootless Podman bridge limitation, `mksquashfs` requirement, `.img` is not a bootable USB image, checksum requirement, LUKS passphrase and newline warning, development-only `--allow-unverified`, BtrMind monitor-only default) are retained in compact form.

## Language rules

- Short sentences, active voice, no filler.
- Uppercase micro-labels instead of emoji headings.
- No em dashes in new or rewritten prose.
- "Turso" not "SQLite" when naming regicideDB storage.
- No "unlimited", no PostgreSQL wire protocol, no `psql`, no simulated persistence, no public-endpoint or live-billing claims.
- Every absolute claim must be supported by the current README, `STATUS.md`, or existing release links.

## Verification

1. `git diff --check` passes.
2. A markdown check confirms:
   - no emoji characters in headings;
   - no architecture component table, directory-layout block, or key-design-decisions list remain;
   - no em dash appears in the rewritten README;
   - every command fence from the original README is still present, counted by fenced code blocks whose contents contain a shell or PowerShell command;
   - every table from the original README outside the removed architecture section is still present.
3. Manual read-through against `STATUS.md` confirms no unsupported security, certification, or bare-metal claim.
4. No commit or push beyond the local repository unless the owner explicitly authorizes it.

## Success criteria

- The README reads as a sparse, benefit-first public project page in the site voice.
- All non-architecture commands and tables survive the rewrite.
- regicideDB, the shared Dagger build system, and the security-focused approach are each explained in the README.
- The source repositories and deployment state remain unchanged.
