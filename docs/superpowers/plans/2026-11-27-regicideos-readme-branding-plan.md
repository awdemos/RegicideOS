# RegicideOS README Branding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rewrite the RegicideOS README in the regicideos.com voice while preserving every command fence and every non-architecture table.

**Architecture:** Documentation-only change to `/var/home/a/code/RegicideOS/README.md`. A Python structural and preservation check lives outside the repository at `/var/home/a/.tmp/opencode/regicide_readme_check.py`, records a baseline of command fences and kept tables from the current README, fails against the current README, and passes only after the rewrite. The rewrite replaces prose and section structure but leaves all 33 command fences and the AI Integration Roadmap table byte-for-byte intact.

**Tech Stack:** Markdown, Python 3 standard library (`pathlib`, `json`, `os`, `sys`), Git, POSIX shell.

---

### Task 1: Write the external structural check and record the preservation baseline

**Files:**
- Create outside the repo, never committed: `/var/home/a/.tmp/opencode/regicide_readme_check.py`
- Create outside the repo, never committed: `/var/home/a/.tmp/opencode/regicide_readme_baseline.json`
- Read only: `/var/home/a/code/RegicideOS/README.md`

- [ ] **Step 1: Write the check script**

Run:

````bash
mkdir -p /var/home/a/.tmp/opencode
cat > /var/home/a/.tmp/opencode/regicide_readme_check.py <<'PY'
#!/usr/bin/env python3
"""Structural and preservation check for the RegicideOS README rewrite.

Usage:
    python3 regicide_readme_check.py baseline
    python3 regicide_readme_check.py check

The script reads the README at REGICIDE_README when set, otherwise the repo
README. Baseline data is stored outside the repository. No check file is
committed.
"""
import json
import os
import sys
from pathlib import Path

README = Path(os.environ.get("REGICIDE_README", "/var/home/a/code/RegicideOS/README.md"))
BASELINE = Path(os.environ.get("REGICIDE_BASELINE", "/var/home/a/.tmp/opencode/regicide_readme_baseline.json"))

COMMAND_INFOS = {"bash", "sh", "shell", "zsh", "powershell", "ps1"}
REQUIRED_SECTIONS = [
    "# RegicideOS",
    "## Why RegicideOS",
    "## One family, one build system",
    "## Security is a practice",
    "## Install and build",
    "## Operate",
    "## Roadmap",
    "## Contributing",
    "## License",
]
SAFETY_MARKERS = [
    "rootless Podman",
    "mksquashfs",
    "not a bootable USB image",
    "64-character hexadecimal SHA256",
    "--allow-unverified",
    "trailing newline",
    "monitor-only",
]
ROADMAP_TABLE = (
    "| Phase | Feature | Status |\n"
    "|-------|---------|--------|\n"
    "| Now | BtrMind local AI assistant | Source tests pass; monitor-only by default |\n"
    "| 2026 | Package optimization AI | \U0001F4CB Planned |\n"
    "| 2026 | Predictive system maintenance | \U0001F4CB Planned |\n"
    "| 2026 | Intelligent resource allocation | \U0001F4CB Planned |\n"
    "| 2027 | Natural language system control | \U0001F4CB Planned |\n"
    "| 2027 | Kernel migration | \U0001F4CB Planned |"
)


def strip_prefix(line):
    while line.startswith("> "):
        line = line[2:]
    n = 0
    while n < 3 and line.startswith(" "):
        line = line[1:]
        n += 1
    return line


def parse_fences(text):
    lines = text.splitlines()
    fences = []
    i = 0
    while i < len(lines):
        marker = strip_prefix(lines[i])
        if marker.startswith("```"):
            info = marker[3:].strip()
            content = []
            j = i + 1
            while j < len(lines) and not strip_prefix(lines[j]).startswith("```"):
                content.append(strip_prefix(lines[j]))
                j += 1
            fences.append((info, "\n".join(content)))
            i = j + 1
        else:
            i += 1
    return fences


def command_fences(text):
    return sorted(content for info, content in parse_fences(text) if info in COMMAND_INFOS)


def parse_tables(text):
    lines = text.splitlines()
    tables = []
    i = 0
    while i < len(lines):
        header = lines[i]
        if header.lstrip().startswith("|") and i + 1 < len(lines):
            sep = lines[i + 1].lstrip().replace("|", "").replace(" ", "").replace(":", "")
            if "-" in sep and set(sep) == {"-"}:
                j = i + 1
                while j < len(lines) and lines[j].lstrip().startswith("|"):
                    j += 1
                tables.append("\n".join(lines[i:j]))
                i = j
                continue
        i += 1
    return tables


def kept_tables(text):
    # The architecture component table is removed by the rewrite and excluded from both counts.
    return sorted(
        table for table in parse_tables(text)
        if not table.startswith("| Component | Technology | Purpose | Status |")
    )


def emoji_in(text):
    for ch in text:
        cp = ord(ch)
        if (0x1F300 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF) or (0x2190 <= cp <= 0x21FF) or cp == 0xFE0F:
            return True
    return False


def headings(text):
    return [line.strip() for line in text.splitlines() if line.lstrip().startswith("#")]


def structural_checks(text):
    heads = headings(text)
    present = [h for h in REQUIRED_SECTIONS if h in heads]
    assert present == REQUIRED_SECTIONS, (
        f"required sections missing or out of order: expected {REQUIRED_SECTIONS}, found {present}"
    )
    for h in heads:
        assert not emoji_in(h), f"emoji in heading: {h!r}"
    assert "\u2014" not in text, "em dash present in rewritten README"
    assert not any(line.strip() == "---" for line in text.splitlines()), "decorative --- separator present"
    assert "| Component | Technology | Purpose | Status |" not in text, "architecture table still present"
    assert "/                   # ROOTS partition (read-only base system)" not in text, (
        "directory layout block still present"
    )
    assert "Key Design Decisions" not in text, "key design decisions list still present"
    for marker in ["regicideDB", "Turso", "Dagger", "Catalyst", "[STATUS.md](STATUS.md)"]:
        assert marker in text, f"missing required marker: {marker}"
    assert "SQLite" not in text, "SQLite must not be named as regicideDB storage"
    for marker in SAFETY_MARKERS:
        assert marker in text, f"missing safety note: {marker}"


def baseline():
    text = README.read_text()
    data = {"command_fences": command_fences(text), "tables": kept_tables(text)}
    BASELINE.write_text(json.dumps(data, indent=2) + "\n")
    print(f"baseline command fences: {len(data['command_fences'])}")
    print(f"baseline tables (excluding architecture table): {len(data['tables'])}")
    print(f"baseline saved to {BASELINE}")


def check():
    text = README.read_text()
    structural_checks(text)
    data = json.loads(BASELINE.read_text())
    fences = command_fences(text)
    tables = kept_tables(text)
    assert fences == data["command_fences"], (
        f"command fences changed: expected {len(data['command_fences'])}, found {len(fences)}"
    )
    assert tables == data["tables"], (
        f"kept tables changed: expected {len(data['tables'])}, found {len(tables)}"
    )
    assert ROADMAP_TABLE in text, "AI Integration Roadmap table is not present verbatim"
    print(f"PASS: command fences {len(fences)} of {len(data['command_fences'])} preserved")
    print(f"PASS: kept tables {len(tables)} of {len(data['tables'])} preserved")
    print("PASS: AI Integration Roadmap table verbatim")
    print("PASS: structure, voice, safety notes, and status gates")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "baseline":
        baseline()
    elif mode == "check":
        check()
    else:
        raise SystemExit(f"unknown mode: {mode}")
PY
````

Expected: file created with no stdout.

- [ ] **Step 2: Record the baseline before editing the README**

Run:

```bash
cd /var/home/a/code/RegicideOS
python3 /var/home/a/.tmp/opencode/regicide_readme_check.py baseline
```

Expected output:

```text
baseline command fences: 33
baseline tables (excluding architecture table): 1
baseline saved to /var/home/a/.tmp/opencode/regicide_readme_baseline.json
```

The architecture component table (`| Component | Technology | Purpose | Status |`) is excluded from the table count. The directory layout block has an empty info string, so it is not counted as a command fence. The AI Integration Roadmap table is included in the count of 1.

- [ ] **Step 3: Confirm the check fails against the current README**

Run:

```bash
cd /var/home/a/code/RegicideOS
python3 /var/home/a/.tmp/opencode/regicide_readme_check.py check
```

Expected: exit code 1 with an `AssertionError` beginning:

```text
AssertionError: required sections missing or out of order: expected ['# RegicideOS', '## Why RegicideOS', '## One family, one build system', '## Security is a practice', '## Install and build', '## Operate', '## Roadmap', '## Contributing', '## License'], found []
```

This failure is the red phase of the check. Do not edit the README yet.

- [ ] **Step 4: Confirm the repository is untouched by this task**

Run:

```bash
cd /var/home/a/code/RegicideOS
git diff --name-only
git status --short
```

Expected: `git diff --name-only` prints nothing. `git status --short` may list the pre-existing untracked `?? .superpowers/` entry and no modified tracked files.

- [ ] **Step 5: No commit in this task**

The check script and baseline file are outside the repository. There is nothing to stage. Move to Task 2.

---

### Task 2: Rewrite the README in the site voice

**Files:**
- Modify: `/var/home/a/code/RegicideOS/README.md` (entire file replaced)

- [ ] **Step 1: Replace README.md with the following content verbatim**

Run:

````bash
cat > /var/home/a/code/RegicideOS/README.md <<'MD'
<div align="center">

# RegicideOS

AI-native. Rust-first. Immutable Linux.

> Converge and conquer.

> **Development status:** The Dagger and Catalyst pipeline builds stage4, SquashFS, QCOW2, and live ISO artifacts. The repository includes a populated COSMIC overlay and the complete source gate passes. Full production certification is not claimed. Disposable OS-image certification is a separate release gate, and bare-metal installation is unverified. See [STATUS.md](STATUS.md) for current evidence.

[![Rust](https://img.shields.io/badge/Rust-000000?style=for-the-badge&logo=rust&logoColor=white)](https://www.rust-lang.org/)
[![Linux](https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black)](https://kernel.org/)
[![Btrfs](https://img.shields.io/badge/Btrfs-8db600?style=for-the-badge&logo=linux&logoColor=white)](https://btrfs.wiki.kernel.org/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg?style=for-the-badge)](https://www.gnu.org/licenses/gpl-3.0)

**Latest release:** [RegicideOS v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1). Bootable live ISOs for RegicideOS (Gentoo) and RegicideOSArch (Arch), released in split chunks with SHA256 checksums because GitHub caps individual assets at 2 GiB.

[Install](#install-and-build) · [Roadmap](#roadmap) · [Contributing](#contributing) · [Download v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1)

</div>

## Why RegicideOS

RegicideOS is a Gentoo stage4 with [COSMIC](https://github.com/pop-os/cosmic-epoch) as the default desktop. The root filesystem is a read-only Btrfs volume, and stateful data lives on separate subvolumes. Updates are prepared offline, verified, and swapped atomically. The live image is a SquashFS produced by the Catalyst and Dagger pipeline, so what boots is byte-for-byte what was validated.

The direction is plain: move system components to Rust where possible, and add AI capabilities at the system level. Dagger caching reuses compiled stages, so later builds take far less time than the first run. Benefits come first: a steady base, verified images, and a build you can repeat.

"Regicide" refers to the kings of the current operating system marketplace: unsafe programming languages, bloated legacy stacks, and human-centric system administration. The work is built in the open.

Full production certification is not claimed. The current Gentoo image ships 905 packages, including the local `emerge` toolchain; the Arch variant ships 536 binary packages without that toolchain.

## One family, one build system

RegicideOS is the primary Gentoo base. [RegicideOSArch](https://github.com/awdemos/RegicideOSArch) is the faster Arch variant with a WSL path and an ARM64 path. RegicideOSArch uses binary `pacman` packages and ships a dedicated `dagger_pipeline_wsl.py` pipeline that produces a WSL2-ready rootfs tarball for `wsl --import`.

Both distributions share one build discipline. Dagger drives repeatable, cached stages. Catalyst and Dagger produce the stage4 tarball, SquashFS image, QCOW2 image, and live ISO. Published images carry SHA256 checksums.

regicideDB is the Turso-backed per-agent database and audit substrate. It keeps agent state and an audit record alongside the build and install work.

## Security is a practice

Security is a set of mechanisms you can check, not a badge. RegicideOS uses an immutable Btrfs root, snapshot and rollback tooling through `regicide-update`, `regicide-image`, and `regicide-rollback`, SHA256-verified images, and installer preflight that stages and verifies an image before partitioning. Archive extraction is validated, with numeric owners preserved and rollback on handoff failure. BtrMind ships monitor-only by default. Containers move toward a rootless direction.

Status gates are explicit. Final security review, disposable OS-image certification, fresh current-source image certification, and bare-metal installation are not claimed. See [STATUS.md](STATUS.md) for current evidence.

Safety notes in short form:

- Use a 64-character hexadecimal SHA256 digest for normal installs. `--allow-unverified` is development-only.
- `regicide-cosmic.img` is the ROOTS filesystem, not a bootable USB image.
- Write the LUKS passphrase file with `printf`, not `echo`. A trailing newline becomes part of the key.
- Dagger needs a rootful Docker or Podman runtime. Rootless Podman cannot create the `dagger0` bridge. A root-run pipeline needs `mksquashfs` on the host.
- BtrMind service defaults to dry-run monitoring. Real cleanup requires explicit root invocation and `dry_run = false`.

## Install and build

The installer implements a basic UEFI install flow. Bare-metal installation remains unverified, and fresh current-source image certification is pending. See [STATUS.md](STATUS.md).

### Requirements

- 64-bit x86 processor
- 12GB disk space minimum (20GB recommended)
- UEFI firmware
- Internet connection
- Existing Linux live environment (e.g., Fedora Workstation) for bare-metal installs

### Verified command patterns

Run image installation and real cleanup commands as root. Replace placeholder paths, digests, and whole-disk devices with reviewed values. Use a 64-character hexadecimal SHA256 digest. `--allow-unverified` is development-only.

```bash
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

Remote `Manifest.toml` version entries must contain `sha256`; missing or malformed digests fail preflight. Installer metadata requests have total deadlines, and downloads use connection and stalled-response timeouts without a total deadline on a healthy slow body. `regicide-image` stages into a validated directory before handoff. BtrMind is monitor-only by default.

### Build from source

Build with the Catalyst scripts in `build-system/catalyst/` or the Dagger pipeline. Dependencies:

```bash
emerge -av dev-util/catalyst app-arch/pixz sys-fs/squashfs-tools
emerge -av app-emulation/qemu sys-fs/cryptsetup
```

#### Stage4 and SquashFS

Catalyst on a Gentoo host:

```bash
cd build-system/catalyst
sudo ./build.sh
```

Dagger with a rootful Docker or Podman runtime:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
```

> The Dagger engine image needs to create the `dagger0` bridge, so it
> cannot run under **rootless Podman**. If your default `docker` endpoint is a
> rootless Podman socket, start the rootful Podman socket and point Dagger at it:
>
> ```bash
> sudo systemctl enable --now podman.socket
> DOCKER_HOST=unix:///run/podman/podman.sock sudo -E dagger run python build-system/dagger_pipeline.py --plain
> ```
>
> A root-run pipeline needs `mksquashfs` on the host. On Gentoo install `sys-fs/squashfs-tools`; on Fedora or Arch install `squashfs-tools`.

The pipeline splits the build into six cacheable stages in `build-system/catalyst/stages/`. The COSMIC stage compiles many Rust packages from source, so the first run can take hours. Later runs reuse cached stages and the `distfiles` and `binpkgs` cache volumes. Use `--plain` or `DAGGER_PROGRESS=plain` for plain text logs. Two build modes:

```bash
# Main pipeline (default): reuse binary packages via --usepkg for fast rebuilds
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain

# From-source pipeline: full recompile; still populates the binpkg cache volume
REGICIDE_USE_BINPKGS=0 DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
```

> For faster local builds without Sigstore signing, add `--skip-sign`:
> ```bash
> DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --skip-sign
> ```
> This skips cosign artifact signing, which needs interactive browser authentication for keyless mode or a cosign key pair for local signing.

Both methods produce:

- `build-system/catalyst/output/stage4-amd64-systemd-cosmic.tar.xz`
- `build-system/catalyst/output/regicide-cosmic.img` (live SquashFS image)

#### QCOW2 VM image

```bash
# Unencrypted
sudo ./build-vm-image.sh \
    --squashfs output/regicide-cosmic.img \
    output/stage4-amd64-systemd-cosmic.tar.xz \
    output/regicide-cosmic.qcow2 20G

# Encrypted with LUKS2 (recommended)
printf 'regicide-secure-test' > /tmp/regicide-passphrase.txt
sudo ./build-vm-image.sh \
    --encrypt --passphrase-file /tmp/regicide-passphrase.txt \
    --squashfs output/regicide-cosmic.img \
    output/stage4-amd64-systemd-cosmic.tar.xz \
    output/regicide-cosmic-enc.qcow2 20G
```

Historical boot evidence: unencrypted and encrypted QCOW2 images were previously observed reaching a serial-console login prompt and the COSMIC greeter. Fresh current-source image certification is pending. Prebuilt live ISOs are in [v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1). The default user is `regicide` with password `regicide`; root has no password set, so manage root with `sudo passwd root` after login. The example LUKS passphrase is `regicide-secure-test`. Write the passphrase file with `printf`; a trailing newline becomes part of the key.

#### Live ISO

Download the split ISO chunks from the [v0.0.1 release](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1), reassemble, and verify:

```bash
# RegicideOS (Gentoo + COSMIC)
cat regicide-cosmic-amd64.iso.part* > regicide-cosmic-amd64.iso
sha256sum -c regicide-cosmic-amd64.iso.sha256

# RegicideOSArch (Arch + COSMIC)
cat regicide-arch.iso.part* > regicide-arch.iso
sha256sum -c regicide-arch.iso.sha256
```

Both ISOs boot under UEFI in QEMU or virt-manager, or can be written to a USB drive. Identify the USB device (`/dev/sdX`), unmount its partitions, and write the ISO:

```bash
sudo umount /dev/sdX*
sudo dd if=regicide-cosmic-amd64.iso of=/dev/sdX bs=4M status=progress conv=fsync
```

Or use `scripts/flash-usb.sh`, which defaults to the built ISO and verifies the write:

```bash
./scripts/flash-usb.sh /dev/sdX
```

To regenerate a matching ISO from an existing SquashFS without recompiling stage4:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py \
  --plain \
  --iso \
  --from-tarball build-system/catalyst/output/stage4-amd64-systemd-cosmic.tar.xz \
  --from-squashfs build-system/catalyst/output/regicide-cosmic.img \
  --skip-sign
```

#### Bare metal

Boot an existing Linux live environment, clone the repo, build the installer, and point it at the local SquashFS image. `regicide-cosmic.img` is the ROOTS filesystem, not a bootable USB image.

```bash
cargo build --release -p installer
test -x .cargo-targets/target/release/installer
sudo ./.cargo-targets/target/release/installer \
    --image build-system/catalyst/output/regicide-cosmic.img \
    --checksum <64-hex-digest> \
    /dev/sdX
```

#### AI agent installation procedure

Deterministic steps with verifiable success criteria. Paths assume the repo was cloned into the current working directory. Prerequisites: a Gentoo host or container with Portage, root access, `/dev/kvm`, and `emerge -av dev-util/catalyst app-arch/pixz sys-fs/squashfs-tools app-emulation/qemu sys-fs/cryptsetup`.

A. Build the Catalyst stage4 and SquashFS from source.

1. Enter the Catalyst build directory and run the builder.

   ```bash
   cd "$(pwd)/build-system/catalyst"
   sudo ./build.sh
   ```

2. Verify the stage4 tarball exists.

   ```bash
   test -f "$(pwd)/output/stage4-amd64-systemd-cosmic.tar.xz"
   ```

3. Verify the live SquashFS image exists and is non-empty.

   ```bash
   test -s "$(pwd)/output/regicide-cosmic.img"
   ```

4. Success criterion: both commands return exit code `0`.

B. Build an encrypted bootable QCOW2 image.

1. Create the passphrase file without a trailing newline. The example passphrase is `regicide-secure-test`.

   ```bash
   printf 'regicide-secure-test' > /tmp/regicide-passphrase.txt
   ```

   > A trailing newline becomes part of the LUKS key when `cryptsetup` reads the file, so typing the passphrase later will fail. Use `printf`, not `echo`.

2. Build the encrypted QCOW2 image from the stage4 tarball and SquashFS.

   ```bash
   cd "$(pwd)/build-system/catalyst"
   sudo env REGICIDE_LUKS_PASSPHRASE="$(cat /tmp/regicide-passphrase.txt)" \
       ./build-vm-image.sh \
       --encrypt \
       --passphrase-file /tmp/regicide-passphrase.txt \
       --squashfs "$(pwd)/output/regicide-cosmic.img" \
       "$(pwd)/output/stage4-amd64-systemd-cosmic.tar.xz" \
       "$(pwd)/output/regicide-cosmic.qcow2" 20G
   ```

3. Verify the QCOW2 image exists.

   ```bash
   test -s "$(pwd)/output/regicide-cosmic.qcow2"
   ```

4. Verify the partition table.

   ```bash
   sudo parted -s "$(pwd)/output/regicide-cosmic.qcow2" print > /dev/null 2>&1
   ```

5. Success criterion: the build prints `RegicideOS QEMU image build complete!`, exit code is `0`, and the QCOW2 file has a partition table. The LUKS passphrase for the example is `regicide-secure-test`.

C. Boot the QCOW2 image in QEMU.

1. Ensure no other QEMU process holds the image, then copy `OVMF_VARS.fd`.

   ```bash
   pkill -9 -f 'qemu-system-x86_64' 2>/dev/null || true
   cp /usr/share/OVMF/OVMF_VARS.fd /tmp/ovmf-vars.fd
   ```

2. Boot with UEFI and a serial console.

   ```bash
   qemu-system-x86_64 \
       -enable-kvm \
       -m 8G \
       -smp 4 \
       -cpu host \
       -machine type=q35,accel=kvm \
       -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE.fd \
       -drive if=pflash,format=raw,file=/tmp/ovmf-vars.fd \
       -nographic \
       -hda /tmp/regicide-cosmic.qcow2
   ```

3. For encrypted images, enter `regicide-secure-test` when prompted.

4. Success criterion: the VM reaches the COSMIC greeter or serial login prompt. Log in as `regicide` / `regicide` and run `systemctl status systemd-logind` to confirm it is `active (running)`.

D. Observe the VM in a GUI window.

On a host with a display server, launch with a SPICE console instead of `-nographic`:

```bash
cp /usr/share/OVMF/OVMF_VARS.fd /tmp/ovmf-gui.fd
qemu-system-x86_64 \
    -enable-kvm -m 8G -smp 4 -cpu host -machine type=q35,accel=kvm \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE.fd \
    -drive if=pflash,format=raw,file=/tmp/ovmf-gui.fd \
    -vga qxl -spice port=5920,disable-ticketing=on \
    -serial file:/tmp/regicide-gui-serial.log \
    -hda /tmp/regicide-cosmic.qcow2
```

Attach a SPICE viewer:

```bash
remote-viewer spice://localhost:5920
```

For encrypted images, enter `regicide-secure-test` in the VM window when prompted.

E. Install to bare metal from the live SquashFS image.

1. Boot the target machine from an existing Linux live environment, clone the repo, and build the installer.

   ```bash
   cargo build --release -p installer
   ```

2. Verify the installer binary.

   ```bash
   test -x "$(pwd)/.cargo-targets/target/release/installer"
   ```

3. Identify the target disk, calculate the image digest with `sha256sum`, and run the installer against the local SquashFS image. Replace the digest placeholder and `/dev/sdX` with real values. Verification and staging complete before partitioning.

   ```bash
   sudo "$(pwd)/.cargo-targets/target/release/installer" \
       --image "$(pwd)/build-system/catalyst/output/regicide-cosmic.img" \
       --checksum <64-hex-digest> \
       /dev/sdX
   ```

4. Verify the installer exited cleanly.

   ```bash
   echo $?
   ```

5. Success criterion: the installer exits `0` and the target disk has a partition table with a `ROOTS` partition.

   ```bash
   sudo parted -s /dev/sdX print | grep -q ROOTS
   ```

Keep the example passphrase `regicide-secure-test` available for unlocking or decrypting the image later. The VM builder exposes SPICE on port `5920` by default:

```bash
remote-viewer spice://localhost:5920
```

If a display is unavailable, boot with `-nographic` and inspect the serial console. If `/tmp` is a tmpfs, it can fill up and GTK applications may report "Disk quota exceeded":

```bash
df -h /tmp
```

Move temporary files to `/var/tmp` when `/tmp` is near capacity.

### Automated configuration

```bash
cat > regicide-config.toml << 'EOF'
drive = "/dev/sda"
image = "build-system/catalyst/output/regicide-cosmic.img"
checksum = "<64-hex-digest>"
filesystem = "btrfs"
username = "your-username"
applications = "minimal"
EOF

sudo ./.cargo-targets/target/release/installer -c regicide-config.toml
```

Explicit CLI values take precedence over TOML values. `checksum` and `allow_unverified` conflict after CLI and TOML settings are merged.

## Operate

Boot the live ISO headlessly and attach a VNC viewer to watch the COSMIC greeter come up:

```bash
cp /usr/share/OVMF/OVMF_VARS.fd /tmp/regicide-iso-vars.fd
chmod u+w /tmp/regicide-iso-vars.fd
qemu-img create -f qcow2 /tmp/regicide-iso-test.qcow2 30G
qemu-system-x86_64 -enable-kvm -m 8G -smp 4 -cpu host \
    -machine type=q35,accel=kvm \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE.fd \
    -drive if=pflash,format=raw,file=/tmp/regicide-iso-vars.fd \
    -cdrom regicide-cosmic-amd64.iso \
    -drive file=/tmp/regicide-iso-test.qcow2,format=qcow2,if=virtio \
    -netdev user,id=net0,hostfwd=tcp::2225-:22 \
    -device virtio-net-pci,netdev=net0 \
    -vga std -vnc :0
```

Connect a VNC client to `localhost:5900` and log in as `regicide` / `regicide` over forwarded SSH on port `2225`.

## Roadmap

### AI integration

| Phase | Feature | Status |
|-------|---------|--------|
| Now | BtrMind local AI assistant | Source tests pass; monitor-only by default |
| 2026 | Package optimization AI | 📋 Planned |
| 2026 | Predictive system maintenance | 📋 Planned |
| 2026 | Intelligent resource allocation | 📋 Planned |
| 2027 | Natural language system control | 📋 Planned |
| 2027 | Kernel migration | 📋 Planned |

### Delivery

- [x] Core installer with Btrfs validation and verified pre-partition image staging
- [x] Read-only root filesystem and bootable image pipeline
- [x] Modular Rust installer with orchestrated install flow
- [x] BtrMind AI agent with monitor-only service defaults and explicit root cleanup
- [x] Bootable QCOW2 VM image
- [x] Bootable ISO / Base system image
- [x] Cosmic Desktop integration
- [ ] Rust replacements of core GNU utilities
- [ ] Memory-safe package manager
- [ ] Advanced AI capabilities (predictive maintenance, NL control)
- [ ] Kernel integration

## Contributing

Help is welcome with:

- **Rust development:** rewriting system components in Rust
- **AI integration:** implementing intelligent system features
- **Overlay creation:** developing useful package collections
- **Documentation:** improving guides and references
- **Testing:** bug reports and verification

Found a bug? Please [file an Issue](https://github.com/RegicideOS/RegicideOS/issues) with detailed logs, the command you ran, and your environment so we can reproduce it.

## License

RegicideOS is licensed under the **GNU General Public License v3.0**.

Built on the foundation of Gentoo Linux and the COSMIC Desktop ecosystem.

<div align="center">

**© 2026 Andrew White · RegicideOS Project**

</div>
MD
wc -l /var/home/a/code/RegicideOS/README.md
````

Expected: no stdout from `cat`; `wc -l` prints `458 /var/home/a/code/RegicideOS/README.md`.

- [ ] **Step 2: Run the check and confirm it passes**

Run:

```bash
cd /var/home/a/code/RegicideOS
python3 /var/home/a/.tmp/opencode/regicide_readme_check.py check
```

Expected output:

```text
PASS: command fences 33 of 33 preserved
PASS: kept tables 1 of 1 preserved
PASS: AI Integration Roadmap table verbatim
PASS: structure, voice, safety notes, and status gates
```

- [ ] **Step 3: Check whitespace and patch cleanliness**

Run:

```bash
cd /var/home/a/code/RegicideOS
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 4: Commit the rewrite**

Run:

```bash
cd /var/home/a/code/RegicideOS
git add README.md
git commit -m "docs: rewrite RegicideOS README in site voice"
```

Expected: output begins `[main <sha>] docs: rewrite RegicideOS README in site voice` and reports `1 file changed` with insertions and deletions. No other file is included.

---

### Task 3: Manual status-claim review and final verification

**Files:**
- Read only: `/var/home/a/code/RegicideOS/STATUS.md`
- Read only: `/var/home/a/code/RegicideOS/README.md`

- [ ] **Step 1: Read the status boundaries**

Run:

```bash
sed -n '1,18p' /var/home/a/code/RegicideOS/STATUS.md
sed -n '160,178p' /var/home/a/code/RegicideOS/STATUS.md
```

Expected: the first block shows the assessment, the certification boundary, and the component status table. The second block shows "Certification still required" and the "Release statement" that leave full production readiness, disposable OS-image certification, and bare-metal evidence unclaimed.

- [ ] **Step 2: Manually review each claim in the rewritten README**

Compare the rewritten README against the output above and confirm every item:

  - [ ] The header development status repeats no more than what STATUS.md states: source gate passes, disposable OS-image certification is a separate gate, bare-metal installation is unverified.
  - [ ] "Full production certification is not claimed" appears in the header, "Why RegicideOS", and "Security is a practice".
  - [ ] "Final security review, disposable OS-image certification, fresh current-source image certification, and bare-metal installation are not claimed" matches STATUS.md lines 4, 5, 14, 164, and 178.
  - [ ] The QCOW2 paragraph says historical boot evidence is historical and that fresh current-source image certification is pending.
  - [ ] The bare-metal command block is introduced as an unverified flow, not a certified install.
  - [ ] The roadmap table marks the BtrMind row as source tests pass and monitor-only by default, matching STATUS.md line 13.
  - [ ] No hosted service, billing, public API endpoint, disposable OS-image certification, fresh current-source certification, or bare-metal success is asserted.

  No file changes are made in this step.

- [ ] **Step 3: Re-run the automated verification gates**

Run:

```bash
cd /var/home/a/code/RegicideOS
python3 /var/home/a/.tmp/opencode/regicide_readme_check.py check
git diff --check
```

Expected: the four `PASS:` lines from Task 2 Step 2, then no output from `git diff --check` and exit code 0.

- [ ] **Step 4: Confirm the commit contains only the README**

Run:

```bash
cd /var/home/a/code/RegicideOS
git show --stat --oneline HEAD
```

Expected: one commit line for `docs: rewrite RegicideOS README in site voice` followed by a `README.md` entry only. No check script, baseline JSON, or other repository file appears.

- [ ] **Step 5: Confirm the working tree has no new changes**

Run:

```bash
cd /var/home/a/code/RegicideOS
git status --short
```

Expected: only the pre-existing untracked `?? .superpowers/` entry, with no modified tracked files. No additional commit is needed for this verification-only task.
