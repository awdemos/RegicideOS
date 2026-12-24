# RegicideOS Build System

## Overview

This directory contains the build infrastructure for RegicideOS. The build uses **Catalyst** (Gentoo's official stage builder) to create stage4 tarballs, which are then converted to SquashFS images for live ISO deployment or directly deployed to ROOTS partitions.

## Architecture

```
build-system/
├── catalyst/           # Catalyst specs, scripts, and overlays
│   ├── stage4-systemd-cosmic.spec   # COSMIC desktop stage4 spec
│   ├── stage4-systemd-cosmic.sh     # Post-build configuration
│   ├── build.sh                     # Catalyst build wrapper script
│   ├── build-vm-image.sh            # Bootable QCOW2 image builder
│   ├── overlay/                     # Base overlay (repos.conf)
│   └── cosmic-overlay/              # COSMIC-specific portage config
├── dagger_pipeline.py  # Dagger CI/CD orchestration
├── dagger.py           # Legacy aspirational Dagger config (deprecated)
└── regicide_image_builder.py  # Legacy image builder (deprecated)
```

## Quick Start

### Prerequisites

You need a Gentoo system (or chroot) with Catalyst and the VM builder tools installed:

```bash
emerge -av dev-util/catalyst app-arch/pixz sys-fs/squashfs-tools
emerge -av app-emulation/qemu sys-fs/cryptsetup
```

### Build COSMIC Desktop

```bash
cd build-system/catalyst
sudo ./build.sh
```

This produces:
- a stage4 tarball at `/var/tmp/catalyst/builds/default/stage4-amd64-systemd-cosmic.tar.xz`
- a live SquashFS image at `build-system/catalyst/output/regicide-cosmic.img`

### Build a Bootable QCOW2 VM Image

`build-vm-image.sh` creates a fully bootable QCOW2 disk image from the Catalyst stage4 tarball. It boots the stage4 rootfs inside a KVM VM and runs `build-qemu-image.sh` against a virtio block device, so it works in environments without loop device support.

```bash
cd build-system/catalyst

# Basic unencrypted image
sudo ./build-vm-image.sh \
    --squashfs output/regicide-cosmic.img \
    output/stage4-amd64-systemd-cosmic.tar.xz \
    output/regicide-cosmic.qcow2 20G

# Encrypted image with LUKS2
printf 'regicide-secure-test' > /tmp/regicide-passphrase.txt
sudo ./build-vm-image.sh \
    --encrypt --passphrase-file /tmp/regicide-passphrase.txt \
    --squashfs output/regicide-cosmic.img \
    output/stage4-amd64-systemd-cosmic.tar.xz \
    output/regicide-cosmic-enc.qcow2 20G
```

> **Current status**: the Dagger/Catalyst pipeline builds both `output/regicide-cosmic.qcow2` (unencrypted) and `output/regicide-cosmic-enc.qcow2` (encrypted). The images boot to a serial-console login prompt and reach the COSMIC greeter. The default user is `regicide` with password `regicide`; the root password is intentionally unset, so set it with `sudo passwd root` after login. The example LUKS passphrase is `regicide-secure-test`.

Arguments:
- `stage4-tarball` (required): path to the stage4 `.tar.xz` tarball
- `output-qcow2` (optional): path for the output `.qcow2` file. Default is `output/regicide-qemu.qcow2`. Example verified outputs are `output/regicide-cosmic.qcow2` (unencrypted) and `output/regicide-cosmic-enc.qcow2` (encrypted).
- `disk-size` (optional): disk size for the image, e.g. `20G` (default: `20G`)
- `--encrypt`: encrypt the ROOTS partition with LUKS2
- `--passphrase-file`: path to a file containing the LUKS passphrase (required with `--encrypt`; use `-` for stdin)
- `--squashfs`: path to the live SquashFS image used to extract the kernel and initramfs (optional; the script discovers the SquashFS next to the stage4 tarball or in common output directories)

A SPICE display is exposed on port `5920` during the VM build. Watch the build with:

```bash
remote-viewer spice://localhost:5920
```

### Boot the QCOW2 Image

#### Serial console

Boot the generated image with UEFI and a serial console. The unencrypted image is `output/regicide-cosmic.qcow2`; the encrypted image is `output/regicide-cosmic-enc.qcow2`.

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
    -hda output/regicide-cosmic.qcow2
```

For encrypted images, enter the LUKS passphrase `regicide-secure-test` when prompted. Log in as `root` / `regicide` and run `systemctl status systemd-logind` to verify it is `active (running)`.

#### GUI window (SPICE)

To observe the VM in a graphical window, launch it with a SPICE display instead of `-nographic`:

```bash
cp /usr/share/OVMF/OVMF_VARS.fd /tmp/ovmf-gui.fd
qemu-system-x86_64 \
    -enable-kvm -m 8G -smp 4 -cpu host -machine type=q35,accel=kvm \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE.fd \
    -drive if=pflash,format=raw,file=/tmp/ovmf-gui.fd \
    -vga qxl -spice port=5920,disable-ticketing=on \
    -serial file:/tmp/regicide-gui-serial.log \
    -hda output/regicide-cosmic.qcow2
```

Then attach `remote-viewer`:

```bash
remote-viewer spice://localhost:5920
```

For encrypted images, enter the LUKS passphrase `regicide-secure-test` in the VM window. If `remote-viewer`/GTK fails (common when `/tmp` is full), use the serial-console command above.

### Create Live Image Manually

If you only need the SquashFS and have already built the stage4 tarball:

```bash
mkdir /tmp/cosmic-root
tar -C /tmp/cosmic-root -xpJf /var/tmp/catalyst/builds/default/stage4-amd64-systemd-cosmic-*.tar.xz
mksquashfs /tmp/cosmic-root regicide-cosmic.img -comp zstd -Xcompression-level 1
```

### Deploy to ROOTS

```bash
mount /dev/disk/by-label/ROOTS /mnt
cp regicide-cosmic.img /mnt/roots/
sync
umount /mnt
```

## Dagger CI/CD

Dagger is used as an **orchestration layer**, not a replacement for Catalyst. The actual OS build is done by `build-system/catalyst/stages/*.sh` scripts inside a Gentoo stage3 container. Dagger provides:

- Reproducible CI/CD builds
- Per-stage caching via separate `withExec` calls
- Multi-arch orchestration
- Clean environment isolation

### Usage

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain
```

> **Note:** the Dagger engine image needs to create the `dagger0` bridge, so it
> cannot run under **rootless Podman**. Use a rootful Docker or Podman runtime.
> If your default `docker` endpoint is rootless Podman, start the rootful socket:
>
> ```bash
> sudo systemctl enable --now podman.socket
> DOCKER_HOST=unix:///run/podman/podman.sock sudo -E dagger run python build-system/dagger_pipeline.py --plain
> ```

The pipeline runs six cacheable stages. Use `--plain` (or set `DAGGER_PROGRESS=plain`) to stream plain text logs instead of the interactive TUI, which is easier to read in agent/CI environments:

1. `stages/stage1-setup.sh` — stage3 seed and Portage snapshot
2. `stages/stage2-sync.sh` — Portage sync and `@world` update
3. `stages/stage3-base.sh` — base system packages
4. `stages/stage4-cosmic.sh` — COSMIC desktop packages
5. `stages/stage5-regicide.sh` — RegicideOS tools
6. `stages/stage6-finalize.sh` — post-build config and stage4 tarball

> **Note**: the COSMIC stage compiles many Rust packages from source. The first build can take several hours. Every emerge runs with `--usepkg --binpkg-respect-use=y` (set via `EMERGE_DEFAULT_OPTS` in `stage2-sync.sh`), so subsequent runs reuse the binary packages accumulated in the `binpkgs` Dagger cache volume instead of recompiling, making them much faster. Set `REGICIDE_USE_BINPKGS=0` to force full source builds.

### Speed-first defaults

Builds prioritize wall-clock speed by default:

- xz tarballs and SquashFS use level 1 compression with `nproc - 1` workers, leaving one CPU idle on multi-CPU hosts. `REGICIDE_BUILD_JOBS` overrides the worker count.
- Artifact chunks export with up to four concurrent workers. Set `REGICIDE_EXPORT_JOBS` to a value from 1 through 4 to change that limit.
- Package arrays share one Portage dependency-resolution pass per stage, and Portage worker and load-average limits are explicit.
- Fresh Dagger rootfs trees feed SquashFS and live-initrd generation directly. `--from-tarball` retains the extraction fallback.
- Dagger uploads only required source inputs, and one synchronized Portage tree is reused by the outer tooling container and inner rootfs.
- `stage7-check.sh` extracts stage4 once for both SBOM generation and verification.

The existing Dagger binpkg volume remains the warm local cache. The pipeline also writes `output/regicide-binpkgs-<arch>.tar` and its `.manifest` when package metadata changes. Copy both files to another checkout to populate an empty cache volume there. The archive is uncompressed because binpkgs are already compressed, and its member paths are validated before import.

Successful builds write `output/regicide-build-metrics.json` with worker counts, orchestrator stage durations, total duration, and artifact sizes. Metrics do not contain host paths or environment values.

To reuse an existing stage4 tarball or SquashFS, pass:

```bash
DAGGER_PROGRESS=plain dagger run python build-system/dagger_pipeline.py --plain --from-tarball ./output/stage4-amd64-systemd-cosmic.tar.xz --from-squashfs ./output/regicide-cosmic.img
```

Environment knobs:

- `REGICIDE_USE_BINPKGS=0` — force full source builds, bypassing the local binpkg cache.
- `REGICIDE_BINPKGS_DIR=<path>` — override the chroot PKGDIR (defaults to the `regicide-binpkgs-v5` Dagger cache volume in Dagger, or `var/cache/binpkgs` inside the rootfs for manual builds).
- `REGICIDE_BUILD_JOBS=<count>` — override compression and Portage workers. The default is `nproc - 1`, with a minimum of 1.
- `REGICIDE_EXPORT_JOBS=<1-4>` — override concurrent artifact chunk exports. The default is `min(4, build jobs)`.
- `REGICIDE_DEFER_FLATPAKS=0` — install the heavy Flatpak apps (protonvpn, OpenCode, BoxBuddy, SoundRecorder, virt-manager) at build time instead of via the first-boot `regicide-deferred-flatpaks.service`. ungoogled-chromium (the bundled browser, with a "Chromium" desktop-search entry) always installs at build time. Firefox is not shipped. Rio is not pre-installed.
- `REGICIDE_COSMIC_BINPKG_ONLY=1` — install COSMIC from cached binary packages (`--usepkgonly`) instead of compiling the Rust stack from source. Fails closed when PKGDIR is cold: run a normal build once to populate the binpkg cache first.
- `REGICIDE_INCLUDE_REGICIDEDB=0` — exclude regicideDB from the image. Default is `1` (install `regidicedb` + `regidicedb-server` + a systemd unit into `/usr/local/bin` and `/var/lib/regidicedb`).
- `REGICIDEDB_BIN_DIR=<path>` — directory containing prebuilt `regidicedb` and `regidicedb-server` binaries (amd64 only). Only amd64 builds install a binary; arm64 builds always skip with a loud warning. The unit is not enabled by default; after first boot, set `REGICIDEDB_ADMIN_TOKEN` via `systemctl edit regidicedb` and `systemctl enable --now regidicedb`.
