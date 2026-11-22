# Test Suite Knowledge Base

**Scope**: `tests/`

## OVERVIEW
Cross-component Python pytest suites for the installer, BtrMind agent, and ISO build pipeline. Tests are split by component and risk level.

## STRUCTURE
```
tests/
├── installer/
│   ├── integration/          # Workflow / error-handling mocks
│   ├── safety/               # Destructive-operation guards
│   └── test_rust_cli.py      # Rust CLI and validation smoke tests
├── btrmind/
│   ├── unit/                 # Core agent logic
│   ├── integration/          # Integration behavior
│   └── safety/               # Safety boundaries
├── iso/
│   ├── unit/                 # ISO build/config validation
│   ├── integration/          # ISO integration
│   ├── safety/               # ISO safety
│   └── validation/           # Validation gates
├── run-installer-tests.sh    # Runner for installer suite
├── run-iso-tests.sh          # Runner for ISO suite
└── test-btrmind-integration.sh # Root/BTRFS integration runner
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Add installer unit test | `installer/src/` | Keep current Rust behavior in `#[cfg(test)]` modules; run `cargo test -p installer` |
| Add installer Python safety check | `tests/installer/` | Cover active CLI, integration, and safety behavior; do not test the superseded Python installer |
| Add destructive-op safety check | `tests/installer/safety/` | Mock all disk writes; never touch real block devices |
| Add ISO build test | `tests/iso/unit/` | Test spec/config parsing, not actual image builds |
| Add BtrMind safety check | `tests/btrmind/safety/` | Focus on dry-run and action allowlisting |
| Run all installer tests | `uv run --extra dev python -m pytest tests/installer -v` | Uses the locked development dependencies |

## CURRENT INSTALLER COVERAGE
Rust tests under `installer/src/` are responsible for overflow-safe size parsing, whole-disk target validation, checked external commands, safe path handling, LUKS key cleanup, local and remote image digest verification, CLI-over-TOML precedence, verified staging before partitioning, and download timeout, interruption, replacement, and cleanup behavior. Remote `Manifest.toml` version entries require a valid `sha256` digest. The Python installer suite continues to exercise Rust CLI validation and active integration and destructive-operation safety checks. The deleted `tests/installer/unit/test_config_validation.py` and `test_disk_operations.py` files targeted the superseded Python installer and only skipped; they were not active safety coverage.

## CONVENTIONS
- Python pytest for all Python suites; Rust unit tests live beside the Rust implementation.
- Tests are organized by component, then by level: `unit/`, `integration/`, `safety/`, `validation/`.
- Destructive operations are mocked with `unittest.mock`, fake disk images, and temporary files.
- Safety tests have highest priority and must pass before production use.

## ANTI-PATTERNS
- **Never run tests against real block devices**: all disk/partition tests must use mocks or loop-file fakes.
- **Never disable a failing safety test**: fix the guard or the test; do not skip.
- **Do not add tests that require root unless they are in `*integration*` runners**: keep unit tests hermetic.
- **Do not assert on exact binary paths that vary by host**: validate behavior, not environment specifics.

## COMMANDS
```bash
uv run --extra dev python -m pytest                         # complete Python suite
uv run --extra dev python -m pytest tests/installer -v      # installer Python suite
uv run --extra dev python -m pytest tests/btrmind/          # BtrMind Python suite
uv run --extra dev python -m pytest tests/iso/              # ISO Python suite
cargo test -p installer                                     # Rust installer behavior
cargo test -p btrmind                                       # Rust BtrMind behavior
./tests/run-installer-tests.sh                              # runner wrapper
./tests/run-iso-tests.sh                                    # runner wrapper
./tests/test-btrmind-integration.sh                         # root/BTRFS integration
```
