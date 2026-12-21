#!/bin/bash
# Stage 3a: install base CLI, toolchain, and foundation packages.
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage3-base-a"

log_status "start" "installing base foundation packages"
PACKAGES=(
    app-admin/sudo
    app-editors/nano
    app-eselect/eselect-repository
    app-shells/bash-completion
    dev-lang/rust-bin
    dev-util/glib-utils
    dev-util/wayland-scanner
    dev-vcs/git
    media-fonts/fonts-meta
    # NetworkManager must be a base package, not a desktop transitive dep:
    # stage6 enables it unconditionally and stage7 checks the unit in ALL
    # variants (desktop headless alike).  Desktop builds only had it because
    # cosmic-settings IUSE defaults +networkmanager; headless builds dropped
    # the whole COSMIC stack and NM vanished with it (dangling wants symlink).
    net-misc/networkmanager
    sys-apps/iproute2
    sys-apps/lsb-release
    sys-apps/mlocate
    sys-auth/rtkit
    sys-block/io-scheduler-udev-rules
    sys-power/power-profiles-daemon
)

# Init system is a first-class axis (common.sh). The openrc seed already ships
# sys-apps/openrc, but stage4's runlevel wiring and stage7's assertions need the
# package to be emerge-managed so its init scripts and @ world entry survive a
# rebuild; under systemd the same slot is filled by base-profile systemd.
if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    PACKAGES+=(sys-apps/openrc)
    log_status "init" "openrc: adding sys-apps/openrc to the base package set"
fi

for pkg in "${PACKAGES[@]}"; do
    echo "Installing ${pkg}..."
    log_status "package" "${pkg}"
done
run_in_chroot emerge -q "${PACKAGES[@]}"
