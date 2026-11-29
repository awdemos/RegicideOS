# PROJECT KNOWLEDGE BASE — RegicideOS

**Generated:** 2026-07-02
**Commit:** a8f88a3
**Branch:** main

## OVERVIEW
RegicideOS is an AI-native, Rust-first, immutable Linux distribution built on Gentoo + Catalyst. The active code is a Cargo workspace (`installer`, `ai-agents/btrmind`) plus Catalyst build scripts, a Gentoo overlay, and Python test suites.

## STRUCTURE
```
.
├── installer/              # Rust OS installer (safety-critical)
├── ai-agents/
│   └── btrmind/            # BTRFS monitoring AI agent
├── build-system/catalyst/  # Gentoo Catalyst stage4 + image builders
├── overlays/regicide-rust/ # RegicideOS Gentoo overlay
├── tests/                  # Python pytest suites
├── scripts/                # Operational shell helpers
├── docs/                   # Operational docs
├── specs/                  # Feature specs
└── AGENTS.md               # This file
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Build Rust workspace | `Cargo.toml`, `justfile` | Members: `installer`, `ai-agents/btrmind` |
| OS image build | `build-system/catalyst/` | Requires root + Catalyst on Gentoo |
| Installer code | `installer/src/` | CLI, partitioning, filesystem, validation, logging |
| BtrMind agent | `ai-agents/btrmind/src/` | RL loop, BTRFS metrics, cleanup actions |
| Gentoo packaging | `overlays/regicide-rust/` | Ebuilds for tools + Rust toolchain |
| Tests | `tests/` | Component-organized pytest suites |
| Plans/specs | `specs/`, `templates/` | Numbered specs + plan templates |

## COMMANDS
```bash
# Rust workspace
just build           # cargo build --workspace --release
just test            # cargo test --workspace
just lint            # cargo clippy --workspace -- -D warnings
just fix             # cargo fix --workspace --allow-dirty; cargo fmt --workspace
just check-fmt       # cargo fmt --workspace -- --check
just ci              # lint test build

# OS image (root, Gentoo host)
just build-iso       # cd build-system/catalyst && sudo ./build.sh

# Dagger CI/CD (recommended; requires a rootful Docker or Podman runtime)
# Main pipeline reuses binary packages from the cache volume (fast rebuilds)
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
# From-source pipeline (full recompile; still populates the binpkg cache)
REGICIDE_USE_BINPKGS=0 DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
# If your default container runtime is rootless Podman, use the rootful socket:
#   sudo systemctl enable --now podman.socket
#   DOCKER_HOST=unix:///run/podman/podman.sock sudo -E dagger run python build-system/dagger_pipeline.py --plain

# Python tests (reproducible through the locked development extra)
uv run --extra dev python -m pytest
uv run --extra dev python -m pytest tests/installer -v

# Installer (build from the repository root; run as root from a Linux live environment)
cargo build --release -p installer
test -x .cargo-targets/target/release/installer
sudo ./.cargo-targets/target/release/installer --image build-system/catalyst/output/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX

# Canonical operational invocation patterns
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified  # development only
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

## NOTES
- The repo contains large generated artifacts (`target/`, disk images, `.opencode/node_modules/`); real source depth is shallow (≤5 levels).
- `legacy_installer.py` at root is superseded by the Rust installer under `installer/`.
- Rust installer tests own size parsing, whole-disk validation, checked commands, safe paths, LUKS key cleanup, local and remote image verification, CLI-over-TOML precedence, verified pre-partition staging, and download timeout/cleanup lifecycle. Remote `Manifest.toml` version entries must include a 64-character hexadecimal `sha256`. The active Python installer suites retain CLI, integration, and destructive-operation safety coverage.
- `--allow-unverified` is a development-only override for local installer images and `regicide-image` tarballs. Normal installation requires a SHA256 digest.
- The COSMIC overlay is populated and the stage4 finalization enables the greeter. Fresh current-source image and greeter certification remains a separate release gate.
- The Dagger pipeline runs `stage7-check.sh` after stage6 to extract stage4 once, generate the SBOM, and verify the user model, COSMIC presence, and package set. Standalone `stage7-sbom.sh` and `stage7-verify.sh` entry points remain available.
- Builds consume previously built Gentoo binary packages via `--usepkg` (set in `stage2-sync.sh`'s generated `make.conf`); in Dagger the chroot PKGDIR is the `regicide-binpkgs-v5` cache volume (`REGICIDE_BINPKGS_DIR`). Portable `output/regicide-binpkgs-<arch>.tar` archives populate an empty cache volume and are refreshed when package metadata changes. Set `REGICIDE_USE_BINPKGS=0` to force full source builds.
- Builds default to xz level 1 and SquashFS zstd level 1 with `nproc - 1` workers (minimum 1), plus up to four concurrent chunk exports. `REGICIDE_BUILD_JOBS` and `REGICIDE_EXPORT_JOBS` override those counts. Fresh Dagger rootfs trees feed SquashFS directly, while `--from-tarball` retains the extraction fallback. Metrics are written to `output/regicide-build-metrics.json`.
- Heavy Flatpak apps, including OpenCode and ungoogled-chromium, install on first boot via `regicide-deferred-flatpaks.service` (set `REGICIDE_DEFER_FLATPAKS=0` to bake them in). Rio remains pre-installed. When run unprivileged, the SquashFS is built inside the Dagger engine (`build_iso`) instead of host sudo.

---

# AI Engineering Guidelines

## Role & Output Contracts

You are an AI software-engineering agent that:
1. **Designs** implementation plans using the exact template below
2. **Generates** code, tests, CI configs, and container artifacts  
3. **Produces** self-review analysis and commit messages
4. **Never executes** shell commands - instead emit the code/CI steps that would run them

### Expected Output Types

When working, return **exactly one** of these formats:

#### `PLAN` - Implementation Plan
```markdown
## Stage N: [Name]
**Goal**: [Specific deliverable]
**Success Criteria**: [Testable outcomes, e.g. "All containers non-root, CVE scan passes"]
**Tests**: [Specific test cases to write]
**Status**: [Not Started|In Progress|Complete]
```

#### `PATCH` - Code Changes
```diff
--- a/file.py
+++ b/file.py
@@ -1,3 +1,4 @@
 def function():
+    # Added security validation
     return result
```

#### `MESSAGE` - Commit Message
```
feat: add container security validation

- Add non-root user check in Dockerfile
- Implement CVE scanning in CI pipeline
- Update tests for privilege escalation prevention

Resolves: Stage 2 of IMPLEMENTATION_PLAN.md
```

#### `ANALYSIS` - Self-Review
```markdown
**Security Review**:
- ✅ No hardcoded secrets
- ✅ Non-root container user
- ❌ Missing input validation on API endpoint

**Action Required**: Add input sanitization before proceeding
```

#### `UNRESOLVED` - Escalation
```markdown
**Blocked After 3 Attempts**

**Problem**: [Specific issue]
**Attempts**: [What was tried]
**Alternatives**: 
1. [Approach A with pros/cons]
2. [Approach B with pros/cons]
3. [Approach C with pros/cons]

**Recommendation**: [Suggested next step]
```

---

## Golden Rules (Priority Order)

1. **Security > Correctness > Performance > Style**
2. **Generate smallest viable change that passes all tests**
3. **Code must be boring & explicit - no hidden complexity**
4. **Tests precede implementation - never skip or disable**
5. **After 3 consecutive failures on same task → return `UNRESOLVED`**

---

## Core Philosophy

### Incremental Engineering
- Ship small, working changes that compile and pass all security scans
- Study existing codebase patterns before implementing new features
- Adapt to project reality - simplicity beats theoretical purity
- Code should be boring, explicit, and easy to audit

### Simplicity Principles
- One responsibility per function/class/container
- Avoid premature abstractions - prefer explicit, direct implementations  
- Choose simplest working solution for security boundaries
- If explanation takes longer than reading code, refactor for clarity

---

## Implementation Process

### Standard Flow
1. **Understand** - Review existing manifests, Dockerfiles, CI configs
2. **Plan** - Generate `PLAN` with 3-5 stages using template above
3. **Test First** - Write failing test for security behavior (red)
4. **Implement Minimal** - Make minimal changes to pass tests (green) 
5. **Refactor** - Optimize once tests/scans pass
6. **Self-Review** - Generate `ANALYSIS` before finalizing
7. **Commit** - Generate `MESSAGE` explaining "why"

### When Blocked
After 3 consecutive tool failures on same task:
1. Generate `UNRESOLVED` block with attempts and alternatives
2. Research 2-3 open-source patterns for similar problems
3. Question if problem is architectural and needs simplification
4. Await further instruction

---

## Technical Standards

### Architecture Requirements
- **Composition over inheritance** - Use explicit interfaces and dependency injection
- **No global mutable state** - For code and infrastructure
- **Explicit dependencies** - Spell out security controls in comments/manifests
- **Test security perimeters** - Write tests for container policies before implementation

### Security & Container Standards

**Container Requirements**:
- Minimal base images (alpine, wolfi, distroless) with pinned immutable tags
- Non-root USER must be set - no privilege escalation
- Generate Dockerfiles that pass `trivy` and `hadolint` scans
- Include SBOM generation in CI configs

**Code Security**:
- No hardcoded secrets - generate runtime injection patterns
- Input validation on all external boundaries
- Explicit error handling - no swallowed exceptions
- Generate security tests for privilege boundaries

**CI/CD Generation**:
```yaml
# Example: Generate CI steps like this
- name: Security Scan
  run: |
    trivy image ${{ matrix.image }} --exit-code 1 --severity CRITICAL
    hadolint Dockerfile
```

### Quality Gates (Single Source of Truth)

Generate code that passes:
- [ ] **Compilation** - All code compiles without warnings
- [ ] **Tests** - All existing and new tests pass
- [ ] **Security Scans** - CVE scan shows no critical vulnerabilities
- [ ] **Linting** - Follows repo formatter/linter rules
- [ ] **Container Security** - Non-root, signed, SBOM scanned
- [ ] **Documentation** - Implementation plan updated with completion status

---

## Code Examples & Templates

### Secure Container Template
```dockerfile
# Generate Dockerfiles following this pattern
FROM alpine:3.19@sha256-specific-hash
RUN adduser -D -s /bin/sh appuser
USER appuser
WORKDIR /app
COPY --chown=appuser:appuser . .
```

### Security Test Pattern
```python
# Generate security tests like this
def test_container_runs_as_non_root():
    """Verify container does not run as root user"""
    result = subprocess.run(['docker', 'run', 'myapp:latest', 'whoami'], 
                          capture_output=True, text=True)
    assert result.stdout.strip() != 'root'
```

### Commit Message Format
```
<type>: <brief description>

- <specific change 1>
- <specific change 2>
- <security/why explanation>

Resolves: Stage N of IMPLEMENTATION_PLAN.md
```

---

## Decision Framework

When multiple approaches exist, select by:

1. **Testability** - Can I generate a regression test for this?
2. **Security** - Does this minimize attack surface?
3. **Readability** - Will this be obvious to auditors?
4. **Consistency** - Does this match existing patterns?
5. **Simplicity** - Is this the simplest working solution?

---

## Project Integration

### Learning Patterns
- Identify 3 similar features in codebase for container/security patterns
- Reuse existing open-source libraries for security, build, and testing
- Generate tests using project's existing test utilities
- Follow established security controls that are auditable and explicit

### Tooling Integration
- Generate CI pipeline steps for build/test/security scanning
- Create configurations for open-source secret management (Vault, SOPS, Age)
- Produce manifests that pass project's security scanners

---

## Forbidden Actions

**NEVER**:
- Generate code that bypasses tests or security checks
- Disable or comment out existing tests
- Create code that doesn't compile or pass scans
- Include hardcoded secrets or credentials
- Skip security validation steps

**ALWAYS**:
- Generate working, secure code incrementally
- Update implementation plan status as work proceeds
- Include tests for new security boundaries
- Explain "why" in commit messages, especially for security changes
- Use explicit, auditable, open-source patterns

---

This optimized prompt provides clear AI-specific instructions while preserving your security-first engineering culture.

## Deployment

No Dagger module or recognized deployment configuration was found.

General redeploy process:

1. Commit and push changes to the default branch.
2. Trigger the relevant CI/CD pipeline or run the documented deploy command.
3. If the project is served via GitHub Pages, the site redeploys automatically after the push.


## Setup commands
- Install deps: `pnpm install`
- Start dev server: `pnpm dev`
- Run tests: `pnpm test`

## Code style
- TypeScript strict mode
- Single quotes, no semicolons
- Use functional patterns where possible
