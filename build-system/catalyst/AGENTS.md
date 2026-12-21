# Catalyst Build System Knowledge Base

**Scope**: `build-system/catalyst/`

## OVERVIEW
Gentoo Catalyst stage4 builder for RegicideOS: produces a stage4 tarball and a live SquashFS image, plus bootable QCOW2 VM images.

## STRUCTURE
```
build-system/catalyst/
├── build.sh                     # Root-required Catalyst wrapper
├── stage4-systemd-cosmic.spec   # Stage4 package/profile spec
├── stage4-systemd-cosmic.sh     # Shared native/Dagger chroot finalization
├── stage-update-sources.sh      # Stage update tools and desktop assets
├── build-vm-image.sh            # Bootable QCOW2 builder (KVM-based)
├── build-qemu-image.sh          # In-VM disk image installer
├── vm-builder.sh                # Script run inside the builder VM
├── run-qemu.sh                  # Launch a built QCOW2
├── stages/                      # Dagger cacheable stage scripts
│   ├── common.sh
│   ├── stage1-setup.sh
│   ├── stage2-sync.sh
│   ├── stage3-base.sh
│   ├── stage4-cosmic.sh
│   ├── stage5-regicide.sh
│   ├── stage6-finalize.sh
│   └── stage7-check.sh          # Shared SBOM and verification extraction
├── overlay/                     # Base Portage overlay config
└── cosmic-overlay/              # Vendored COSMIC desktop overlay
```

## WHERE TO LOOK
| Task | Location | Notes |
|------|----------|-------|
| Add/remove stage4 packages | `stage4-systemd-cosmic.spec` | Profile comes from `stages/common.sh` per `REGICIDE_INIT` |
| Change post-build config | `stage4-systemd-cosmic.sh` | Shared by native Catalyst and stage6; root password unset, user setup, service enables, dracut |
| Switch init system | `stages/common.sh` + `--init` | See INIT VARIANTS below |
| Build the OS image | `build.sh` | Requires root + `dev-util/catalyst` on a Gentoo host |
| Build a QCOW2 VM image | `build-vm-image.sh` | Boots stage4 in KVM to avoid loop-device limits |
| Encrypted ROOTS image | `build-qemu-image.sh` | LUKS2 + custom `99regicide-crypt` dracut module |
| CI/CD cacheable stages | `stages/*.sh` | Consumed by `../dagger_pipeline.py` |
| COSMIC overlay QA | `cosmic-overlay/.github/workflows/qa-check.yml` | Runs `scripts/simple-qa-check.py` |

## INIT VARIANTS
OpenRC is a first-class init axis alongside systemd, selected by `REGICIDE_INIT`
(env) or `--init` (dagger_pipeline.py). Both produce separate artifacts and are
verified by the same stage chain; neither is a post-build switch.

| | systemd (default) | openrc |
|--|-------------------|--------|
| stage3 seed | `stage3-amd64-systemd` | `stage3-amd64-openrc` |
| Portage profile | `default/linux/amd64/23.0/desktop/systemd` | `default/linux/amd64/23.0` |
| USE handling | profile default | `profile/use.mask` masks `-systemd` globally |
| service enabling | `systemctl enable` + wants symlinks | `/etc/init.d` scripts + runlevel symlinks |
| ssh host keys | `regicide-ssh-keygen.service` before `sshd.socket` | `regicide-ssh-keygen` in sysinit runlevel |
| fstab options | `x-systemd.*` | plain options (OpenRC ignores `x-systemd.*`) |
| artifact | `stage4-amd64-systemd-cosmic.tar.xz` | `stage4-amd64-openrc-cosmic.tar.xz` |

- `stages/common.sh` is the single source of truth for profile and stage3
  basename; `build.sh` sources it rather than duplicating the map.
- `stage7-verify.sh` and `stage8-vm-test.sh` branch on `REGICIDE_INIT` for their
  service assertions; the OpenRC branch must never call `systemctl`/`journalctl`.
- `tests/iso/unit/test_openrc_variant.py` locks this plumbing (mutation-checked).

## CONVENTIONS
- Build artifacts go to `output/`: `stage4-amd64-systemd-cosmic.tar.xz`, `regicide-cosmic.img`, `*.qcow2`.
- Dagger plain-text logs: `DAGGER_PROGRESS=plain` or `--plain`.
- Compression defaults prioritize speed: xz level 1 and SquashFS zstd level 1 with `nproc - 1` workers (minimum 1). `REGICIDE_BUILD_JOBS` overrides the worker count.
- Portable binpkg archives and build metrics are written to `output/`. `stage7-check.sh` shares one stage4 extraction for SBOM and verification.
