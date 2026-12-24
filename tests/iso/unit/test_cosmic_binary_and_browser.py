"""Regression tests for the COSMIC binary-install option, browser policy,
and the ungoogled-chromium desktop-search shortcut.

Three invariants, each of which fails silently in a shipped image if the
build sources drift:

1. REGICIDE_COSMIC_BINPKG_ONLY=1 must reach the stage4-cosmic emerges as
   --usepkgonly, so a "binary install" build never falls back to a
   multi-hour Rust source compile.
2. Firefox must not appear in any package install path; ungoogled-chromium
   is the only bundled browser.
3. A desktop entry named "Chromium" with Keywords=chromium must exist so
   the COSMIC app search resolves a plain "chromium" query, and the
   ungoogled-chromium flatpak must be installed at build time (not deferred)
   so the shortcut works on first boot without network.

They parse the build sources; no Dagger engine, no QEMU, no root.
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CATALYST = ROOT / "build-system" / "catalyst"
COMMON = CATALYST / "stages" / "common.sh"
STAGE4A = CATALYST / "stages" / "stage4-cosmic-a.sh"
STAGE4B = CATALYST / "stages" / "stage4-cosmic-b.sh"
STAGE4_FINAL = CATALYST / "stage4-systemd-cosmic.sh"
PIPELINE = ROOT / "build-system" / "dagger_pipeline.py"
ISO_CONFIG = ROOT / "config" / "iso-config.toml"


def _read(path: Path) -> str:
    return path.read_text()


# --- 1. binary-install option -------------------------------------------------


def test_common_defines_cosmic_emerge_opts():
    src = _read(COMMON)
    assert 'REGICIDE_COSMIC_BINPKG_ONLY' in src
    assert "--usepkgonly" in src, (
        "the binary-install option must use --usepkgonly so a cold PKGDIR "
        "fails closed instead of compiling COSMIC from source"
    )
    # The option must default to OFF: a plain build still compiles/reuses
    # binpkgs the normal --usepkg way.
    assert '${REGICIDE_COSMIC_BINPKG_ONLY:-0}' in src


def test_stage4_cosmic_stages_pass_emerge_opts():
    for stage in (STAGE4A, STAGE4B):
        src = _read(stage)
        assert '"${COSMIC_EMERGE_OPTS[@]}"' in src, (
            f"{stage.name} does not forward COSMIC_EMERGE_OPTS to emerge; "
            "REGICIDE_COSMIC_BINPKG_ONLY would be silently ignored"
        )


def test_cosmic_emerge_opts_array_is_safe_under_set_u():
    # common.sh runs under `set -euo pipefail`; expanding an empty array
    # with "${arr[@]}" must not abort the stage. Exercise the exact snippet.
    script = (
        'set -euo pipefail; '
        'source "$1" >/dev/null 2>&1 || true; '
        'printf "%s\\n" "${COSMIC_EMERGE_OPTS[@]}"; echo OK'
    )
    result = subprocess.run(
        ["bash", "-c", script, "bash", str(COMMON)],
        capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "REGICIDE_BUILD_DIR": "/tmp/nonexistent-regicide-test"},
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout
    assert "--usepkgonly" not in result.stdout, (
        "default build must not force --usepkgonly"
    )

    result = subprocess.run(
        ["bash", "-c", script, "bash", str(COMMON)],
        capture_output=True, text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "REGICIDE_BUILD_DIR": "/tmp/nonexistent-regicide-test",
            "REGICIDE_COSMIC_BINPKG_ONLY": "1",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "--usepkgonly" in result.stdout


def test_pipeline_forwards_binpkg_only_env():
    src = _read(PIPELINE)
    assert 'with_env_variable("REGICIDE_COSMIC_BINPKG_ONLY"' in src, (
        "the Dagger pipeline must forward REGICIDE_COSMIC_BINPKG_ONLY into "
        "the build container or the option is unreachable from the CLI"
    )


def test_minimon_honors_binpkg_only():
    src = _read(STAGE4_FINAL)
    branch = src.split('Installing cosmic-utils/minimon...', 1)[1]
    branch = branch.split("fi", 1)[0]
    assert "--usepkgonly" in branch, (
        "minimon is a COSMIC package; the binary-install option must cover it"
    )


def test_stage5_optional_source_builds_honor_binpkg_only():
    # stage5 emerges sys-fs/btrfs-assistant, a known-flaky optional package
    # that compiles Qt from source; in binary-only mode it must consume the
    # cached binpkg (or fail closed like everything else).
    src = _read(CATALYST / "stages" / "stage5-regicide.sh")
    assert 'emerge -q "${COSMIC_EMERGE_OPTS[@]}" sys-fs/btrfs-assistant' in src, (
        "stage5's btrfs-assistant emerge does not forward COSMIC_EMERGE_OPTS; "
        "binary-only builds would still compile it from source"
    )


# --- 2. firefox exclusion -------------------------------------------------------


def test_no_firefox_in_install_paths():
    for path in (STAGE4_FINAL, STAGE4A, STAGE4B, COMMON,
                 CATALYST / "stage4-systemd-cosmic.spec"):
        # Ignore comments: the browser policy is documented in comments, but
        # no executable line may install or reference firefox/mozilla.
        code = "\n".join(
            line for line in _read(path).splitlines()
            if not line.lstrip().startswith("#")
        ).lower()
        assert "firefox" not in code and "mozilla" not in code, (
            f"{path.name} references firefox/mozilla in executable code; "
            "ungoogled-chromium is the only bundled browser"
        )


def test_iso_config_excludes_firefox():
    src = _read(ISO_CONFIG)
    optional = src.split("optional = [", 1)[1].split("]", 1)[0]
    assert "firefox" not in optional, "firefox must not be an optional package"
    excluded = src.split("excluded = [", 1)[1].split("]", 1)[0]
    assert "firefox" in excluded, (
        "firefox must be listed explicitly as excluded so a future config "
        "edit cannot reintroduce it as optional"
    )


# --- 3. ungoogled-chromium desktop-search shortcut ------------------------------


def test_chromium_desktop_entry_matches_search():
    src = _read(STAGE4_FINAL)
    m = re.search(
        r"cat > /usr/share/applications/regicide-chromium\.desktop <<'CHROMIUMEOF'\n(.*?)\nCHROMIUMEOF",
        src, re.S,
    )
    assert m, "no regicide-chromium.desktop entry is written into the image"
    entry = m.group(1)
    assert "Name=Chromium" in entry, (
        "the desktop entry must be named Chromium so app search matches"
    )
    assert re.search(r"^Keywords=.*chromium", entry, re.M), (
        "Keywords must contain chromium for desktop-search matching"
    )
    assert "io.github.ungoogled_software.ungoogled_chromium" in entry, (
        "the entry must launch the ungoogled-chromium flatpak"
    )
    assert "flatpak run" in entry


def test_ungoogled_chromium_installed_at_build_time():
    src = _read(STAGE4_FINAL)
    # Build-time (essential) install, matching the Arch variant.
    assert re.search(
        r"flatpak install --system[^\n]*io\.github\.ungoogled_software\.ungoogled_chromium",
        src,
    ), "ungoogled-chromium must be installed at build time, not deferred"
    # It must NOT be in the deferred list, or first-boot installs would race
    # the desktop entry and double-install.
    deferred = src.split("install-deferred-flatpaks.sh <<'DEFEREOF'", 1)[1]
    deferred = deferred.split("DEFEREOF", 1)[0]
    assert "ungoogled" not in deferred, (
        "ungoogled-chromium moved to build-time install; remove it from the "
        "deferred list"
    )
    else_branch = src.split("else", src.index("REGICIDE_DEFER_FLATPAKS"))[1]
    else_branch = else_branch.split("fi", 1)[0]
    assert "ungoogled" not in else_branch, (
        "the non-deferred branch must not re-install what build time already did"
    )