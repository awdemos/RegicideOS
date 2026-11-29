#!/bin/bash
# Stage 1: prepare the Gentoo stage3 seed and Portage snapshot.
set -euo pipefail

# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
STAGE_NAME="stage1-setup"

log_status "start" "preparing stage3 seed"
for cmd in bwrap curl tar; do
    if ! command -v "$cmd" &> /dev/null; then
        echo "ERROR: required command '$cmd' not found"
        exit 1
    fi
done

mkdir -p "${REGICIDE_BUILD_DIR}" "${ROOTFS}" "${STAGE3_DIR}"

STAGE3_FILE="${STAGE3_DIR}/${GENTOO_STAGE3_BASENAME}.tar.xz"
if [[ ! -f "${STAGE3_FILE}" ]]; then
    echo "Downloading Gentoo stage3 (${GENTOO_ARCH})..."
    LATEST_URL="https://distfiles.gentoo.org/releases/${GENTOO_ARCH}/autobuilds/current-${GENTOO_STAGE3_BASENAME}/latest-${GENTOO_STAGE3_BASENAME}.txt"
    STAGE3_PATH=$(curl -s "$LATEST_URL" | awk '/\.tar\.xz/{print $1; exit}')
    if [[ -z "${STAGE3_PATH}" ]]; then
        echo "ERROR: Could not determine stage3 download path"
        exit 1
    fi
    curl -o "${STAGE3_FILE}" "https://distfiles.gentoo.org/releases/${GENTOO_ARCH}/autobuilds/current-${GENTOO_STAGE3_BASENAME}/${STAGE3_PATH}"
    echo "Stage3 downloaded: ${STAGE3_FILE}"
else
    echo "Using existing stage3: ${STAGE3_FILE}"
fi

if [[ ! -f "${ROOTFS}/etc/passwd" ]]; then
    echo "Extracting stage3 to rootfs..."
    mkdir -p "${ROOTFS}/dev"
    # Remove any partial/unusable state from a previous interrupted run.
    rm -rf "${ROOTFS}"/* "${ROOTFS}"/.* 2>/dev/null || true
    tar -C "${ROOTFS}" -xJf "${STAGE3_FILE}" \
        --xattrs-include='*.*' --numeric-owner --no-same-permissions \
        --exclude='./dev/*' 2>/dev/null || \
    tar -C "${ROOTFS}" -xJf "${STAGE3_FILE}" \
        --no-same-permissions --exclude='./dev/*'
    echo "Stage3 extracted"
else
    echo "Rootfs already populated, skipping extraction"
fi

ensure_dirs

chown -R "$(id -u):$(id -g)" "${ROOTFS}"
chmod u+w "${ROOTFS}/etc/passwd" "${ROOTFS}/etc/shadow" \
    "${ROOTFS}/etc/group" "${ROOTFS}/etc/gshadow"

sed -i 's/^portage:x:[0-9]\+:/portage:x:0:/' "${ROOTFS}/etc/group"
sed -i 's/^portage:x:[0-9]\+:[0-9]\+:/portage:x:0:0:/' "${ROOTFS}/etc/passwd"

if [[ -z "$(ls -A "${ROOTFS}/var/db/repos/gentoo" 2>/dev/null)" ]]; then
    if [[ -n "${REGICIDE_HOST_PORTAGE_TREE:-}" && -d "${REGICIDE_HOST_PORTAGE_TREE}" ]]; then
        echo "Reusing synchronized Portage tree from the tooling container..."
        cp -a "${REGICIDE_HOST_PORTAGE_TREE}/." "${ROOTFS}/var/db/repos/gentoo/"
    else
        echo "Downloading portage snapshot..."
        if [[ ! -f "${PORTAGE_SNAPSHOT}" ]]; then
            curl -o "${PORTAGE_SNAPSHOT}" "https://distfiles.gentoo.org/snapshots/portage-latest.tar.xz"
        fi
        tar -C "${ROOTFS}/var/db/repos/gentoo" --strip-components=1 -xJf "${PORTAGE_SNAPSHOT}" --no-same-permissions 2>/dev/null || \
        tar -C "${ROOTFS}/var/db/repos/gentoo" --strip-components=1 -xJf "${PORTAGE_SNAPSHOT}" --no-same-permissions
        echo "Portage snapshot extracted"
    fi
else
    echo "Portage tree already present, skipping snapshot extraction"
fi

PROFILE="${GENTOO_PROFILE}"
echo "Setting profile to ${PROFILE}..."
run_in_chroot eselect profile set "$PROFILE"

clean_rootfs_transient
log_status "complete" "stage3 seed and portage snapshot ready"
echo "Stage 1 complete."
