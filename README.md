# RegicideOS

<!-- product-intro-video -->
<a href="https://github.com/awdemos/RegicideOS/releases/download/intro-video/awdemos-RegicideOS-intro.mp4?v=3"><img src="https://github.com/awdemos/RegicideOS/releases/download/intro-video/awdemos-RegicideOS-preview.gif?v=3" alt="RegicideOS intro video preview (click for full video with sound)" width="100%"></a>

<p align="center"><a href="https://github.com/awdemos/RegicideOS/releases/download/intro-video/awdemos-RegicideOS-intro.mp4?v=3">Watch or download the intro video with sound (MP4)</a> | <a href="https://github.com/awdemos/RegicideOS/releases/download/intro-video/awdemos-RegicideOS-poster.jpg?v=3">Poster image</a></p>
<!-- /product-intro-video -->


RegicideOS is an immutable Linux distribution built from a Gentoo stage4 base (a prebuilt Gentoo base system tarball) with a read-only Btrfs root filesystem and the COSMIC desktop as the default environment. This repository holds the build pipeline, a Rust installer, and Python update and rollback tools.

> **Development status:** The Dagger and Catalyst pipeline builds stage4, SquashFS, QCOW2, and live ISO artifacts. The repository includes a populated COSMIC overlay. Full production certification is not claimed: disposable OS-image certification is a separate release gate, and bare-metal installation is unverified. See [STATUS.md](STATUS.md) for the recorded evidence.

[![Rust](https://img.shields.io/badge/Rust-000000?style=for-the-badge&logo=rust&logoColor=white)](https://www.rust-lang.org/)
[![Linux](https://img.shields.io/badge/Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black)](https://kernel.org/)
[![Btrfs](https://img.shields.io/badge/Btrfs-8db600?style=for-the-badge&logo=linux&logoColor=white)](https://btrfs.wiki.kernel.org/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg?style=for-the-badge)](https://www.gnu.org/licenses/gpl-3.0)

**Latest release (draft):** [RegicideOS v1.0.2](https://github.com/awdemos/RegicideOS/releases/tag/v1.0.2). Bootable live ISOs for RegicideOS (Gentoo) and RegicideOSArch (Arch), published in split chunks with SHA256 checksums because GitHub caps individual assets at 2 GiB.

[Install and build](#install-and-build) · [Documentation](#documentation) · [Roadmap](#roadmap) · [Contributing](#contributing)

## What it does

The root filesystem is a read-only Btrfs volume, and stateful data lives on separate subvolumes. Updates are prepared offline, verified, and swapped atomically. The live image is a SquashFS (a compressed read-only filesystem) produced by the Catalyst and Dagger pipeline, so the image that boots is the image that was validated.

Two tools do the work:

- **Catalyst**, Gentoo's release-building tool, assembles the stage4 tarball and the SquashFS image.
- **Dagger**, a container-based build runner, drives the same stages as cached, repeatable steps so later builds reuse compiled output instead of starting over.

System components move to Rust where possible, and the repository also carries BtrMind, a small Btrfs maintenance agent written in Rust.

## One family, one build system

RegicideOS is the primary Gentoo base. [RegicideOSArch](https://github.com/awdemos/RegicideOSArch) is the Arch variant, with a WSL (Windows Subsystem for Linux) path and an ARM64 path. RegicideOSArch uses binary `pacman` packages and ships a dedicated `dagger_pipeline_wsl.py` pipeline that produces a WSL2-ready rootfs tarball for `wsl --import`.

Both distributions share one build discipline. Dagger drives repeatable, cached stages. Catalyst and Dagger produce the stage4 tarball, SquashFS image, QCOW2 (QEMU copy-on-write disk image), and live ISO. Published images carry SHA256 checksums.

## Security is a practice

Security here is a set of mechanisms you can check. RegicideOS uses an immutable Btrfs root, snapshot and rollback tooling through `regicide-update`, `regicide-image`, and `regicide-rollback`, SHA256-verified images, and installer preflight that stages and verifies an image before partitioning. Archive extraction is validated, with numeric owners preserved and rollback on handoff failure. BtrMind ships monitor-only by default. Containers move toward a rootless direction.

Status gates are explicit. Final security review, disposable OS-image certification, fresh current-source image certification, and bare-metal installation are not claimed. See [STATUS.md](STATUS.md) for current evidence.

Safety notes, each stated once:

- Use a 64-character hexadecimal SHA256 digest for normal installs. `--allow-unverified` is development-only.
- `regicide-cosmic.img` is the ROOTS filesystem (the root filesystem partition image), not a bootable USB image.
- Write the LUKS (Linux disk encryption) passphrase file with `printf`, not `echo`. A trailing newline becomes part of the key.
- Dagger needs a rootful Docker or Podman runtime. Rootless Podman cannot create the `dagger0` bridge. A root-run pipeline needs `mksquashfs` on the host.
- BtrMind service defaults to dry-run monitoring. Real cleanup requires explicit root invocation and `dry_run = false`.

## Install and build

The installer implements a basic UEFI (Unified Extensible Firmware Interface) install flow. Bare-metal installation remains unverified, and fresh current-source image certification is pending. See [STATUS.md](STATUS.md).

### Requirements

- 64-bit x86 processor
- 12GB disk space minimum (20GB recommended)
- UEFI firmware
- Internet connection
- Existing Linux live environment (e.g., Fedora Workstation) for bare-metal installs

### Prerequisites for building

Which tools each part of this README needs:

- **Rust toolchain with `cargo`**: building the `installer` and `btrmind` crates.
- **Python 3.12 or newer, plus `uv`**: the `regicide-update`, `regicide-rollback`, and `regicide-image` tools. `pyproject.toml` requires Python 3.12+, and `uv.lock` is committed, so use `uv sync` to create the environment.
- **Dagger CLI**: every `dagger run ...` command below. Install it from [dagger.io](https://dagger.io), and give Dagger a rootful Docker or Podman socket.
- **Catalyst and friends on a Gentoo host**: `dev-util/catalyst`, `app-arch/pixz`, `sys-fs/squashfs-tools`, `app-emulation/qemu`, `sys-fs/cryptsetup`. Portage is Gentoo's package manager, invoked with `emerge`.
- **QEMU and OVMF** (UEFI firmware for QEMU) for booting the QCOW2 images.

### Command forms used below

The committed `.cargo/config.toml` sets a custom cargo target directory, so `cargo build --release -p installer` puts the binary at `.cargo-targets/target/release/installer`. That is the path used throughout. Run image installation and real cleanup commands as root, and replace placeholder paths, digests, and whole-disk devices with reviewed values.

```bash
sudo ./.cargo-targets/target/release/installer --image /path/to/regicide-cosmic.img --checksum <64-hex-digest> /dev/sdX
regicide-image install /path/to/image.tar.xz --checksum <64-hex-digest>
btrmind --dry-run --config /etc/btrmind/config.toml run
sudo btrmind --config /etc/btrmind/config.toml cleanup
```

Remote `Manifest.toml` version entries must contain `sha256`; missing or malformed digests fail preflight. Installer metadata requests have total deadlines, and downloads use connection and stalled-response timeouts without a total deadline on a healthy slow body. `regicide-image` stages into a validated directory before handoff.

### Build from source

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

> For faster local builds without Sigstore signing (Sigstore is a service for signing and verifying build artifacts, and `cosign` is its signing tool), add `--skip-sign`:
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
sudo env REGICIDE_LUKS_PASSPHRASE="$(cat /tmp/regicide-passphrase.txt)" ./build-vm-image.sh \
    --encrypt --passphrase-file /tmp/regicide-passphrase.txt \
    --squashfs output/regicide-cosmic.img \
    output/stage4-amd64-systemd-cosmic.tar.xz \
    output/regicide-cosmic-enc.qcow2 20G
```

The example passphrase used in this README is `regicide-secure-test`. Keep it available if you want to unlock or decrypt the image later.

Boot evidence for these images, including what was observed on the serial console and at the COSMIC greeter, is recorded in [STATUS.md](STATUS.md). Fresh current-source image certification is pending. Prebuilt live ISOs are in the [v1.0.2 draft](https://github.com/awdemos/RegicideOS/releases/tag/v1.0.2). The default user is `regicide` with password `regicide`; root has no password set, so manage root with `sudo passwd root` after login.

#### Live ISO

Download the split ISO chunks from the [v1.0.2 release](https://github.com/awdemos/RegicideOS/releases/tag/v1.0.2), reassemble, and verify:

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

Boot an existing Linux live environment, clone the repo, build the installer, and point it at the local SquashFS image.

```bash
cargo build --release -p installer
test -x .cargo-targets/target/release/installer
sudo ./.cargo-targets/target/release/installer \
    --image build-system/catalyst/output/regicide-cosmic.img \
    --checksum <64-hex-digest> \
    /dev/sdX
```

Verification and staging complete before partitioning. Success means the installer exits `0` and the target disk has a partition table with a `ROOTS` partition:

```bash
sudo parted -s /dev/sdX print | grep -q ROOTS
```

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

## Boot the images in QEMU

The steps below assume the QCOW2 image from the previous section and OVMF firmware installed at the standard paths.

Serial console, no display:

```bash
pkill -9 -f 'qemu-system-x86_64' 2>/dev/null || true
cp /usr/share/OVMF/OVMF_VARS.fd /tmp/ovmf-vars.fd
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

For encrypted images, enter the passphrase when prompted. Log in as `regicide` / `regicide` and run `systemctl status systemd-logind` to confirm it is `active (running)`.

On a host with a display server, use a SPICE (Simple Protocol for Independent Computing Environments, QEMU's remote display protocol) console instead of `-nographic`:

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

Attach a viewer:

```bash
remote-viewer spice://localhost:5920
```

If a display is unavailable, boot with `-nographic` and read the serial console. If `/tmp` is a tmpfs it can fill up, and GTK applications may then report "Disk quota exceeded"; check with `df -h /tmp` and move temporary files to `/var/tmp`.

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

Connect a VNC client to `localhost:5900` and log in as `regicide` / `regicide`, or use SSH on forwarded port `2225`.

## Documentation

- [Handbook.md](Handbook.md)
- [DESIGN.md](DESIGN.md)
- [ARCHITECTURE_ANALYSIS.md](ARCHITECTURE_ANALYSIS.md)
- [INSTALLATION_ARCHITECTURE.md](INSTALLATION_ARCHITECTURE.md)
- [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md)
- [STATUS.md](STATUS.md)
- [docs/](docs)
- [build-system/README.md](build-system/README.md)
- [ai-agents/btrmind/README.md](ai-agents/btrmind/README.md)

## Roadmap

The table below is intent, not a commitment. [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md) carries the detail.

### AI integration

| Phase | Feature | Status |
|-------|---------|--------|
| Now | BtrMind local AI assistant | Source tests pass; monitor-only by default |
| 2026 | Package optimization AI | Planned |
| 2026 | Predictive system maintenance | Planned |
| 2026 | Intelligent resource allocation | Planned |
| 2027 | Natural language system control | Planned |
| 2027 | Kernel migration | Planned |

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

Found a bug? Please [file an Issue](https://github.com/awdemos/RegicideOS/issues) with detailed logs, the command you ran, and your environment so we can reproduce it.

## License

RegicideOS is licensed under the **GNU General Public License v3.0**.

Built on the foundation of Gentoo Linux and the COSMIC Desktop ecosystem.

**© 2026 Andrew White · RegicideOS Project**


---

## Related book

**[Managing Linux NVIDIA Drivers](https://leanpub.com/managing-linux-nvidia-drivers)** by Andrew White: A 25-chapter field guide to Linux NVIDIA drivers, DKMS/akmods, Secure Boot MOK, Wayland/HDMI debugging, power management, open-source GPU doctor tools, CUDA, and OOM-safe AI inference.

Read the free sample and details on [Leanpub](https://leanpub.com/managing-linux-nvidia-drivers). Launch coupon link ($15, 100 copies): https://leanpub.com/managing-linux-nvidia-drivers/c/NV15

All 5 of Andrew White's technical books are also available together in the [Systems and AI Engineering Bundle](https://leanpub.com/b/andrew-white-systems-ai-library) ($45, free samples on each book page).
