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
    app-misc/fastfetch
)

for pkg in "${REGICIDE_PACKAGES[@]}"; do
    echo "Installing ${pkg}..."
    log_status "package" "${pkg}"
done
run_in_chroot emerge -q "${REGICIDE_PACKAGES[@]}"

# btrfs-assistant is optional: upstream 2.2 often fails with newer Qt6/gcc.
if run_in_chroot emerge -q sys-fs/btrfs-assistant; then
    log_status "package" "sys-fs/btrfs-assistant"
else
    echo "WARNING: sys-fs/btrfs-assistant failed to build; continuing without it" >&2
    log_status "warning" "sys-fs/btrfs-assistant failed to build; continuing"
fi

clean_rootfs_transient
log_status "complete" "RegicideOS tools installed"
echo "Stage 5 complete."
