# BtrMind: AI-Powered BTRFS Storage Monitoring

BtrMind is a Rust storage monitoring agent for RegicideOS. It collects BTRFS and filesystem metrics, selects actions through a small reinforcement-learning loop, and supports explicitly privileged cleanup. The shipped configuration and systemd service are monitor-only by default.

## Current behavior

- Collects disk usage, free space, metadata usage, and fragmentation metrics.
- Supports temporary-file cleanup, compression, metadata balance, and snapshot cleanup when actions are deliberately enabled outside dry-run mode.
- Validates runtime configuration before starting monitoring or cleanup.
- Uses asynchronous subprocesses with operation deadlines. A child that exceeds its deadline is terminated instead of blocking the Tokio worker.
- Skips cleanup execution and learning updates in dry-run mode.
- Reports unsuccessful actions and failed cleanup commands instead of treating them as successful outcomes.

Dry-run is the safe default for the installed service, not a claim that every manually constructed configuration is non-destructive. The CLI `--dry-run` flag can enable dry-run mode but cannot disable `dry_run = true` from the configuration file.

## Installation

Prerequisites:

- Rust 1.70 or newer with Cargo
- Linux with systemd
- BTRFS for BTRFS-specific metrics and actions
- Root access for installation and real cleanup

Build and install:

```bash
git clone https://github.com/awdemos/RegicideOS.git
cd RegicideOS
cargo build --release -p btrmind
test -x .cargo-targets/target/release/btrmind
sudo ai-agents/btrmind/install.sh
```

The build and test assertion use the target directory from `.cargo/config.toml`. The install script resolves the repository root from its own location, so it can also be invoked through an absolute path from another working directory.

The installer places the binary at `/usr/bin/btrmind`, installs the source template `config/btrmind.toml` as `/etc/btrmind/config.toml` if no runtime configuration exists, and installs the systemd unit. All runtime commands use `/etc/btrmind/config.toml`.

Start the monitor-only service:

```bash
sudo systemctl enable --now btrmind
sudo systemctl status btrmind
sudo journalctl -u btrmind -f
```

Its command is:

```bash
btrmind --dry-run --config /etc/btrmind/config.toml run
```

The service runs as the unprivileged `btrmind` user with `--dry-run`. The shipped TOML template also sets `dry_run = true`.

## Manual analysis and cleanup

Safe analysis and cleanup rehearsal:

```bash
btrmind --dry-run --config /etc/btrmind/config.toml analyze
btrmind --dry-run --config /etc/btrmind/config.toml cleanup
```

Real cleanup is destructive and requires both root and an explicit configuration change. After reviewing the enabled actions and setting `dry_run = false` in `/etc/btrmind/config.toml`, run:

```bash
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

Add `--aggressive` after `cleanup` to include compression and metadata balance in addition to temporary-file and snapshot cleanup. Non-root destructive invocations are rejected when actions are enabled.

Other commands:

```bash
btrmind --dry-run --config /etc/btrmind/config.toml stats
btrmind --dry-run --config /etc/btrmind/config.toml config
```

## Configuration

Edit `/etc/btrmind/config.toml`:

```toml
[monitoring]
target_path = "/"
poll_interval = 60
trend_analysis_window = 24

[thresholds]
warning_level = 85.0
critical_level = 95.0
emergency_level = 98.0

[actions]
enable_compression = true
enable_balance = true
enable_snapshot_cleanup = true
enable_temp_cleanup = true
temp_paths = ["/tmp", "/var/tmp", "/var/cache", "/home/*/.cache"]
snapshot_keep_count = 10

[learning]
model_path = "/var/lib/btrmind/model.safetensors"
model_update_interval = 3600
reward_smoothing = 0.95
exploration_rate = 0.1
learning_rate = 0.001
discount_factor = 0.99

# Keep true for monitor-only operation.
dry_run = true
```

Configuration validation rejects invalid threshold ordering, non-finite or out-of-range learning values, zero polling or trend intervals, zero snapshot retention, and missing monitoring paths. Configuration and model writes use atomic persistence.

## RegicideOS operational command patterns

Run image installation and real cleanup as root. Replace placeholder paths, digests, and devices with reviewed values.

```bash
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

`--allow-unverified` is **development-only**. Normal image installation requires a 64-character hexadecimal SHA256 digest. Remote installer `Manifest.toml` version entries must include `sha256`. The installer stages and verifies images before partitioning. `regicide-image` uses numeric-owner extraction, rejects unsafe archive members and escaping links, and hands off staged content transactionally on the destination Btrfs filesystem.

## Development

Project structure:

```text
btrmind/
├── src/
│   ├── main.rs          # CLI, monitoring loop, privilege checks
│   ├── config.rs        # Configuration validation and atomic writes
│   ├── btrfs.rs         # BTRFS monitoring and metrics
│   ├── learning.rs      # Reinforcement learning and model persistence
│   ├── actions.rs       # Cleanup actions and outcome reporting
│   └── process.rs       # Async subprocess and timeout boundary
├── config/btrmind.toml  # Source template, installed as config.toml
├── systemd/btrmind.service
└── install.sh
```

Run source tests and safe smoke commands:

```bash
cargo test -p btrmind
btrmind --dry-run --config /etc/btrmind/config.toml analyze
btrmind --dry-run --config /etc/btrmind/config.toml cleanup
```

From the repository root, the complete Python suite uses the locked development extra:

```bash
uv run --extra dev python -m pytest
```

Passing source tests does not certify a newly built OS image, disposable VM update and rollback, or bare-metal installation. Those remain separate release gates.

## License and support

GPL-3.0. See [LICENSE](../../LICENSE).

- [RegicideOS Handbook](../../Handbook.md)
- [GitHub Issues](https://github.com/awdemos/RegicideOS/issues)
- [GitHub Discussions](https://github.com/awdemos/RegicideOS/discussions)
