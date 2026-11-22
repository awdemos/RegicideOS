# BtrMind Agent Knowledge Base

**Scope**: `ai-agents/btrmind/`

## OVERVIEW
AI-powered BTRFS storage monitoring daemon using a small reinforcement-learning loop (Candle DQN) to choose cleanup actions. The shipped configuration and systemd service are monitor-only by default; real cleanup requires explicit root invocation and `dry_run = false`.

## STRUCTURE
```
ai-agents/btrmind/
├── src/
│   ├── main.rs      # CLI, agent loop, commands
│   ├── config.rs    # TOML configuration
│   ├── btrfs.rs     # Filesystem metrics collection
│   ├── learning.rs  # DQN / experience replay
│   ├── actions.rs   # Cleanup action executor
│   └── process.rs   # Async subprocess and timeout boundary
├── config/btrmind.toml          # Source template installed as /etc/btrmind/config.toml
├── systemd/btrmind.service      # Monitor-only service unit
├── install.sh                   # Systemd install helper
└── test_btrmind.sh              # Build + smoke tests
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Add a CLI command | `src/main.rs` | Extend `Commands` enum and match arm |
| Change learning behavior | `src/learning.rs` | DQN, reward, exploration rate |
| Add a cleanup action | `src/actions.rs` | Add to `Action` enum and executor |
| Change thresholds/defaults | `config/btrmind.toml` | Source template; runtime path is `/etc/btrmind/config.toml` |
| Systemd hardening | `systemd/btrmind.service` | Memory cap 512M, CPU 20%, `ProtectSystem=strict`, dry-run execution |

## CONVENTIONS
- Crate `btrmind`; binary `btrmind`.
- Async Tokio runtime.
- Binary install path: `/usr/bin/btrmind`; config path default: `/etc/btrmind/config.toml`.
- Service default: `/usr/bin/btrmind --dry-run --config /etc/btrmind/config.toml run` as the unprivileged `btrmind` user.
- System commands use the asynchronous `process.rs` boundary with deadlines and child termination on timeout.
- Tracing for logs; `anyhow` for errors.
- Model path default: `/var/lib/btrmind/model.safetensors`.

## ANTI-PATTERNS
- **Use dry-run for tests and service defaults**: real cleanup must be deliberate, use `dry_run = false`, and run as explicit root.
- **Do not leave TODOs without tracking**: existing `TODO` markers in `main.rs` and `btrfs.rs` need issues or resolution.
- **Avoid `#[allow(dead_code)]` without justification**: three current suppressions should be wired, removed, or documented.
- **Do not hardcode credentials or host paths in error output**: use the parent sanitizer patterns.

## COMMANDS
Run build and installation commands from the repository root. Cargo places release binaries under `.cargo-targets/target/release/` according to `.cargo/config.toml`.

```bash
cargo build --release -p btrmind
test -x .cargo-targets/target/release/btrmind
cargo test -p btrmind
uv run --extra dev python -m pytest
btrmind --dry-run --config /etc/btrmind/config.toml analyze
btrmind --dry-run --config /etc/btrmind/config.toml cleanup
sudo ai-agents/btrmind/install.sh

# Canonical RegicideOS operational patterns
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified  # development only
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

For real cleanup, first set `dry_run = false` in `/etc/btrmind/config.toml` and review every enabled action. Local image installs require a 64-character hexadecimal SHA256 digest unless the development-only `--allow-unverified` override is used. Remote installer `Manifest.toml` version entries require `sha256`. Installer staging and verification precede partitioning. `regicide-image` archive extraction uses numeric owners, path and link containment checks, same-filesystem staging, and transactional handoff with rollback.
