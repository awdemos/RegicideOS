#!/bin/bash
# Stage 5: install RegicideOS tools.
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage5-regicide"

log_status "start" "installing RegicideOS tools"

# The regicide-rust overlay ships live 9999 ebuilds with empty KEYWORDS.
# Allow them to be emerged without a full overlay-wide keyword bump.
mkdir -p "${ROOTFS}/etc/portage/package.accept_keywords"
cat > "${ROOTFS}/etc/portage/package.accept_keywords/regicide" << 'EOF'
regicide-tools/* **
EOF

# Prefer Forge for compiling rust binaries when its backend loads into the
# image's rustc.  Fail loudly or fall back clearly to stock cargo.
if [[ -x "${ROOTFS}/usr/opt/forge/bin/forge" ]]; then
    echo "Checking Forge backend against the image's rustc ..."
    doctor_log="${ROOTFS}/root/forge-doctor.log"
    doctor_rc=0
    run_in_chroot /usr/opt/forge/bin/forge doctor >"${doctor_log}" 2>&1 || doctor_rc=$?
    cat "${doctor_log}"
    if [[ "${doctor_rc}" -eq 0 ]]; then
        echo "Forge backend OK — cargo shim will use it"
        log_status "forge" "doctor ok"
    else
        echo "WARNING: Forge backend failed in-chroot (rc=${doctor_rc}); falling back to stock cargo" >&2
        cat "${doctor_log}" >&2
        rm -f "${ROOTFS}/usr/local/bin/cargo"
        if [[ "${REGICIDE_FORGE_STRICT:-0}" == "1" ]]; then
            echo "ERROR: REGICIDE_FORGE_STRICT=1 — aborting" >&2
            exit 1
        fi
        log_status "warning" "forge doctor failed (rc=${doctor_rc}); stock cargo fallback"
    fi
fi

REGICIDE_PACKAGES=(
    regicide-tools/regicide-installer
    regicide-tools/regicideos-code
    app-misc/fastfetch
)

for pkg in "${REGICIDE_PACKAGES[@]}"; do
    echo "Installing ${pkg}..."
    log_status "package" "${pkg}"
done
run_in_chroot emerge -q "${REGICIDE_PACKAGES[@]}"

# --- RegicideOS fastfetch sigil (NIN-inspired, red) -------------------------
# Generated at build time; the default user's fastfetch config points at it.
GEN="$(cd "$(dirname "$0")/.." && pwd)/gen-fastfetch-logo.py"
if command -v python3 >/dev/null 2>&1 && [[ -f "${GEN}" ]]; then
    mkdir -p "${ROOTFS}/usr/share/fastfetch/logos"
    if python3 "${GEN}" > "${ROOTFS}/usr/share/fastfetch/logos/regicideos.txt" 2>/dev/null \
        && [[ -s "${ROOTFS}/usr/share/fastfetch/logos/regicideos.txt" ]]; then
        if [[ -d "${ROOTFS}/home/regicide" ]]; then
            mkdir -p "${ROOTFS}/home/regicide/.config/fastfetch"
            cat > "${ROOTFS}/home/regicide/.config/fastfetch/config.jsonc" <<'CFGEOF'
{
  "logo": {
    "source": "/usr/share/fastfetch/logos/regicideos.txt"
  }
}
CFGEOF
            chown -R 1000:1000 "${ROOTFS}/home/regicide/.config" 2>/dev/null || true
        fi
        log_status "package" "regicideos fastfetch sigil"
    fi
fi

# --- installer launcher: VT2 model (parity with the Arch ISO) ---------------
# COSMIC is Wayland — no userspace tool can guarantee window focus there.
# The installer runs on its own VT and the launcher chvt's to it:
# keyboard-first, mouse-free, and relaunchable any time via the Applications
# entry ("Install RegicideOS").
cat > "${ROOTFS}/etc/systemd/system/regicide-installer.service" << 'EOF'
[Unit]
Description=RegicideOS installer (live ISO, VT2)
After=systemd-user-sessions.service

[Service]
Type=simple
TTYPath=/dev/tty2
StandardInput=tty
StandardOutput=tty
StandardError=inherit
TTYReset=yes
TTYVHangup=no
ExecStart=/bin/bash -c 'set -o pipefail; /usr/bin/regicide-installer 2>&1 | tee /tmp/regicide-install.log'
Restart=no
EOF
cat > "${ROOTFS}/usr/local/bin/regicide-launch" << 'EOF'
#!/bin/bash
# Hand the keyboard to the RegicideOS installer on its own VT (live media).
# Safe to re-run: re-fronts the installer if it is already running.
set -u
if [[ "$(id -u)" == "0" ]]; then SUDO=""; else SUDO="sudo"; fi
$SUDO systemctl stop getty@tty2.service 2>/dev/null || true
$SUDO systemctl start regicide-installer.service 2>/dev/null || \
    $SUDO sh -c 'exec setsid /usr/bin/regicide-installer </dev/tty2 >/dev/tty2 2>&1 &'
sleep 1
$SUDO chvt 2
EOF
chmod 0755 "${ROOTFS}/usr/local/bin/regicide-launch"
cat > "${ROOTFS}/etc/xdg/autostart/regicide-installer.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=Install RegicideOS
Comment=Guided installer for RegicideOS
Exec=/usr/local/bin/regicide-launch
Terminal=false
StartupNotify=false
EOF
mkdir -p "${ROOTFS}/usr/share/applications"
cp "${ROOTFS}/etc/xdg/autostart/regicide-installer.desktop" \
   "${ROOTFS}/usr/share/applications/regicide-installer.desktop"

# btrfs-assistant is optional: upstream 2.2 often fails with newer Qt6/gcc.
if run_in_chroot emerge -q "${COSMIC_EMERGE_OPTS[@]}" sys-fs/btrfs-assistant; then
    log_status "package" "sys-fs/btrfs-assistant"
else
    echo "WARNING: sys-fs/btrfs-assistant failed to build; continuing without it" >&2
    log_status "warning" "sys-fs/btrfs-assistant failed to build; continuing"
fi

clean_rootfs_transient
log_status "complete" "RegicideOS tools installed"
echo "Stage 5 complete."
