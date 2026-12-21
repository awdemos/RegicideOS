"""Regression tests for OpenRC as a first-class init variant.

RegicideOS ships two supported init systems. They are not a post-build switch:
the stage3 seed, the Portage profile, the artifact name, the fstab options, and
the runtime acceptance checks all differ. These tests lock that plumbing so a
refactor cannot silently collapse OpenRC back into "systemd with a different
binary", which is the failure mode that makes a variant untestable.

They parse the build sources and exercise the shell snippets in a subshell;
they start no Dagger engine, no QEMU, and need no root.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CATALYST = ROOT / "build-system" / "catalyst"
COMMON = CATALYST / "stages" / "common.sh"
STAGE2 = CATALYST / "stages" / "stage2-sync.sh"
STAGE4 = CATALYST / "stage4-systemd-cosmic.sh"
STAGE6 = CATALYST / "stages" / "stage6-finalize.sh"
STAGE7 = CATALYST / "stages" / "stage7-verify.sh"
STAGE8 = CATALYST / "stages" / "stage8-vm-test.sh"
QEMU_IMG = CATALYST / "build-qemu-image.sh"
PIPELINE = ROOT / "build-system" / "dagger_pipeline.py"
SPEC = CATALYST / "stage4-systemd-cosmic.spec"

INIT_VARIANTS = ("systemd", "openrc")


def _read(path: Path) -> str:
    return path.read_text()


def _source_common(init: str) -> str:
    """Run common.sh with REGICIDE_INIT set and print the resolved variables."""
    script = (
        'source "$1"; '
        'echo "INIT=${REGICIDE_INIT}"; '
        'echo "SUFFIX=${INIT_SUFFIX}"; '
        'echo "PROFILE=${GENTOO_PROFILE}"; '
        'echo "STAGE3=${GENTOO_STAGE3_BASENAME}"'
    )
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(COMMON)],
        capture_output=True,
        text=True,
        env={**os.environ, "REGICIDE_INIT": init},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("init", INIT_VARIANTS)
def test_common_resolves_profile_and_stage3(init):
    out = _source_common(init)
    fields = dict(
        line.split("=", 1) for line in out.strip().splitlines() if "=" in line
    )
    assert fields["INIT"] == init
    assert fields["SUFFIX"] == init
    if init == "systemd":
        assert fields["PROFILE"] == "default/linux/amd64/23.0/desktop/systemd"
        assert fields["STAGE3"] == "stage3-amd64-systemd"
    else:
        # Gentoo 23.0 dropped the desktop/systemd profile split; the official
        # openrc stage3 reports exactly this profile.
        assert fields["PROFILE"] == "default/linux/amd64/23.0"
        assert fields["STAGE3"] == "stage3-amd64-openrc"


def test_common_rejects_unknown_init():
    result = subprocess.run(
        ["bash", "-c", 'source "$1"; echo ok', "bash", str(COMMON)],
        capture_output=True,
        text=True,
        env={**os.environ, "REGICIDE_INIT": "runit"},
    )
    assert result.returncode != 0, "common.sh accepted an unsupported init system"
    assert "unsupported REGICIDE_INIT" in result.stderr


def test_stage2_masks_systemd_use_only_for_openrc():
    src = _read(STAGE2)
    anchor = '${REGICIDE_INIT}" == "openrc"'
    assert anchor in src, "stage2 has no OpenRC branch"
    # The mask must live in profile/use.mask, which outranks make.conf USE for
    # transitive deps and binpkg USE comparison. Take the if-block body only,
    # so the pre-existing systemd-path content is not mistaken for it.
    branch = src.split(anchor, 1)[1].split("\nfi\n", 1)[0]
    assert "profile/use.mask" in branch
    assert "-systemd" in branch
    assert "make.conf" not in branch, (
        "the mask must not be appended to make.conf: USE= there is outranked "
        "by transitive deps"
    )


def test_stage4_branches_on_init_for_services():
    src = _read(STAGE4)
    assert src.count('${REGICIDE_INIT}" == "openrc"') >= 3, (
        "stage4 must branch on init for ssh keygen, service enables, and "
        "the deferred/rollback units"
    )
    # OpenRC path installs init.d scripts and runlevel symlinks.
    assert "/etc/init.d/regicide-ssh-keygen" in src
    assert "/etc/runlevels/sysinit/regicide-ssh-keygen" in src
    assert "/etc/runlevels/boot/regicide-rollback-apply" in src
    # The systemd-only unit files must not be written for OpenRC.
    openrc_branch = src.split('${REGICIDE_INIT}" == "openrc"', 1)[1]
    assert "regicide-deferred-flatpaks.service" not in openrc_branch.split("else", 1)[0]


def test_stage4_openrc_relinks_init_to_openrc_init():
    """The OpenRC seed's /usr/bin/init is sysvinit-tools, not OpenRC.

    Verified against the official stage3-amd64-openrc autobuild: /usr/bin/init
    is a 49064-byte sysvinit binary while /usr/sbin/openrc-init is a separate
    22712-byte binary. Without the relink the image boots sysvinit and no
    runlevel ever runs, which presents as a healthy boot with no services.
    """
    src = _read(STAGE4)
    assert "ln -sf /usr/sbin/openrc-init /usr/bin/init" in src
    assert "ln -sf /usr/sbin/openrc-init /usr/sbin/init" in src
    # openrc-init reads the default runlevel from rc.conf; the seed leaves it
    # commented out.
    assert 'rc_default_runlevel="default"' in src
    # A missing openrc-init must fail the build, not silently ship sysvinit.
    branch = src.split("${REGICIDE_INIT}\" == \"openrc\"", 1)[1]
    assert "ERROR: /usr/sbin/openrc-init missing" in branch


def test_stage4_drops_seed_systemd_tmpfiles_runlevel_links():
    """The seed links systemd-tmpfiles-setup* into boot/sysinit with no
    matching init script. Left in place they make rc-status report failures on
    a healthy system, which defeats the stage8 gate."""
    src = _read(STAGE4)
    assert "systemd-tmpfiles-setup-dev" in src
    assert "-xtype l -delete" in src


def test_stage4_openrc_branch_is_valid_shell():
    # The OpenRC init scripts are heredocs; a broken one fails at build time,
    # not at test time. Extract and syntax-check the generated scripts.
    src = _read(STAGE4)
    for name in ("regicide-ssh-keygen", "regicide-deferred-flatpaks", "regicide-rollback-apply"):
        m = re.search(
            rf"cat > /etc/init\.d/{re.escape(name)} <<'OCEOF'\n(.*?)\nOCEOF",
            src,
            re.S,
        )
        assert m, f"missing OpenRC init script heredoc for {name}"
        body = m.group(1)
        result = subprocess.run(
            ["bash", "-n"], input=body, capture_output=True, text=True
        )
        assert result.returncode == 0, f"{name} init script is not valid shell: {result.stderr}"
        assert body.startswith("#!/sbin/openrc-run"), (
            f"{name} must use the openrc-run shebang"
        )


def test_artifact_names_carry_init_suffix():
    # stage6 names the tarball, stage7/stage8 look it up, and the pipeline
    # copies it. All four must agree, or the build produces an artifact nobody
    # can find.
    assert 'INIT_SUFFIX}${TARBALL_VARIANT}' in _read(STAGE6)
    assert 'INIT_SUFFIX}${TARBALL_VARIANT}' in _read(STAGE7)
    pipeline = _read(PIPELINE)
    assert '{args.init}' in pipeline, "pipeline tarball name does not follow --init"
    assert "stage4-{args.arch}-systemd" not in pipeline


def test_qemu_image_builder_is_init_aware():
    src = _read(QEMU_IMG)
    assert 'REGICIDE_INIT:-systemd' in src, "build-qemu-image.sh has no init default"
    # OpenRC images must not receive a systemd /usr/bin/init symlink.
    assert '${REGICIDE_INIT}" == "openrc"' in src
    # x-systemd.* mount options are dead config under OpenRC's fstab parser.
    assert "FSTAB_OVERLAY_OPTS" in src
    openrc_opts = re.search(
        r'== "openrc"\s*\]\];\s*then\s*\n\s*FSTAB_OVERLAY_OPTS="([^"]+)"', src
    )
    assert openrc_opts, "no OpenRC fstab option branch"
    assert "x-systemd" not in openrc_opts.group(1)


def test_stage8_parameterizes_runtime_checks():
    src = _read(STAGE8)
    for var in (
        "INIT_SERVICE_QUERY",
        "INIT_FAILED_QUERY",
        "INIT_KEYGEN_QUERY",
        "INIT_DIAG_BOOT",
        "INIT_DIAG_SERVICES",
    ):
        assert var in src, f"stage8 does not parameterize {var}"
    # No hardwired systemctl in the checks array or the diagnostic bundle.
    checks_block = src.split("checks=(", 1)[1].split("\n)\n", 1)[0]
    assert "systemctl" not in checks_block, (
        "stage8 checks array still hardwires systemctl; OpenRC images would fail"
    )
    assert "journalctl" not in src.split("Collect full diagnostic bundle", 1)[1]


def test_stage8_openrc_queries_use_rc_tools():
    src = _read(STAGE8)
    openrc_branch = src.split('${REGICIDE_INIT}" == "openrc"', 1)[1].split("else", 1)[0]
    assert "rc-service" in openrc_branch
    assert "rc-status" in openrc_branch
    assert "systemctl" not in openrc_branch


def test_pipeline_exposes_init_flag():
    src = _read(PIPELINE)
    m = re.search(r'add_argument\(\s*"--init",\s*choices=\["systemd", "openrc"\]', src)
    assert m, "--init flag missing or missing its choices"
    assert 'default="systemd"' in src
    # The value must reach both the build container and the image builder.
    assert 'with_env_variable("REGICIDE_INIT", init)' in src
    assert 'env["REGICIDE_INIT"] = init' in src
    assert "init=args.init" in src


def test_build_cosmic_rejects_unknown_init():
    src = _read(PIPELINE)
    assert 'if init not in ("systemd", "openrc"):' in src
    # Both arch/init combinations must have a stage3 container tag.
    for arch in ("amd64", "arm64"):
        for init in INIT_VARIANTS:
            assert f'("{arch}", "{init}")' in src, (
                f"no container tag for ({arch}, {init})"
            )


def test_spec_is_templated_for_both_inits():
    src = _read(SPEC)
    assert "[INIT_SUFFIX]" in src
    assert "[GENTOO_PROFILE]" in src
    build_sh = _read(CATALYST / "build.sh")
    assert "INIT_SUFFIX" in build_sh and "GENTOO_PROFILE" in build_sh
    # build.sh must source common.sh rather than duplicating the profile map.
    assert "stages/common.sh" in build_sh


def test_stage3_installs_openrc_package_for_openrc_init():
    """The openrc seed ships sys-apps/openrc, but nothing emerged it.

    stage4 wires runlevels and stage7 asserts the enabled services, so the
    package must be emerge-managed for its init scripts and @ world entry to
    survive a rebuild. Under systemd the slot is filled by base-profile systemd,
    so the addition is guarded.
    """
    src = _read(CATALYST / "stages" / "stage3-base-a.sh")
    assert "sys-apps/openrc" in src, "stage3 never installs sys-apps/openrc"
    assert '${REGICIDE_INIT}" == "openrc"' in src, (
        "the openrc package addition is not guarded by the init axis"
    )
    # The guard must precede the emerge call, or the package never lands.
    assert src.index("sys-apps/openrc") < src.index("emerge -q")