# RegicideOS Production Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harden the installer, image updater, and BtrMind agent, make their tests reproducible and hermetic, and establish evidence-backed OS release gates.

**Architecture:** Preserve the current Rust installer, Python update package, and Rust BtrMind binary. Add narrow checked-command, secure-download, archive-extraction, validation, subprocess, and atomic-write helpers, then call them from the existing orchestration. Validate locally first and use only disposable VM or loop-backed devices for destructive integration tests.

**Tech Stack:** Rust 2021, Tokio, anyhow, Python 3.12+, pytest, tarfile, systemd, Dagger, QEMU.

---

## File Map

- `pyproject.toml`, `uv.lock`: reproducible Python development dependencies.
- `installer/src/lib.rs`: overflow-safe size parsing.
- `installer/src/commands.rs`: checked argv-based command execution.
- `installer/src/main.rs`: checked destructive calls and reliable LUKS key cleanup.
- `src/regicide_update/cli_image.py`: mandatory install verification policy.
- `src/regicide_update/image.py`: atomic downloads, strict digests, safe archive extraction.
- `ai-agents/btrmind/src/process.rs`: asynchronous subprocess boundary shared by monitor and actions.
- `ai-agents/btrmind/src/config.rs`: startup validation and atomic configuration writes.
- `ai-agents/btrmind/src/main.rs`: validation, privilege checks, and cleanup exit behavior.
- `ai-agents/btrmind/src/actions.rs`, `btrfs.rs`: nonblocking commands and truthful action outcomes.
- `ai-agents/btrmind/src/learning.rs`: validated model loading and atomic persistence.
- `tests/`: current-behavior regression coverage replacing obsolete installer tests.
- `STATUS.md`, component docs: verified behavior and certification evidence.

### Task 1: Reproducible Python Tests and Hermetic GRUB Coverage

**Files:**
- Modify: `pyproject.toml`
- Create: `uv.lock`
- Test: `tests/regicide_update/test_boot_entry.py:157-163`

- [ ] **Step 1: Declare the test dependencies**

Add to `pyproject.toml`:

```toml
[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "toml>=0.10",
]
```

- [ ] **Step 2: Generate the lockfile and reproduce the baseline**

Run:

```bash
uv sync --extra dev
uv run --extra dev python -m pytest
```

Expected: the suite runs without missing modules and `test_sync_entries_discovers_both_slots` fails because host `grub-editenv` is absent.

- [ ] **Step 3: Make the GRUB integration test hermetic**

Replace `test_sync_entries_discovers_both_slots` with:

```python
    @mock.patch.object(boot_entry, "_grub_editenv")
    def test_sync_entries_discovers_both_slots(self, mock_editenv):
        root_ab.write_active_slot("b")
        self._make_slot_boot_dir("a", "vmlinuz-a", "initramfs-a.img")
        self._make_slot_boot_dir("b", "vmlinuz-b", "initramfs-b.img")
        boot_entry.ensure_grub_cfg()
        boot_entry.sync_entries()
        mock_editenv.assert_called_once_with(["set", "regicide_slot=b"])
```

- [ ] **Step 4: Run the focused and complete suites**

Run:

```bash
uv run --extra dev python -m pytest tests/regicide_update/test_boot_entry.py -v
uv run --extra dev python -m pytest
```

Expected: focused tests pass; complete suite has no failures, with only the already-known obsolete or environment-dependent skips remaining.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock tests/regicide_update/test_boot_entry.py
git commit -m "test: make Python and GRUB suites reproducible"
```

### Task 2: Reject Installer Size Overflow and Partition Targets

**Files:**
- Modify: `installer/src/lib.rs:39-60`
- Modify: `installer/src/validation.rs:4-47`
- Test: `installer/src/lib.rs:125-142`
- Test: `installer/src/validation.rs`

- [ ] **Step 1: Add failing overflow and whole-disk tests**

Add inside the existing `lib.rs` `mod tests`:

```rust
    #[test]
    fn test_human_to_bytes_rejects_overflow() {
        assert!(human_to_bytes(&format!("{}P", u64::MAX)).is_err());
    }
```

Append to `validation.rs`:

```rust
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn device_validation_accepts_only_whole_disks() {
        assert!(validate_device_path("/dev/sda").is_ok());
        assert!(validate_device_path("/dev/nvme0n1").is_ok());
        assert!(validate_device_path("/dev/mmcblk0").is_ok());
        assert!(validate_device_path("/dev/sda1").is_err());
        assert!(validate_device_path("/dev/nvme0n1p1").is_err());
        assert!(validate_device_path("/dev/mmcblk0p1").is_err());
    }
}
```

- [ ] **Step 2: Verify the tests fail**

Run:

```bash
cargo test -p installer test_human_to_bytes_rejects_overflow
cargo test -p installer device_validation_accepts_only_whole_disks
```

Expected: overflow fails or panics, and partition paths are currently accepted.

- [ ] **Step 3: Use checked arithmetic and whole-disk patterns**

Replace the final expression in `human_to_bytes`:

```rust
    number
        .checked_mul(multiplier)
        .ok_or_else(|| anyhow::anyhow!("Size exceeds supported range"))
```

In `validate_device_path`, remove the optional partition suffix from the regular expression:

```rust
        r"^/dev/(sd[a-z]+|nvme[0-9]+n[0-9]+|hd[a-z]+|vd[a-z]+|mmcblk[0-9]+)$",
```

Remove the obsolete partition-warning block and update the function comment to state that installer targets are whole disks.

- [ ] **Step 4: Run installer unit tests**

Run: `cargo test -p installer`
Expected: all installer tests pass, including valid whole-disk paths and rejected partition paths.

- [ ] **Step 5: Commit**

```bash
git add installer/src/lib.rs installer/src/validation.rs
git commit -m "fix: tighten installer target and size validation"
```

### Task 3: Stop Destructive Commands on Non-Zero Exit

**Files:**
- Modify: `installer/src/commands.rs`
- Modify: `installer/src/main.rs:833-845,879-884,2135-2136`
- Test: `installer/src/commands.rs`

- [ ] **Step 1: Add failing checked-command tests**

Append to `commands.rs`:

```rust
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checked_command_rejects_nonzero_exit() {
        let error = run_cmd_checked("sh", &["-c", "printf failure >&2; exit 23"])
            .expect_err("non-zero exit must fail");
        assert!(error.to_string().contains("failure"));
        assert!(error.to_string().contains("23"));
    }

    #[test]
    fn checked_command_returns_success_output() {
        let output = run_cmd_checked("sh", &["-c", "printf ok"]).unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, b"ok");
    }
}
```

- [ ] **Step 2: Verify the tests fail to compile**

Run: `cargo test -p installer checked_command_`
Expected: `run_cmd_checked` is not defined.

- [ ] **Step 3: Implement checked execution**

Add to `commands.rs`:

```rust
pub fn run_cmd_checked(program: &str, args: &[&str]) -> Result<Output> {
    let output = run_cmd(program, args)?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        bail!(
            "{} failed ({}): {}",
            program,
            output.status,
            crate::logging::sanitize_error_message(&stderr)
        );
    }
    Ok(output)
}
```

Import `run_cmd_checked` in `main.rs`. Replace the two `sgdisk` calls, the `mkfs.btrfs` call, and host `grub-install` call with `run_cmd_checked`, retaining their existing arguments and error context. Keep `run_cmd` for the ext4 fallback that intentionally inspects the exit status itself.

- [ ] **Step 4: Verify command and installer tests**

Run:

```bash
cargo test -p installer checked_command_
cargo test -p installer
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add installer/src/commands.rs installer/src/main.rs
git commit -m "fix: stop installer when destructive commands fail"
```

### Task 4: Make LUKS Key Cleanup Truthful

**Files:**
- Modify: `installer/src/main.rs:79-123,3239-3262`
- Test: `installer/src/main.rs:3487-3529`

- [ ] **Step 1: Add failing cleanup tests**

Add inside `tests_main`:

```rust
    #[test]
    fn secure_wipe_removes_key_file() -> Result<()> {
        let path = std::env::temp_dir().join(format!("regicide-key-{}", std::process::id()));
        std::fs::write(&path, b"secret")?;
        secure_wipe_file(&path)?;
        assert!(!path.exists());
        Ok(())
    }

    #[test]
    fn secure_wipe_reports_cleanup_failure() {
        let result = secure_wipe_file(std::path::Path::new("/tmp"));
        assert!(result.is_err());
    }
```

- [ ] **Step 2: Verify the failure case fails**

Run: `cargo test -p installer secure_wipe_`
Expected: removal passes and `secure_wipe_reports_cleanup_failure` fails because the current function returns `Ok(())`.

- [ ] **Step 3: Propagate write, wipe, and removal errors**

Replace `secure_wipe_file` with:

```rust
fn secure_wipe_file(path: &std::path::Path) -> Result<()> {
    use std::io::Seek;

    if !path.exists() {
        return Ok(());
    }
    let size = std::fs::metadata(path)
        .with_context(|| format!("Failed to inspect key file {}", path.display()))?
        .len() as usize;
    if size > 0 {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .open(path)
            .with_context(|| format!("Failed to open key file {} for wiping", path.display()))?;
        file.rewind()?;
        file.write_all(&vec![0u8; size])?;
        file.flush()?;
        file.sync_all()?;
    }
    std::fs::remove_file(path)
        .with_context(|| format!("Failed to remove key file {}", path.display()))?;
    Ok(())
}
```

In `write_passphrase_key_file`, store `key_file.clone()` in `ACTIVE_KEYFILE` immediately after successful creation and before writing the passphrase. In `cleanup_on_failure`, log a warning when `secure_wipe_file` returns an error instead of discarding it.

- [ ] **Step 4: Run the tests**

Run: `cargo test -p installer secure_wipe_`
Expected: both tests pass.

- [ ] **Step 5: Commit**

```bash
git add installer/src/main.rs
git commit -m "fix: report LUKS key cleanup failures"
```

### Task 5: Require Verification Before Image Installation

**Files:**
- Modify: `src/regicide_update/cli_image.py`
- Test: `tests/regicide_update/test_cli_image.py`

- [ ] **Step 1: Replace the unverified-default test**

Replace `test_install_without_checksum_warns_and_proceeds` with:

```python
    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_without_verification_is_rejected(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        with mock.patch.object(sys, "argv", ["regicide-image", "install", str(image_path)]):
            with self.assertRaises(SystemExit):
                cli_image.main()
        mock_install.assert_not_called()
```

Import `hashlib` at module scope. In the ordinary install, A/B install, and `--no-reseed` tests, construct `argv` and append the real digest before patching `sys.argv`:

```python
        argv = ["regicide-image", "install", str(image_path), "--no-reseed"]
        argv.extend(["--checksum", hashlib.sha256(image_path.read_bytes()).hexdigest()])
```

Use the corresponding initial argument list for the ordinary and A/B cases. Add the explicit override test:

```python
    @mock.patch("os.geteuid", return_value=0)
    @mock.patch("regicide_update.image.install_tarball")
    def test_install_allows_explicit_unverified_override(self, mock_install, _mock_root):
        image_path = Path(self.tmpdir.name) / "release.tar.xz"
        image_path.write_bytes(b"image data")
        argv = ["regicide-image", "install", str(image_path), "--allow-unverified"]
        with mock.patch.object(cli_image.rc, "warn") as mock_warn:
            with mock.patch.object(sys, "argv", argv):
                cli_image.main()
        self.assertIn("UNVERIFIED", mock_warn.call_args[0][0])
        mock_install.assert_called_once_with(image_path.resolve(), "/roots", True)
```

- [ ] **Step 2: Verify the new policy test fails**

Run: `uv run --extra dev python -m pytest tests/regicide_update/test_cli_image.py -v`
Expected: unverified installation currently succeeds.

- [ ] **Step 3: Add an explicit verification choice**

Change `cmd_install`:

```python
def cmd_install(args: argparse.Namespace) -> None:
    path = validation.safe_path(args.path, must_exist=True)
    if args.checksum:
        image.verify_sha256(path, args.checksum)
    else:
        rc.warn("Installing an UNVERIFIED image via explicit development override.")
    roots_mount = validation.safe_path(args.roots_mount, must_be_absolute=True)
    if args.ab:
        from regicide_update import boot_entry
        slot = boot_entry.install_and_sync(path)
        rc.info(f"A/B root update staged in slot {slot}; reboot to boot into it.")
    else:
        image.install_tarball(path, str(roots_mount), args.reseed)
```

Replace the checksum argument definition with:

```python
    verification = install.add_mutually_exclusive_group(required=True)
    verification.add_argument("--checksum", help="Expected SHA256 of the image")
    verification.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Development only: install without image verification",
    )
```

- [ ] **Step 4: Run CLI tests**

Run: `uv run --extra dev python -m pytest tests/regicide_update/test_cli_image.py -v`
Expected: all tests pass and the no-option invocation exits during argument parsing.

- [ ] **Step 5: Commit**

```bash
git add src/regicide_update/cli_image.py tests/regicide_update/test_cli_image.py
git commit -m "fix: require image verification before installation"
```

### Task 5A: Verify Rust Installer Images and Stream Remote Downloads

**Files:**
- Modify: `installer/Cargo.toml`
- Modify: `installer/src/lib.rs:18-28`
- Modify: `installer/src/main.rs:1459-1585,1801-1832,2695-2706,3279-3365`
- Test: `installer/src/main.rs:3487-3529`

- [ ] **Step 1: Add failing digest verification tests**

Add to `tests_main`:

```rust
    #[test]
    fn image_digest_is_checked_before_use() -> Result<()> {
        use sha2::{Digest, Sha256};

        let path = std::env::temp_dir().join(format!("regicide-image-{}", std::process::id()));
        std::fs::write(&path, b"image data")?;
        let expected = format!("{:x}", Sha256::digest(b"image data"));
        verify_file_sha256(&path, &expected)?;
        assert!(verify_file_sha256(&path, &"0".repeat(64)).is_err());
        assert!(verify_file_sha256(&path, "invalid").is_err());
        std::fs::remove_file(path)?;
        Ok(())
    }
```

- [ ] **Step 2: Verify the test fails to compile**

Run: `cargo test -p installer image_digest_is_checked_before_use`
Expected: `verify_file_sha256` and the `sha2` dependency are not defined.

- [ ] **Step 3: Implement local and remote verification**

Add `sha2 = "0.10"` to installer dependencies and add `stream` to the existing reqwest feature list. Import `sha2::{Digest, Sha256}`, `std::io::Read`, and `tokio::io::AsyncWriteExt` in `main.rs`.

Add these helpers:

```rust
fn normalize_sha256(value: &str) -> Result<String> {
    let normalized = value.trim().to_ascii_lowercase();
    if normalized.len() != 64 || !normalized.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        bail!("Expected SHA256 must contain exactly 64 hexadecimal characters");
    }
    Ok(normalized)
}

fn verify_file_sha256(path: &Path, expected: &str) -> Result<()> {
    let expected = normalize_sha256(expected)?;
    let mut file = fs::File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 1024 * 1024];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        hasher.update(&buffer[..count]);
    }
    let actual = format!("{:x}", hasher.finalize());
    if actual != expected {
        bail!("SHA256 mismatch for {}", logging::sanitize_error_message(&path.display().to_string()));
    }
    Ok(())
}
```

Extend `Config` with `checksum: Option<String>` and `allow_unverified: bool`. Add `--checksum` and `--allow-unverified` Clap arguments, populate the fields from CLI or TOML (`checksum` and `allow_unverified`), and update every `Config` literal. Add the documented positional drive argument and initialize the config from it:

```rust
        .arg(
            Arg::new("drive")
                .value_name("DRIVE")
                .index(1)
                .help("Whole-disk installation target, for example /dev/sdX"),
        )
```

```rust
        drive: matches.get_one::<String>("drive").cloned().unwrap_or_default(),
```

For a local image, require `checksum` unless `allow_unverified` is true. Verify it before `mount_root_image` returns the local path; otherwise emit an explicit unverified-image warning.

Change `get_url` to return `(String, String)`. For either manifest URL form, read the selected version entry's required `sha256` string, pass it through `normalize_sha256`, and return it with the URL. A manifest without a valid digest fails before download. Change the remote caller to:

```rust
        let (root_url, expected_sha256) = get_url(config).await?;
        download_root(&root_url, &expected_sha256).await?;
```

Replace `download_root` with a streamed implementation using this core loop:

```rust
async fn download_root(url: &str, expected_sha256: &str) -> Result<()> {
    let expected_sha256 = normalize_sha256(expected_sha256)?;
    let root_img_path = Path::new("/mnt/gentoo/root.img");
    let temporary_path = Path::new("/mnt/gentoo").join(format!(".root.img.{}.tmp", std::process::id()));
    let result = async {
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(300))
            .build()?;
        let mut response = client.get(url).send().await?.error_for_status()?;
        let mut file = tokio::fs::File::create(&temporary_path).await?;
        let mut hasher = Sha256::new();
        let mut total = 0_u64;
        while let Some(chunk) = response.chunk().await? {
            hasher.update(&chunk);
            file.write_all(&chunk).await?;
            total += chunk.len() as u64;
        }
        file.sync_all().await?;
        if total == 0 {
            bail!("Downloaded root image is empty");
        }
        if format!("{:x}", hasher.finalize()) != expected_sha256 {
            bail!("Downloaded root image SHA256 mismatch");
        }
        tokio::fs::rename(&temporary_path, root_img_path).await?;
        Ok(())
    }
    .await;
    if result.is_err() {
        let _ = tokio::fs::remove_file(&temporary_path).await;
    }
    result
}
```

Do not remove a previously valid `root.img` before the verified temporary file is ready for atomic rename.

- [ ] **Step 4: Run installer tests**

Run:

```bash
cargo test -p installer image_digest_is_checked_before_use
cargo test -p installer
```

Expected: valid digests pass, malformed or incorrect digests fail, and all existing installer tests pass after their `Config` literals gain the new fields.

- [ ] **Step 5: Commit**

```bash
git add installer/Cargo.toml installer/src/lib.rs installer/src/main.rs
git commit -m "fix: verify and stream Rust installer images"
```

### Task 6: Make Downloads Atomic and Digests Strict

**Files:**
- Modify: `src/regicide_update/image.py:1-92`
- Test: `tests/regicide_update/test_image.py`

- [ ] **Step 1: Add failing interrupted-download and digest tests**

Add to `ImageTests`:

```python
    def test_download_failure_preserves_existing_file_and_removes_temporary_data(self):
        destination = image.CACHE_DIR / "release.tar.xz"
        destination.write_bytes(b"known good")
        response = mock.MagicMock()
        response.__enter__.return_value.read.side_effect = [b"partial", OSError("interrupted")]
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaises(SystemExit):
                image._download("https://example.com/release.tar.xz", destination)
        self.assertEqual(destination.read_bytes(), b"known good")
        self.assertEqual(list(image.CACHE_DIR.glob("*.tmp")), [])

    def test_verify_sha256_rejects_malformed_digest(self):
        image_file = image.CACHE_DIR / "release.tar.xz"
        image_file.write_bytes(b"image data")
        with self.assertRaises(SystemExit):
            image.verify_sha256(image_file, "not-a-sha256")
```

- [ ] **Step 2: Verify both tests fail**

Run: `uv run --extra dev python -m pytest tests/regicide_update/test_image.py -v`
Expected: the existing destination is replaced or truncated and malformed input reaches mismatch handling rather than format validation.

- [ ] **Step 3: Implement temporary-file download and digest validation**

Add imports `http.client`, `re`, and `tempfile`. Replace `_download` with:

```python
def _download(url: str, dest: Path, timeout: float = 300) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{dest.name}.", suffix=".tmp",
                dir=dest.parent, delete=False,
            ) as out:
                temporary = Path(out.name)
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
        os.replace(temporary, dest)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        rc.die(f"Failed to download {url}: {e}")
```

At the start of `verify_sha256`, add:

```python
    normalized = expected.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", normalized) is None:
        rc.die("Expected SHA256 must be exactly 64 hexadecimal characters")
```

Compare `hasher.hexdigest()` with `normalized`. In `verify_checksum`, apply the same format check to the selected `expected` value before hashing the image:

```python
    expected = expected.strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
        rc.die(f"Invalid SHA256 digest for {image.name}")
```

- [ ] **Step 4: Run image tests**

Run: `uv run --extra dev python -m pytest tests/regicide_update/test_image.py -v`
Expected: all image tests pass and no temporary files remain.

- [ ] **Step 5: Commit**

```bash
git add src/regicide_update/image.py tests/regicide_update/test_image.py
git commit -m "fix: make image downloads atomic and digests strict"
```

### Task 7: Prevent Archive Extraction Escapes

**Files:**
- Modify: `pyproject.toml` Python requirement
- Modify: `src/regicide_update/image.py:95-108`
- Test: `tests/regicide_update/test_image.py:111-142`

- [ ] **Step 1: Add failing malicious-archive tests**

Import `io` and `tarfile`. Add a helper and test:

```python
    def _archive_with_member(self, name: str) -> Path:
        archive_path = image.CACHE_DIR / "malicious.tar"
        with tarfile.open(archive_path, "w") as archive:
            payload = b"blocked"
            member = tarfile.TarInfo(name)
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        return archive_path

    def test_install_tarball_rejects_parent_traversal(self):
        archive_path = self._archive_with_member("../outside")
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
        self.assertFalse((Path(self.tmpdir.name).parent / "outside").exists())
```

Add the symlink test:

```python
    def test_install_tarball_rejects_symlink_escape(self):
        archive_path = image.CACHE_DIR / "malicious-link.tar"
        with tarfile.open(archive_path, "w") as archive:
            member = tarfile.TarInfo("link")
            member.type = tarfile.SYMTYPE
            member.linkname = "../../outside"
            archive.addfile(member)
        with mock.patch.object(rc, "is_btrfs", return_value=True):
            with self.assertRaises(SystemExit):
                image.install_tarball(archive_path, self.tmpdir.name, reseed=False)
```

- [ ] **Step 2: Verify traversal is not rejected**

Run: `uv run --extra dev python -m pytest tests/regicide_update/test_image.py -v`
Expected: the new traversal test fails against the direct system `tar` extraction path.

- [ ] **Step 3: Use Python's safe extraction filter**

Set `requires-python = ">=3.12"` in `pyproject.toml`. Import `tarfile` in `image.py`. Replace the system `tar` invocation in `install_tarball` with:

```python
    try:
        with tarfile.open(image, mode="r:*") as archive:
            archive.extractall(roots_path, filter="tar")
    except (tarfile.TarError, OSError) as e:
        rc.die(f"Failed to extract {image} safely: {e}")
```

Keep the Btrfs and seed-script checks unchanged. Update the two extraction tests to create real tar archives and assert extracted content instead of mocking `rc.execute("tar", ...)`.

- [ ] **Step 4: Regenerate the lockfile and run tests**

Run:

```bash
uv lock
uv run --extra dev python -m pytest tests/regicide_update/test_image.py -v
```

Expected: valid archives extract and malicious path or link members abort before outside files appear.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock src/regicide_update/image.py tests/regicide_update/test_image.py
git commit -m "fix: extract system images without path escapes"
```

### Task 8: Validate BtrMind Configuration at Startup

**Files:**
- Modify: `ai-agents/btrmind/src/config.rs:153-227`
- Modify: `ai-agents/btrmind/src/main.rs:247-260`
- Test: `ai-agents/btrmind/src/config.rs:230-282`

- [ ] **Step 1: Add failing invalid-value tests**

Add:

```rust
    #[test]
    fn test_invalid_runtime_values() {
        let mut config = Config::default();
        config.monitoring.poll_interval = 0;
        assert!(config.validate().is_err());

        let mut config = Config::default();
        config.thresholds.warning_level = f64::NAN;
        assert!(config.validate().is_err());

        let mut config = Config::default();
        config.actions.snapshot_keep_count = 0;
        assert!(config.validate().is_err());
    }
```

- [ ] **Step 2: Verify the tests fail**

Run: `cargo test -p btrmind test_invalid_runtime_values`
Expected: the current validator accepts all three configurations.

- [ ] **Step 3: Strengthen and invoke validation**

Add at the start of `Config::validate`:

```rust
        if self.monitoring.poll_interval == 0 {
            anyhow::bail!("Poll interval must be greater than zero");
        }
        if self.monitoring.trend_analysis_window == 0 {
            anyhow::bail!("Trend analysis window must be greater than zero");
        }
        if self.actions.snapshot_keep_count == 0 {
            anyhow::bail!("Snapshot retention must be greater than zero");
        }
        let numeric = [
            self.thresholds.warning_level,
            self.thresholds.critical_level,
            self.thresholds.emergency_level,
            self.learning.reward_smoothing,
            self.learning.exploration_rate,
            self.learning.learning_rate,
            self.learning.discount_factor,
        ];
        if numeric.iter().any(|value| !value.is_finite()) {
            anyhow::bail!("Configuration percentages and learning values must be finite");
        }
        if !(0.0..=1.0).contains(&self.learning.reward_smoothing) {
            anyhow::bail!("Reward smoothing must be between 0 and 1");
        }
        if self.thresholds.warning_level < 0.0 {
            anyhow::bail!("Warning level must not be negative");
        }
```

After loading and applying `--dry-run` in `main`, call:

```rust
    config.validate().context("Invalid BtrMind configuration")?;
```

- [ ] **Step 4: Run configuration tests**

Run: `cargo test -p btrmind config::tests`
Expected: all configuration tests pass.

- [ ] **Step 5: Commit**

```bash
git add ai-agents/btrmind/src/config.rs ai-agents/btrmind/src/main.rs
git commit -m "fix: validate BtrMind runtime configuration"
```

### Task 9: Enforce Monitor-Only Service and Truthful Cleanup Results

**Files:**
- Modify: `ai-agents/btrmind/src/main.rs`
- Modify: `ai-agents/btrmind/src/actions.rs`
- Modify: `ai-agents/btrmind/src/btrfs.rs`
- Modify: `ai-agents/btrmind/config/btrmind.toml`
- Modify: `ai-agents/btrmind/systemd/btrmind.service`
- Test: `ai-agents/btrmind/src/main.rs`

- [ ] **Step 1: Add failing privilege-policy tests**

Add to `main.rs`:

```rust
#[cfg(test)]
mod privilege_tests {
    use super::*;

    #[test]
    fn unprivileged_destructive_actions_are_rejected() {
        assert!(ensure_action_privileges(false, true, false).is_err());
        assert!(ensure_action_privileges(true, true, false).is_ok());
        assert!(ensure_action_privileges(false, false, false).is_ok());
        assert!(ensure_action_privileges(false, true, true).is_ok());
    }
}
```

Add to the existing `actions.rs` tests:

```rust
    #[test]
    fn failed_temp_cleanup_returns_an_error() {
        let result = ActionExecutor::find_delete_older_than(
            "/definitely/not/a/regicide-test-directory",
            7,
        );
        assert!(result.is_err());
    }
```

- [ ] **Step 2: Verify root enforcement is absent**

Run:

```bash
cargo test -p btrmind privilege_tests
cargo test -p btrmind failed_temp_cleanup_returns_an_error
```

Expected: privilege tests do not compile because the guard is undefined, and the cleanup test fails because a non-zero `find` exit currently returns `Ok(())`.

- [ ] **Step 3: Wire privilege checks and monitor-only defaults**

Use `std::os::unix::fs::MetadataExt` and add:

```rust
fn ensure_action_privileges(dry_run: bool, actions_enabled: bool, is_root: bool) -> Result<()> {
    if actions_enabled && !dry_run && !is_root {
        bail!("Destructive BtrMind actions require an explicit root invocation");
    }
    Ok(())
}

fn running_as_root() -> bool {
    std::fs::metadata("/proc/self")
        .map(|metadata| metadata.uid() == 0)
        .unwrap_or(false)
}
```

Before constructing the agent, add:

```rust
    let actions_enabled = config.actions.enable_compression
        || config.actions.enable_balance
        || config.actions.enable_snapshot_cleanup
        || config.actions.enable_temp_cleanup;
    let can_execute_actions = matches!(
        &cli.command,
        Some(Commands::Run) | Some(Commands::Cleanup { .. }) | None
    );
    if can_execute_actions {
        ensure_action_privileges(config.dry_run, actions_enabled, running_as_root())?;
    }
```

Set `dry_run = true` in the shipped TOML and change the service command to:

```ini
ExecStart=/usr/local/bin/btrmind --dry-run --config /etc/btrmind/config.toml run
```

Make `ActionResult.success` and `message` visible to the parent module. In manual cleanup, track any `Err` or `Ok(result)` with `!result.success` and return an error after all selected actions if any failed. In `find_delete_older_than`, return `Err` on non-zero `find` exit. In snapshot discovery, return a failed result when `btrfs subvolume list` fails rather than claiming no snapshots.

In `monitoring_cycle`, derive the reward from the actual action result:

```rust
    let action_succeeded = matches!(&action_result, Ok(result) if result.success);
    let reward = if !action_succeeded {
        -50.0
    } else if let Some(ref prev_metrics) = self.last_metrics {
        self.calculate_reward(prev_metrics, &metrics)
    } else {
        0.0
    };
```

Replace the existing reward calculation with this block so failed actions cannot earn a positive utilization reward.

- [ ] **Step 4: Run BtrMind tests and safe CLI smoke tests**

Run:

```bash
cargo test -p btrmind
cargo run -p btrmind -- --dry-run --config ai-agents/btrmind/config/btrmind.toml config
cargo run -p btrmind -- --dry-run --config ai-agents/btrmind/config/btrmind.toml cleanup
```

Expected: tests and dry-run commands pass without destructive actions.

- [ ] **Step 5: Commit**

```bash
git add ai-agents/btrmind/src/main.rs ai-agents/btrmind/src/actions.rs ai-agents/btrmind/src/btrfs.rs ai-agents/btrmind/config/btrmind.toml ai-agents/btrmind/systemd/btrmind.service
git commit -m "fix: enforce BtrMind privilege and outcome boundaries"
```

### Task 10: Move Blocking BtrMind Subprocesses Off Async Workers

**Files:**
- Create: `ai-agents/btrmind/src/process.rs`
- Modify: `ai-agents/btrmind/src/main.rs`
- Modify: `ai-agents/btrmind/src/actions.rs`
- Modify: `ai-agents/btrmind/src/btrfs.rs`

- [ ] **Step 1: Add the subprocess helper and its tests**

Create `process.rs`:

```rust
use anyhow::{Context, Result};
use std::process::Output;

pub async fn command(program: &str, args: &[&str]) -> Result<Output> {
    let program = program.to_owned();
    let args = args.iter().map(|arg| (*arg).to_owned()).collect::<Vec<_>>();
    tokio::task::spawn_blocking(move || {
        std::process::Command::new(program).args(args).output()
    })
    .await
    .context("Subprocess worker failed")?
    .context("Failed to execute system command")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn returns_process_output() {
        let output = command("sh", &["-c", "printf ok"]).await.unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, b"ok");
    }
}
```

Add `mod process;` in `main.rs`.

- [ ] **Step 2: Verify the helper test passes in isolation**

Run: `cargo test -p btrmind process::tests`
Expected: the new helper compiles and its real subprocess test passes.

- [ ] **Step 3: Route monitor and action commands through the helper**

In `actions.rs` and `btrfs.rs`, import `crate::process::command`. Replace each synchronous `Command::new(...).args(...).output()` in async functions with `command(program, args).await`, retaining the existing status checks and stderr handling. Convert `find_delete_older_than` and `delete_snapshot` to async functions and await them at their call sites. Use owned local strings for dynamic `days` values before constructing the argument slice.

Remove the now-unused `std::process::Command` imports. No synchronous subprocess call may remain inside `monitoring_cycle` or any function it awaits.

- [ ] **Step 4: Run tests and Clippy**

Run:

```bash
cargo test -p btrmind
cargo clippy -p btrmind --all-targets -- -D warnings
```

Expected: all tests pass with no unused imports or async warnings.

- [ ] **Step 5: Commit**

```bash
git add ai-agents/btrmind/src/process.rs ai-agents/btrmind/src/main.rs ai-agents/btrmind/src/actions.rs ai-agents/btrmind/src/btrfs.rs
git commit -m "fix: avoid blocking BtrMind async workers"
```

### Task 11: Validate and Atomically Persist BtrMind State

**Files:**
- Modify: `ai-agents/btrmind/src/config.rs`
- Modify: `ai-agents/btrmind/src/learning.rs:248-307,349-355`
- Test: `ai-agents/btrmind/src/learning.rs`

- [ ] **Step 1: Add failing model-validation tests**

Add:

```rust
    #[test]
    fn test_load_model_rejects_invalid_state() {
        let tmpdir = tempfile::tempdir().unwrap();
        let config = LearningConfig {
            model_path: tmpdir.path().join("model.safetensors").to_str().unwrap().to_owned(),
            ..create_test_config()
        };
        let mut learner = ReinforcementLearner::new(&config).unwrap();
        let invalid_documents = [
            r#"{"step_count":1,"epsilon":0.1,"buffer_size":0,"action_success_rates":[0.1,0.2,0.3,0.4]}"#,
            r#"{"step_count":1,"epsilon":2.0,"buffer_size":0,"action_success_rates":[0.1,0.2,0.3,0.4,0.5]}"#,
        ];
        for document in invalid_documents {
            std::fs::write(learner._model_info_path(), document).unwrap();
            assert!(learner.load_model().is_err());
        }
    }
```

- [ ] **Step 2: Verify malformed state is accepted**

Run: `cargo test -p btrmind model_`
Expected: malformed vector length or out-of-range epsilon currently loads successfully.

- [ ] **Step 3: Add shared atomic writing and model validation**

Add to `config.rs` and use it from `Config::save` and `save_model`:

```rust
pub(crate) fn atomic_write(path: &Path, content: &str) -> Result<()> {
    use std::io::Write;

    if let Some(parent) = path.parent().filter(|parent| !parent.as_os_str().is_empty()) {
        std::fs::create_dir_all(parent)
            .with_context(|| format!("Failed to create directory {}", parent.display()))?;
    }
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let filename = path.file_name().context("Output path has no filename")?;
    let temporary = parent.join(format!(
        ".{}.{}.tmp",
        filename.to_string_lossy(),
        std::process::id()
    ));
    let result = (|| -> Result<()> {
        let mut file = std::fs::File::create(&temporary)?;
        file.write_all(content.as_bytes())?;
        file.sync_all()?;
        std::fs::rename(&temporary, path)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&temporary);
    }
    result
}
```

After deserializing `ModelInfo`, add:

```rust
        if model_info.action_success_rates.len() != Action::action_count() {
            anyhow::bail!("Model action-success vector has invalid length");
        }
        if !model_info.epsilon.is_finite()
            || !(0.0..=1.0).contains(&model_info.epsilon)
            || model_info
                .action_success_rates
                .iter()
                .any(|rate| !rate.is_finite() || !(0.0..=1.0).contains(rate))
        {
            anyhow::bail!("Model contains invalid learning values");
        }
```

- [ ] **Step 4: Run persistence tests**

Run: `cargo test -p btrmind model_`
Expected: valid state round-trips, malformed state is rejected, and no sibling temporary file remains.

- [ ] **Step 5: Commit**

```bash
git add ai-agents/btrmind/src/config.rs ai-agents/btrmind/src/learning.rs
git commit -m "fix: validate and atomically save BtrMind state"
```

### Task 12: Replace Obsolete Coverage and Reconcile Documentation

**Files:**
- Delete: `tests/installer/unit/test_config_validation.py`
- Delete: `tests/installer/unit/test_disk_operations.py`
- Modify: `AGENTS.md`
- Modify: `tests/AGENTS.md`
- Modify: `STATUS.md`
- Modify: `README.md`
- Modify: `ai-agents/btrmind/AGENTS.md`
- Modify: `ai-agents/btrmind/README.md`

- [ ] **Step 1: Confirm replacement Rust coverage**

Run:

```bash
cargo test -p installer -- --list
uv run --extra dev python -m pytest tests/installer -v
```

Expected: Rust tests cover size parsing, checked commands, safe paths, and key cleanup; Python installer tests no longer rely on the two obsolete modules for current-code evidence.

- [ ] **Step 2: Remove obsolete skipped suites**

Delete the two files listed above only after Task 2 through Task 4 pass. Do not delete any currently executing safety suite.

- [ ] **Step 3: Update operational documentation**

Document these exact invocation patterns:

```bash
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

Document the required `sha256` field in remote `Manifest.toml` version entries. Label `--allow-unverified` as development-only. Update `STATUS.md` to reflect current ISO and COSMIC support, list actual test totals, and record bare-metal certification as unverified until hardware evidence exists. Update test and BtrMind guidance to match the current Rust installer, monitor-only service, privileged cleanup, and validation behavior.

- [ ] **Step 4: Run documentation-adjacent tests**

Run: `uv run --extra dev python -m pytest tests/iso/unit/test_homepage_assets.py tests/installer -v`
Expected: all selected tests pass without obsolete skips.

- [ ] **Step 5: Commit**

```bash
git add AGENTS.md STATUS.md README.md tests ai-agents/btrmind
git commit -m "docs: align RegicideOS status with verified behavior"
```

### Task 13: Run the Complete Source Gate

**Files:**
- Modify only files implicated by a reproducible failure from this gate.

- [ ] **Step 1: Run formatting and lint checks**

Run:

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
```

Expected: both exit zero.

- [ ] **Step 2: Run all Rust and Python tests**

Run:

```bash
cargo test --workspace
uv run --extra dev python -m pytest
```

Expected: all tests pass. Any remaining skip must name a real unavailable integration facility and must not conceal unit or safety coverage.

- [ ] **Step 3: Build release artifacts and run safe CLI checks**

Run:

```bash
cargo build --workspace --release
./.cargo-targets/target/release/btrmind --dry-run --config ai-agents/btrmind/config/btrmind.toml config
./.cargo-targets/target/release/btrmind --dry-run --config ai-agents/btrmind/config/btrmind.toml cleanup
```

Expected: build exits zero and both BtrMind commands succeed without destructive actions.

- [ ] **Step 4: Check changed operational scripts**

Run `bash -n` on every shell file changed by this plan, then `shellcheck` on those files if `shellcheck` is installed. Expected: no syntax errors and no unreviewed ShellCheck findings.

- [ ] **Step 5: Commit gate fixes and evidence**

If the gate required changes, stage only those files and their updated `STATUS.md` evidence:

```bash
git add STATUS.md
git commit -m "test: record RegicideOS source certification"
```

If no tracked file changed, do not create an empty commit.

### Task 14: Build and Exercise Disposable OS Images

**Files:**
- Modify: `STATUS.md` with exact commands, artifact checksums, and observed results.
- Modify only source files implicated by a reproducible image or VM failure.

- [ ] **Step 1: Check required local facilities**

Run:

```bash
./scripts/check-container-runtime.sh
command -v dagger
command -v qemu-system-x86_64
```

Expected: rootful container runtime, Dagger, and QEMU are present. If any is absent, record the exact missing facility as a certification blocker and do not claim full production readiness.

- [ ] **Step 2: Build the OS artifacts**

Run:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --iso --skip-sign
```

Expected: stage4, SquashFS, QCOW2, and ISO artifacts complete successfully. Record SHA-256 values with `sha256sum` for every produced artifact.

- [ ] **Step 3: Run existing disposable image tests**

Run:

```bash
./tests/run-iso-tests.sh
sudo ./build-system/catalyst/stages/stage8-vm-test.sh
```

Expected: ISO checks and disposable VM boot checks pass. Do not substitute host disks or mounted production partitions.

- [ ] **Step 4: Exercise update and rollback in a disposable VM**

Using the test VM, install a checksummed root update with `regicide-image install --ab --checksum <actual-digest>`, reboot into the standby slot, verify the active slot and system health, then run `regicide-image rollback` and verify the original slot after reboot. Repeat with an incorrect digest and confirm that neither active slot nor GRUB selection changes. Record commands and console evidence in `STATUS.md`.

- [ ] **Step 5: Record certification status**

Commit only the evidence and any tested source fixes:

```bash
git add STATUS.md
git commit -m "test: record disposable OS image certification"
```

Full production readiness requires all four steps to pass. Missing infrastructure or bare-metal evidence remains an explicit blocker, not a passing result.
