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
- Heavy Flatpak apps, including OpenCode and ungoogled-chromium, install on first boot via `regicide-deferred-flatpaks.service` (set `REGICIDE_DEFER_FLATPAKS=0` to bake them in). Rio is not pre-installed. When run unprivileged, the SquashFS is built inside the Dagger engine (`build_iso`) instead of host sudo.

## CI policy

Never use GitHub Actions in this project. Do not create or commit `.github/workflows/` files, ever. If automation is needed, run it locally.
