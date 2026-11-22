<div align="center">

# 🖥️ RegicideOS

### AI-Native · Rust-First · Immutable Linux Distribution

> *Converge and conquer.*

> ⚠️ **Development Status**: The Dagger/Catalyst build pipeline supports stage4, SquashFS, QCOW2, and live ISO artifacts, and the repository includes a populated COSMIC overlay. Source-level installer, updater, and BtrMind tests pass. Full production certification is not claimed: the complete source gate and disposable OS-image certification remain separate release gates, and bare-metal installation is unverified. See [STATUS.md](STATUS.md) for current evidence.

[![Rust](https://img.shields.io/badge/Rust-000000?style=for-the-badge&logo=rust&logoColor=white)](https://www.rust-lang.org/)
[![Linux](https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black)](https://kernel.org/)
[![Btrfs](https://img.shields.io/badge/Btrfs-8db600?style=for-the-badge&logo=linux&logoColor=white)](https://btrfs.wiki.kernel.org/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg?style=for-the-badge)](https://www.gnu.org/licenses/gpl-3.0)

**A forward-looking Linux distribution with a clear mission:** every component that can be implemented in Rust will be migrated to Rust, and AI capabilities are integrated at the system level.

RegicideOS is built from a Gentoo stage4 with COSMIC as the default desktop. The root filesystem is a read-only Btrfs volume; stateful data lives on separate subvolumes. Updates are prepared offline, verified, and swapped atomically. The live image is a SquashFS produced directly by the Catalyst/Dagger pipeline, so what boots is byte-for-byte what was validated.

> **Variants**: [RegicideOSArch](https://github.com/awdemos/RegicideOSArch) is the Arch Linux-based experimental variant (binary `pacman` packages, 536-package default install). It also ships a **WSL variant** — a dedicated pipeline (`dagger_pipeline_wsl.py`) that produces a WSL2-ready rootfs tarball for `wsl --import`.

**Latest release**: [RegicideOS v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1) — bootable live ISOs for RegicideOS (Gentoo) and RegicideOSArch (Arch), released in split chunks with SHA256 checksums because GitHub caps individual assets at 2 GiB.

[📥 Install](#installation) · [🏗️ Architecture](#architecture) · [🗺️ Roadmap](#roadmap) · [🤝 Contributing](#contributing) · [🚀 Download v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1)

</div>

---

## 🎯 Why RegicideOS?

> *"Regicide" refers to the "kings" of the current operating system marketplace: unsafe programming languages, bloated legacy stacks, and human-centric system administration.*

**The commits will keep coming until every single Red Hat Enterprise customer cancels their subscription.**

### Core Principles

- 🦀 **System-wide Rust adoption** — Replace C/C++ system components with memory-safe Rust binaries
- 🛡️ **Memory safety by default** — Eliminate entire classes of vulnerabilities through Rust's ownership model
- ⚡ **Zero-cost performance** — Leverage Rust's abstractions without runtime overhead
- 🤖 **AI-native from day one** — RL-driven optimization, predictive maintenance, and intelligent resource allocation
- 🔒 **Immutable foundation** — Read-only Btrfs root with atomic updates and instant rollback
- 🚀 **Aggressive Dagger caching** — Incremental builds reuse cached stages so subsequent builds take 99% less time

---

## 🏗️ Architecture

| Component | Technology | Purpose | Status |
|-----------|------------|---------|--------|
| Kernel | Linux | System foundation | ✅ Working |
| Init System | systemd | Service management | ✅ Working |
| Filesystem | Btrfs (read-only) | Immutable system image with overlay writes | ✅ Working |
| Container Runtime | Distrobox | Application isolation and compatibility | 📋 Planned |
| Desktop Environment | [Cosmic Desktop](https://github.com/pop-os/cosmic-epoch) | GPU-accelerated, Wayland-native UI | ✅ Installed |
| Package Management | Portage + custom overlays | Gentoo source-based + curated bundles | ✅ Working |
| AI Agent | BtrMind | BTRFS monitoring and optional cleanup | Monitor-only by default |
| AI Agent | (future) | Portage optimization | 📋 Planned |

> **Default install size**: the current image ships **905 packages** (Gentoo, including the full build toolchain for local `emerge` workflows); the Arch variant ships **536** (binary packages, no compiler toolchain).

### Directory Layout

```
/                   # ROOTS partition (read-only base system)
├── efi/            # EFI System Partition (automounted on access)
├── etc/            # Btrfs subvolume on OVERLAY (writable, snapshotted)
├── var/            # Btrfs subvolume on OVERLAY (writable, snapshotted)
├── home/           # Btrfs subvolume on HOME (user data)
└── overlay/        # OVERLAY partition top-level (snapshot store)
```

### Key Design Decisions

- **Read-only root** — System files protected from accidental or malicious modification
- **Btrfs subvolumes for state** — `/etc` and `/var` are real subvolumes (overlayfs across partitions breaks with EXDEV), snapshotted by `regicide-update`
- **Atomic updates** — Safe, transactional system updates via `regicide-update` (packages) and `regicide-image` (base image)
- **Rollback capability** — `regicide-rollback` restores snapshotted subvolumes at next boot
- **Distrobox integration** — Seamless containerized application environment with full distro compatibility

---

## 📥 Installation

> **Note**: The installer implements a basic UEFI install flow, but bare-metal installation remains unverified. The build system supports a live SquashFS image, QCOW2 VM image, and live ISO (`--iso` flag, GRUB + dracut dmsquash-live). Fresh current-source image certification is pending; see [STATUS.md](STATUS.md).

### Requirements

- 64-bit x86 processor
- 12GB disk space minimum (20GB recommended)
- UEFI firmware
- Internet connection
- Existing Linux live environment (e.g., Fedora Workstation) for bare-metal installs

### Verified operational command patterns

Run image installation and real cleanup commands as root. Replace placeholder paths, digests, and whole-disk devices with reviewed values.

```bash
installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
regicide-image install /path/to/image.tar.xz --allow-unverified
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

`--allow-unverified` is **development-only**. Use a 64-character hexadecimal SHA256 digest for normal local installs. The installer stages and verifies the selected local or remote image before partitioning, and remote `Manifest.toml` version entries must contain `sha256`; missing or malformed digests fail preflight. Installer metadata requests have total deadlines, while downloads use connection and stalled-response/chunk timeouts without imposing a total deadline on a healthy slow body.

`regicide-image` extracts into a staging directory on the destination Btrfs filesystem, validates archive paths and links, preserves numeric archive owners, and transactionally hands off staged entries with rollback on handoff failure. BtrMind's shipped configuration and systemd service are monitor-only by default. The service executes `/usr/bin/btrmind --dry-run --config /etc/btrmind/config.toml run`. Real cleanup requires an explicit root invocation and `dry_run = false` in `/etc/btrmind/config.toml`; BtrMind runs subprocesses asynchronously with timeouts and terminates children that exceed their deadlines.

### Build from Source

The recommended way to build RegicideOS is with the Catalyst-based build scripts in `build-system/catalyst/`.

#### Dependencies

You need a Gentoo host or container with Portage, plus Catalyst and the VM builder tools:

```bash
emerge -av dev-util/catalyst app-arch/pixz sys-fs/squashfs-tools
emerge -av app-emulation/qemu sys-fs/cryptsetup
```

#### 1. Build the Catalyst stage4 + SquashFS

**Option A: Catalyst (requires a Gentoo host)**

```bash
cd build-system/catalyst
sudo ./build.sh
```

**Option B: Dagger (requires a rootful Docker or Podman runtime)**

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
```

> **Note:** the Dagger engine image needs to create the `dagger0` bridge, so it
> cannot run under **rootless Podman**. If your default `docker` endpoint is a
> rootless Podman socket, start the rootful Podman socket and point Dagger at it:
>
> ```bash
> sudo systemctl enable --now podman.socket
> DOCKER_HOST=unix:///run/podman/podman.sock sudo -E dagger run python build-system/dagger_pipeline.py --plain
> ```
>
> **Note:** when the pipeline runs as root (including under `sudo` with a rootful Podman socket), the host must have `mksquashfs` installed to create the SquashFS image. On Gentoo install `sys-fs/squashfs-tools`; on Fedora/Arch install `squashfs-tools`.

The Dagger pipeline splits the build into six cacheable stages in `build-system/catalyst/stages/`. The COSMIC stage compiles many Rust packages from source, so the first run can take several hours; subsequent runs reuse cached stages and the `distfiles`/`binpkgs` cache volumes and can take 99% less time. Use `--plain` (or set `DAGGER_PROGRESS=plain`) to stream plain text logs instead of the interactive TUI.

Two build modes are available:

```bash
# Main pipeline (default): reuse binary packages via --usepkg for fast rebuilds
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain

# From-source pipeline: full recompile; still populates the binpkg cache volume
REGICIDE_USE_BINPKGS=0 DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
```

> **Tip:** for faster local builds without Sigstore signing, add `--skip-sign`:
> ```bash
> DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --skip-sign
> ```
> This skips cosign artifact signing, which requires interactive browser authentication
> for keyless mode or a cosign key pair for local signing.

Both methods produce:
- `build-system/catalyst/output/stage4-amd64-systemd-cosmic.tar.xz`
- `build-system/catalyst/output/regicide-cosmic.img` (live SquashFS image)

#### 2. Build a bootable QCOW2 VM image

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

> **Historical boot evidence**: unencrypted and encrypted QCOW2 images were previously observed reaching a serial-console login prompt and the COSMIC greeter. Fresh current-source image certification remains pending. Prebuilt live ISOs are available in [v0.0.1](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1). The default user is `regicide` with password `regicide`; the root password is intentionally unset, so manage root via `sudo passwd root` after login. The LUKS passphrase for the encrypted example is `regicide-secure-test`.

#### 3. Try the prebuilt live ISO

Download the split ISO chunks from the [v0.0.1 release](https://github.com/awdemos/RegicideOS/releases/tag/v0.0.1), reassemble, and verify:

```bash
# RegicideOS (Gentoo + COSMIC)
cat regicide-cosmic-amd64.iso.part* > regicide-cosmic-amd64.iso
sha256sum -c regicide-cosmic-amd64.iso.sha256

# RegicideOSArch (Arch + COSMIC)
cat regicide-arch.iso.part* > regicide-arch.iso
sha256sum -c regicide-arch.iso.sha256
```

Both ISOs boot under UEFI in QEMU/virt-manager or can be written to a USB drive to boot on bare metal. Identify the USB device (`/dev/sdX`), unmount any partitions on it, and write the ISO:

```bash
sudo umount /dev/sdX*
sudo dd if=regicide-cosmic-amd64.iso of=/dev/sdX bs=4M status=progress conv=fsync
```

Or use the helper script in the repo, which defaults to the built ISO and verifies the write:

```bash
./scripts/flash-usb.sh /dev/sdX
```

**Regenerate the live ISO from an existing build:**

If you already rebuilt the SquashFS (`regicide-cosmic.img`) and want a matching bootable ISO without recompiling the entire stage4, reuse the existing tarball and SquashFS:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py \
  --plain \
  --iso \
  --from-tarball build-system/catalyst/output/stage4-amd64-systemd-cosmic.tar.xz \
  --from-squashfs build-system/catalyst/output/regicide-cosmic.img \
  --skip-sign
```

#### 4. Install to bare metal

Boot an existing Linux live environment, clone the repo, build the installer, and point it at the local SquashFS image (`regicide-cosmic.img`). The `.img` is **not** a bootable USB image; it is the ROOTS filesystem that the installer deploys:

```bash
cargo build --release -p installer
test -x .cargo-targets/target/release/installer
sudo ./.cargo-targets/target/release/installer \
    --image build-system/catalyst/output/regicide-cosmic.img \
    --checksum <64-hex-digest> \
    /dev/sdX
```

### AI Agent Installation Procedure

This section gives deterministic, observable steps an AI agent can follow to build and install RegicideOS. Each step includes a success criterion you can verify automatically. All paths assume the repo was cloned into the current working directory.

> **Agent prerequisites**: a Gentoo host or container with Portage, root access, `/dev/kvm`, and the tools installed with `emerge -av dev-util/catalyst app-arch/pixz sys-fs/squashfs-tools app-emulation/qemu sys-fs/cryptsetup`.

#### A. Build the Catalyst stage4 + SquashFS from source

1. Enter the Catalyst build directory and run the stage4/SquashFS builder.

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

#### B. Build an encrypted bootable QCOW2 VM image from the stage4/SquashFS

1. Create a passphrase file **without a trailing newline**. The example passphrase below is `regicide-secure-test`.

   ```bash
   printf 'regicide-secure-test' > /tmp/regicide-passphrase.txt
   ```

   > **Important**: a trailing newline becomes part of the LUKS key when `cryptsetup` reads the file, so typing the passphrase interactively later will fail. Use `printf` (not `echo`) to avoid a newline.

2. Build the encrypted QCOW2 image from the stage4 tarball and the SquashFS image produced in step A.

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

4. Verify the image has a valid partition table.

   ```bash
   sudo parted -s "$(pwd)/output/regicide-cosmic.qcow2" print > /dev/null 2>&1
   ```

5. Success criterion: the build prints `RegicideOS QEMU image build complete!`, exit code is `0`, and the QCOW2 file exists and has a partition table.

> **LUKS passphrase**: if you use the example encrypted build, the passphrase is `regicide-secure-test`.

#### D. Boot the generated QCOW2 image in QEMU

1. Ensure no other QEMU process is holding the image, then copy `OVMF_VARS.fd` so the UEFI firmware can create a boot entry.

   ```bash
   pkill -9 -f 'qemu-system-x86_64' 2>/dev/null || true
   cp /usr/share/OVMF/OVMF_VARS.fd /tmp/ovmf-vars.fd
   ```

2. Boot the image with UEFI and a serial console.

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

3. For encrypted images, enter the LUKS passphrase `regicide-secure-test` when prompted.

4. Success criterion: the VM reaches the COSMIC greeter or serial login prompt. Log in as `regicide` / `regicide` and run `systemctl status systemd-logind` to confirm it is `active (running)`.

#### E. Observe the VM in a GUI window

If you are on a host with a display server, launch the VM with a SPICE console instead of `-nographic`:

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

Then attach a SPICE viewer:

```bash
remote-viewer spice://localhost:5920
```

For encrypted images, enter the LUKS passphrase `regicide-secure-test` in the VM window when prompted.

#### F. Install to bare metal from the live SquashFS image

1. Boot the target machine from an existing Linux live environment, clone the repo, and build the installer from the repository root.

   ```bash
   cargo build --release -p installer
   ```

2. Verify the installer binary exists at the target directory selected by `.cargo/config.toml`.

   ```bash
   test -x "$(pwd)/.cargo-targets/target/release/installer"
   ```

3. Identify the target disk, calculate the image digest with `sha256sum`, and run the installer against the local SquashFS image. Replace the digest placeholder and `/dev/sdX` with the actual values. Verification and staging complete before partitioning begins.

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

#### Troubleshooting notes for AI-agent builds

- **`/tmp` may be a tmpfs and can fill up**. The Catalyst wrapper stages builds under `/var/tmp/catalyst`, but monitor `/tmp` if you write other files there:

  ```bash
  df -h /tmp
  ```

  If `/tmp` is near capacity, move temporary files to `/var/tmp` instead. GTK applications may crash with "Disk quota exceeded" when `/tmp` is full, even though your home directory has space.

- **`remote-viewer`/GTK apps may fail under quota or in a headless session**. The VM builder exposes a SPICE display on port `5920` by default. If you need a display, attach to it:

  ```bash
  remote-viewer spice://localhost:5920
  ```

  If GTK cannot open a display, boot the generated image manually with `-nographic` using the command in step D above and inspect the serial console output.

- **LUKS passphrase reminder**: the example encrypted build uses passphrase `regicide-secure-test`. Keep this value available for unlocking or decrypting the image later.

### Live ISO / VNC boot verification

You can boot the live ISO headlessly and attach a VNC viewer to watch the COSMIC greeter come up:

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

Then connect any VNC client to `localhost:5900` and log in as `regicide` / `regicide` over forwarded SSH on port `2225`.

### Automated Configuration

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

---

## 🤖 AI Integration Roadmap

| Phase | Feature | Status |
|-------|---------|--------|
| Now | BtrMind local AI assistant | Source tests pass; monitor-only by default |
| 2026 | Package optimization AI | 📋 Planned |
| 2026 | Predictive system maintenance | 📋 Planned |
| 2026 | Intelligent resource allocation | 📋 Planned |
| 2027 | Natural language system control | 📋 Planned |
| 2027 | Kernel migration | 📋 Planned |

---

## 🗺️ Roadmap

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

---

## 🤝 Contributing

We particularly need help with:

- 🦀 **Rust development** — Rewriting system components in Rust
- 🤖 **AI integration** — Implementing intelligent system features
- 📦 **Overlay creation** — Developing useful package collections
- 📝 **Documentation** — Improving guides and references
- 🧪 **Testing** — Bug reports and verification

**Found a bug?** Please [file an Issue](https://github.com/RegicideOS/RegicideOS/issues) with detailed logs, the command you ran, and your environment so we can reproduce it.

---

## 📜 License

RegicideOS is licensed under the **GNU General Public License v3.0**.

Built on the excellent foundation of Gentoo Linux and the COSMIC Desktop ecosystem.

---

<div align="center">

**© 2026 Andrew White · RegicideOS Project**

</div>
