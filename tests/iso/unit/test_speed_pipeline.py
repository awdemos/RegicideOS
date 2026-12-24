import asyncio
import importlib.util
import inspect
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "build-system"))

import binpkg_cache
import performance


def _write_archive(path: Path, name: str, link: tuple[str, str] | None = None) -> None:
    with tarfile.open(path, "w") as archive:
        member = tarfile.TarInfo(name)
        if link is None:
            payload = b"package"
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        else:
            member.type = tarfile.SYMTYPE if link[0] == "sym" else tarfile.LNKTYPE
            member.linkname = link[1]
            archive.addfile(member)


def test_portable_cache_paths_and_valid_archive(tmp_path):
    archive, manifest = performance.portable_cache_paths(tmp_path, "amd64")
    assert archive.name == "regicide-binpkgs-amd64.tar"
    assert manifest.name == "regicide-binpkgs-amd64.manifest"

    _write_archive(archive, "app-admin/example/example-1.0.tbz2")
    performance.validate_binpkg_archive(archive)


@pytest.mark.parametrize("name", ["../escape", "/absolute"])
def test_cache_archive_rejects_escaping_members(tmp_path, name):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, name)
    with pytest.raises(ValueError, match="unsafe"):
        performance.validate_binpkg_archive(archive)


@pytest.mark.parametrize("kind", ["sym", "hard"])
def test_cache_archive_rejects_escaping_links(tmp_path, kind):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, "app-admin/example/link", (kind, "../escape"))
    with pytest.raises(ValueError, match="unsafe"):
        performance.validate_binpkg_archive(archive)


def test_cache_manifest_change_detection(tmp_path):
    previous = tmp_path / "previous.manifest"
    current = tmp_path / "current.manifest"
    previous.write_bytes(b"package|10|1\n")
    current.write_bytes(b"package|10|1\n")
    assert not performance.cache_manifest_changed(current, previous)

    current.write_bytes(b"package|11|2\n")
    assert performance.cache_manifest_changed(current, previous)
    previous.unlink()
    assert performance.cache_manifest_changed(current, previous)


def test_install_cache_archive_replaces_both_files(tmp_path):
    archive = tmp_path / "cache.tar"
    manifest = tmp_path / "cache.manifest"
    new_archive = tmp_path / "new.tar"
    new_manifest = tmp_path / "new.manifest"
    archive.write_bytes(b"old")
    manifest.write_bytes(b"old")
    new_archive.write_bytes(b"new")
    new_manifest.write_bytes(b"new")

    performance.install_cache_archive(new_archive, new_manifest, archive, manifest)

    assert archive.read_bytes() == b"new"
    assert manifest.read_bytes() == b"new"
    assert not new_archive.exists()
    assert not new_manifest.exists()


def test_cache_import_without_archive_is_a_noop():
    container = object()
    result = asyncio.run(
        binpkg_cache.import_binpkg_cache(None, container, None, None)
    )
    assert result is container


def test_cache_import_rejects_unsafe_archive_before_dagger(tmp_path):
    archive = tmp_path / "cache.tar"
    _write_archive(archive, "../escape")
    with pytest.raises(ValueError, match="unsafe"):
        asyncio.run(
            binpkg_cache.import_binpkg_cache(None, None, archive, None)
        )


STAGES = ROOT / "build-system" / "catalyst" / "stages"
FINALIZER = ROOT / "build-system" / "catalyst" / "stage4-systemd-cosmic.sh"


def _stage(name: str) -> str:
    return (STAGES / name).read_text()


def _finalizer() -> str:
    return FINALIZER.read_text()


@pytest.mark.parametrize(
    ("filename", "array"),
    [
        ("stage3-base-a.sh", "PACKAGES"),
        ("stage3-base-b.sh", "PACKAGES"),
        ("stage3-base-c.sh", "PACKAGES"),
        ("stage3-base-d.sh", "PACKAGES"),
        ("stage3-base-e.sh", "PACKAGES"),
        ("stage3-base-f.sh", "PACKAGES"),
        ("stage4-cosmic-a.sh", "COSMIC_PACKAGES"),
        ("stage4-cosmic-b.sh", "COSMIC_PACKAGES"),
        ("stage5-regicide.sh", "REGICIDE_PACKAGES"),
    ],
)
def test_stage_packages_are_batched(filename, array):
    source = _stage(filename)
    assert 'run_in_chroot emerge -q "$pkg"' not in source
    # Exactly one batched emerge line carrying the package array. It may
    # prepend option arrays (e.g. COSMIC_EMERGE_OPTS for the binary-install
    # mode); single-package emerges elsewhere in the stage are fine.
    lines = [
        ln for ln in source.splitlines()
        if ln.lstrip().startswith("run_in_chroot emerge -q")
        and '"${' + array + '[@]}"' in ln
    ]
    assert len(lines) == 1, f"expected exactly one batched emerge for {array}"


def test_stage_worker_limits_are_explicit():
    common = _stage("common.sh")
    sync = _stage("stage2-sync.sh")
    assert "BUILD_JOBS=" in common and "nproc" in common
    assert 'EMERGE_OPTS="--jobs=${BUILD_JOBS} --load-average=${BUILD_JOBS}' in sync
    for setting in ["MAKEOPTS", "NINJAFLAGS", "SAMUFLAGS", "CARGO_BUILD_JOBS"]:
        assert f'{setting}="' in sync
        assert "BUILD_JOBS" in sync


def test_stage_portage_snapshot_is_reused():
    setup = _stage("stage1-setup.sh")
    sync = _stage("stage2-sync.sh")
    assert "REGICIDE_HOST_PORTAGE_TREE" in setup
    assert 'REGICIDE_PORTAGE_SYNCED:-0' in sync


def test_stage_tarball_uses_parallel_level_one_xz():
    finalize = _stage("stage6-finalize.sh")
    assert 'XZ_OPT="-T${BUILD_JOBS} -1" tar -C "${ROOTFS}" -cpJf' in finalize


def test_stage_browser_and_opencode_flatpak_policy():
    finalize = _finalizer()
    assert "com.rioterm.Rio" not in finalize
    assert finalize.count("ai.opencode.opencode") == 2
    # ungoogled-chromium is the bundled browser: installed at build time
    # (essential, like the Arch variant) and aliased by the Chromium
    # desktop-search entry; it must not sit in the deferred list.
    deferred = finalize.split("install-deferred-flatpaks.sh <<'DEFEREOF'", 1)[1].split("DEFEREOF", 1)[0]
    assert "ungoogled" not in deferred
    assert re.search(
        r"flatpak install --system[^\n]*io\.github\.ungoogled_software\.ungoogled_chromium",
        finalize,
    )
    assert "regicide-chromium.desktop" in finalize


def test_stage6_and_native_catalyst_share_rootfs_finalization():
    finalize = _stage("stage6-finalize.sh")
    native = _finalizer()
    assert 'run_in_chroot bash < "${CATALYST_DIR}/stage4-systemd-cosmic.sh"' in finalize
    assert "passwd -d root" in native
    assert 'echo "root:regicide" | chpasswd' not in native
    assert "useradd -m -G users,wheel,audio,video,input -s /bin/bash regicide" in native
    assert "/etc/sudoers.d/10-regicide-wheel" in native
    assert "/usr/lib/regicide/regicide-ssh-keygen" in native
    assert "systemctl enable sshd.socket" in native
    assert "^UseDNS no" in native
    assert "sed -i 's/resolve \\[!UNAVAIL=return\\] files myhostname dns/resolve files myhostname dns/'" in native
    assert "chmod u+s /usr/libexec/dbus-daemon-launch-helper" in native


def test_native_catalyst_stages_update_and_homepage_sources():
    build = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    spec = (ROOT / "build-system" / "catalyst" / "stage4-systemd-cosmic.spec").read_text()
    finalize = _stage("stage6-finalize.sh")
    assert '"${CATALYST_DIR}/stage-update-sources.sh" "${NATIVE_ROOT_OVERLAY}"' in build
    assert '"${CATALYST_DIR}/stage-update-sources.sh" "${ROOTFS}"' in finalize
    assert "[NATIVE_ROOT_OVERLAY]" in spec


def test_native_catalyst_preserves_canonical_boot_files():
    spec = (ROOT / "build-system" / "catalyst" / "stage4-systemd-cosmic.spec").read_text()
    rm_block = ""
    if "stage4/rm:" in spec:
        rm_block = spec.split("stage4/rm:", 1)[1].split("stage4/root_overlay:", 1)[0]
    for pattern in ("/boot/vmlinuz", "/boot/initramfs", "/boot/config", "/boot/System.map"):
        assert pattern not in rm_block


def test_finalizer_kernel_lookup_accepts_kernel_only_naming(tmp_path):
    boot = tmp_path / "boot"
    boot.mkdir()
    (boot / "kernel-6.18.65-gentoo-dist-bin").write_bytes(b"kernel")
    (boot / "initramfs-6.18.65-gentoo-dist-bin.img").write_bytes(b"initramfs")
    finalizer = _finalizer()
    start = finalizer.index("rm -f /boot/*.old")
    end = finalizer.index("\nflatpak remote-add", start)
    boot_finalization = finalizer[start:end].replace("/boot", str(boot))

    result = subprocess.run(
        ["bash", "-c", f"set -euo pipefail\n{boot_finalization}"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (boot / "vmlinuz").is_symlink()
    assert (boot / "vmlinuz").resolve() == boot / "kernel-6.18.65-gentoo-dist-bin"
    assert (boot / "initramfs.img").read_bytes() == b"initramfs"


def test_stage_optional_btrfs_assistant_remains_independent():
    regicide = _stage("stage5-regicide.sh")
    # Optional: a failed emerge must warn, never abort the build. It also
    # honors COSMIC_EMERGE_OPTS so binary-only mode consumes the binpkg.
    assert (
        'if run_in_chroot emerge -q "${COSMIC_EMERGE_OPTS[@]}" '
        'sys-fs/btrfs-assistant; then' in regicide
    )


def test_cosmic_live_fetches_cargo_from_source_directory():
    eclass = (
        ROOT
        / "build-system"
        / "catalyst"
        / "cosmic-overlay"
        / "eclass"
        / "cosmic-live.eclass"
    ).read_text()
    assert 'git-r3_src_unpack\n\tcd "${S}" || die\n\tcargo_live_src_unpack' in eclass


def test_regicide_installer_fetches_cargo_from_source_directory():
    ebuild = (
        ROOT
        / "overlays"
        / "regicide-rust"
        / "regicide-tools"
        / "regicide-installer"
        / "regicide-installer-9999.ebuild"
    ).read_text()
    assert 'git-r3_src_unpack\n\tcd "${S}" || die\n\tcargo_live_src_unpack' in ebuild


def test_regicide_installer_uses_configured_cargo_target_directory():
    ebuild = (
        ROOT
        / "overlays"
        / "regicide-rust"
        / "regicide-tools"
        / "regicide-installer"
        / "regicide-installer-9999.ebuild"
    ).read_text()
    assert 'local installer_bin="${S}/.cargo-targets/target/release/installer"' in ebuild


def test_native_catalyst_glob_matches_generated_stage4_name():
    build = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    # The glob must follow the init axis, or an OpenRC build produces an
    # artifact the wrapper never finds.
    assert '"${CATALYST_TMP}/builds/default/"stage4-amd64-cosmic-${INIT_SUFFIX}*.tar.xz' in build


def _load_dagger_pipeline():
    spec = importlib.util.spec_from_file_location(
        "dagger_pipeline_speed", ROOT / "build-system" / "dagger_pipeline.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class FakeDaggerContainer:
    def __init__(self):
        self.commands = []

    def from_(self, _image):
        return self

    def with_file(self, *_args, **_kwargs):
        return self

    def with_exec(self, command, **_kwargs):
        self.commands.append(command)
        return self


class FakeDaggerClient:
    def __init__(self, container):
        self._container = container

    def container(self):
        return self._container


def test_dagger_squashfs_uses_direct_rootfs():
    pipeline = _load_dagger_pipeline()
    container = FakeDaggerContainer()
    profile = performance.PerformanceProfile(15, 4)

    result = asyncio.run(
        pipeline.build_iso(
            None,
            None,
            profile=profile,
            rootfs_container=container,
        )
    )

    assert result is container
    assert any(command[:1] == ["mksquashfs"] for command in container.commands)
    assert all("tar" not in command[:1] for command in container.commands)


def test_dagger_squashfs_retains_tarball_fallback():
    pipeline = _load_dagger_pipeline()
    container = FakeDaggerContainer()
    profile = performance.PerformanceProfile(15, 4)

    asyncio.run(
        pipeline.build_iso(FakeDaggerClient(container), object(), profile=profile)
    )

    assert any(command[:1] == ["tar"] for command in container.commands)
    assert any(command[:1] == ["mksquashfs"] for command in container.commands)


def test_dagger_live_iso_accepts_direct_rootfs():
    pipeline = _load_dagger_pipeline()
    assert "rootfs_container" in inspect.signature(pipeline.build_live_iso).parameters
    assert "run_in_chroot dracut" in inspect.getsource(pipeline.build_live_iso)


def test_dagger_source_is_allowlisted_and_cache_is_wired():
    pipeline = _load_dagger_pipeline()
    source = inspect.getsource(pipeline.build_cosmic)
    assert "include=[" in source
    assert "import_binpkg_cache" in source
    main_source = inspect.getsource(pipeline.main)
    assert "export_binpkg_cache" in main_source
    assert "BuildMetrics" in main_source


def test_dagger_stage6_mounts_shared_finalization_scripts():
    pipeline = _load_dagger_pipeline()
    source = inspect.getsource(pipeline.build_cosmic)
    for filename in ("stage4-systemd-cosmic.sh", "stage-update-sources.sh"):
        path = f"build-system/catalyst/{filename}"
        assert source.count(f'"{path}"') >= 2
        assert f'f"{{catalyst_path}}/{filename}"' in source


def test_finalizer_installs_update_tools_as_root():
    finalizer = _finalizer()
    assert 'chown -R root:root "${PY_SITE}/regicide_update"' in finalizer


def test_verify_wrapper_shares_one_extraction():
    wrapper = _stage("stage7-check.sh")
    assert wrapper.count("tar -C \"${ROOTS_DIR}\" -xpJf") == 1
    assert "REGICIDE_SBOM_ROOTFS" in wrapper
    assert "REGICIDE_VERIFY_ROOTFS" in wrapper
    assert wrapper.index("stage7-sbom.sh") < wrapper.index("stage7-verify.sh")

    sbom = _stage("stage7-sbom.sh")
    verify = _stage("stage7-verify.sh")
    assert "REGICIDE_SBOM_ROOTFS" in sbom
    assert "REGICIDE_VERIFY_ROOTFS" in verify
    assert 'if [[ -z "${REGICIDE_SBOM_ROOTFS:-}" ]]; then' in sbom
    assert 'if [[ -z "${REGICIDE_VERIFY_ROOTFS:-}" ]]; then' in verify


def test_verify_pipeline_uses_shared_wrapper():
    pipeline = _load_dagger_pipeline()
    source = inspect.getsource(pipeline.main)
    assert source.count("stage7-check.sh") == 1
    assert '["./build-system/catalyst/stages/stage7-sbom.sh"]' not in source
    assert '["./build-system/catalyst/stages/stage7-verify.sh"]' not in source


def test_dagger_fresh_build_uses_engine_squashfs_even_as_root():
    pipeline = _load_dagger_pipeline()
    source = inspect.getsource(pipeline.main)
    assert "if build_container is not None or os.geteuid() != 0:" in source


def test_arm64_uses_speed_profile_and_arch_specific_cache(tmp_path):
    pipeline = _load_dagger_pipeline()
    profile = performance.PerformanceProfile(7, 4)
    archive, manifest = performance.portable_cache_paths(tmp_path, "arm64")

    assert performance.squashfs_arguments(profile)[-2:] == ["-processors", "7"]
    assert performance.tar_compression_environment(profile) == {"XZ_OPT": "-T7 -1"}
    assert archive.name == "regicide-binpkgs-arm64.tar"
    assert manifest.name == "regicide-binpkgs-arm64.manifest"
    # The container tag is now keyed by (arch, init); both init systems must
    # have an arm64 entry or the OpenRC arm64 build has no base image.
    cosmic_src = inspect.getsource(pipeline.build_cosmic)
    assert '("arm64", "systemd"): "gentoo/stage3:arm64-desktop-systemd"' in cosmic_src
    assert '("arm64", "openrc"): "gentoo/stage3:arm64-desktop-openrc"' in cosmic_src
    assert 'else "regicide-arm64-binpkgs-v5"' in inspect.getsource(pipeline.main)
    assert "rootfs_container" in inspect.signature(pipeline.build_live_iso).parameters
    assert "GRUB_PLATFORMS=arm64-efi" in inspect.getsource(pipeline.build_live_iso)


def test_arm64_vm_builder_uses_speed_first_squashfs():
    source = (
        ROOT / "build-system" / "catalyst" / "build-vm-image.sh"
    ).read_text()
    assert 'SQUASHFS_COMP_LEVEL="${REGICIDE_SQUASHFS_COMP_LEVEL:-1}"' in source
    assert 'SQUASHFS_PROCESSORS="${REGICIDE_SQUASHFS_PROCESSORS:-${BUILD_JOBS}}"' in source
    assert '-Xcompression-level "${SQUASHFS_COMP_LEVEL}"' in source
    assert '-processors "${SQUASHFS_PROCESSORS}"' in source


def test_native_catalyst_build_prepares_stage3_seed():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    # Seed naming follows the init axis; common.sh owns the basename so the
    # native and Dagger paths cannot drift apart.
    assert 'SEED_BASENAME="stage3-amd64-${INIT_SUFFIX}"' in source
    assert 'SEED_TARBALL="${CATALYST_TMP}/builds/default/${SEED_BASENAME}.tar.xz"' in source
    assert "latest-${SEED_BASENAME}.txt" in source
    assert 'if [[ ! -f "${SEED_TARBALL}" ]]; then' in source
    assert 'tar -C "${SEED_DIR}"' not in source
    assert 'rm -rf "${CATALYST_TMP}/builds/default/${SEED_BASENAME}"' in source
    assert "stages/common.sh" in source


def test_native_catalyst_build_prepares_snapshot():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert 'SNAPSHOT="${CATALYST_TMP}/snapshots/gentoo-${SNAPSHOT_HASH}.sqfs"' in source
    assert 'unsquashfs -cat "${SNAPSHOT}" profiles/repo_name' in source
    assert 'tar -C /var/db/repos/gentoo -cf - . | tar2sqfs "${SNAPSHOT}"' in source
    assert 'catalyst -s "${SNAPSHOT_HASH}"' not in source


def test_native_catalyst_build_links_required_overlays():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert 'cp -a "${CATALYST_DIR}/cosmic-overlay" "${OVERLAY_CACHE}/"' in source
    assert 'cp -a "${REGICIDE_DIR}/overlays/regicide-rust" "${OVERLAY_CACHE}/"' in source
    assert 'chmod -R a+rX "${OVERLAY_CACHE}"' in source
    assert 'ln -sfn "${OVERLAY_CACHE}/cosmic-overlay" /var/db/repos/cosmic-overlay' in source
    assert 'ln -sfn "${OVERLAY_CACHE}/regicide-rust" /var/db/repos/regicide-rust' in source


def test_native_catalyst_overlay_keywords_and_live_masks():
    overlay = ROOT / "build-system" / "catalyst" / "overlay" / "etc" / "portage"
    keywords = (overlay / "package.accept_keywords" / "regicide").read_text()
    assert "*/* ~amd64" in keywords
    assert "regicide-tools/* **" in keywords

    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert "find . -name '*-9999.ebuild'" in source
    assert '> "${CATALYST_TMP}/config/stages/package.mask/cosmic-overlay-live"' in source
    assert "=cosmic-base/*-9999" not in source


def test_native_catalyst_seed_allows_portage_access():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert 'chmod 0755 "${SEED_FIX_DIR}/etc" "${SEED_FIX_DIR}/etc/portage"' in source
    assert 'chmod 1777 "${SEED_FIX_DIR}/tmp"' in source
    assert 'SEED_FIX_MARKER="${CATALYST_TMP}/${SEED_BASENAME}.permissions-fixed-v2"' in source
    assert 'rm -f "${SEED_TARBALL}.permissions-fixed"' in source


def test_native_catalyst_merges_portage_config_into_confdir():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert 'cp -a "${CATALYST_DIR}/overlay/etc/portage/." "${CATALYST_TMP}/config/stages/"' in source


def test_native_catalyst_disables_container_privilege_dropping():
    source = (ROOT / "build-system" / "catalyst" / "build.sh").read_text()
    assert 'chmod -R a+rX "${CATALYST_TMP}/config/stages"' in source
    assert 'export FEATURES="${FEATURES:-} -userfetch' not in source


def test_native_catalyst_accepts_nvidia_licenses():
    license_file = (
        ROOT / "build-system" / "catalyst" / "overlay" / "etc" / "portage" / "package.license" / "regicide"
    )
    content = license_file.read_text()
    assert "*/* NVIDIA-2025 NVIDIA-r2" in content
    assert "sys-kernel/linux-firmware linux-fw-redistributable" in content


def test_native_catalyst_dependency_constraints():
    overlay = ROOT / "build-system" / "catalyst" / "overlay" / "etc" / "portage"
    package_use = (overlay / "package.use" / "regicide-deps").read_text()
    zfs_mask = (overlay / "package.mask" / "zfs-version").read_text()
    assert ">=net-libs/ngtcp2-1.22.0 gnutls" in package_use
    assert "sys-fs/zfs PYTHON_TARGETS: python3_13" in package_use
    assert "app-containers/container-libs extra" in package_use
    assert "net-firewall/nftables json" in package_use
    assert ">sys-fs/zfs-2.3.9" in zfs_mask

    licenses = (overlay / "package.license" / "regicide").read_text()
    llvm_mask = (overlay / "package.mask" / "llvm-version").read_text()
    assert "media-fonts/font-bh-ttf bh-luxi" in licenses
    assert ">=llvm-runtimes/libclc-23" in llvm_mask
