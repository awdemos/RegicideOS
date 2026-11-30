#!/bin/bash
set -euo pipefail

CATALYST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REGICIDE_DIR="$(cd "${CATALYST_DIR}/../.." && pwd)"
SPEC="${CATALYST_DIR}/stage4-systemd-cosmic.spec"
FSSCRIPT="${CATALYST_DIR}/stage4-systemd-cosmic.sh"

if [[ $EUID -ne 0 ]]; then
    echo "This script must be run as root (Catalyst requires root)"
    exit 1
fi

if ! command -v catalyst &> /dev/null; then
    echo "Catalyst not found. Install it first:"
    echo "  emerge -av dev-util/catalyst"
    exit 1
fi

if ! command -v mksquashfs &> /dev/null; then
    echo "mksquashfs not found. Install it first:"
    echo "  emerge -av sys-fs/squashfs-tools"
    exit 1
fi

CPU_COUNT="$(nproc)"
if (( CPU_COUNT > 1 )); then
    DEFAULT_BUILD_JOBS=$((CPU_COUNT - 1))
else
    DEFAULT_BUILD_JOBS=1
fi
BUILD_JOBS="${REGICIDE_BUILD_JOBS:-${DEFAULT_BUILD_JOBS}}"
SQUASHFS_COMP_LEVEL="${REGICIDE_SQUASHFS_COMP_LEVEL:-1}"
SQUASHFS_PROCESSORS="${REGICIDE_SQUASHFS_PROCESSORS:-${BUILD_JOBS}}"

CATALYST_TMP="/var/tmp/catalyst"
mkdir -p "${CATALYST_TMP}/config/stages"
mkdir -p "${CATALYST_TMP}/builds/default"
mkdir -p "${CATALYST_TMP}/tmp"

SEED_TARBALL="${CATALYST_TMP}/builds/default/stage3-amd64-systemd.tar.xz"
if [[ -d "${CATALYST_TMP}/builds/default/stage3-amd64-systemd" ]]; then
    rm -rf "${CATALYST_TMP}/builds/default/stage3-amd64-systemd"
fi
LEGACY_SEED_TARBALL="${CATALYST_TMP}/stage3-amd64-systemd.tar.xz"
if [[ ! -f "${SEED_TARBALL}" && -f "${LEGACY_SEED_TARBALL}" ]]; then
    mv "${LEGACY_SEED_TARBALL}" "${SEED_TARBALL}"
fi
if [[ ! -f "${SEED_TARBALL}" ]]; then
    echo "Downloading Gentoo stage3 seed..."
    LATEST_URL="https://distfiles.gentoo.org/releases/amd64/autobuilds/current-stage3-amd64-systemd/latest-stage3-amd64-systemd.txt"
    STAGE3_PATH="$(curl -fsSL "${LATEST_URL}" | awk '/\.tar\.xz/{print $1; exit}')"
    if [[ -z "${STAGE3_PATH}" ]]; then
        echo "ERROR: could not determine the stage3 download path" >&2
        exit 1
    fi
    curl -fL -o "${SEED_TARBALL}.tmp" \
        "https://distfiles.gentoo.org/releases/amd64/autobuilds/current-stage3-amd64-systemd/${STAGE3_PATH}"
    mv "${SEED_TARBALL}.tmp" "${SEED_TARBALL}"
fi

SEED_FIX_MARKER="${CATALYST_TMP}/stage3-amd64-systemd.permissions-fixed-v2"
rm -f "${SEED_TARBALL}.permissions-fixed" "${CATALYST_TMP}/stage3-amd64-systemd.permissions-fixed"
if [[ ! -f "${SEED_FIX_MARKER}" ]]; then
    SEED_FIX_DIR="${CATALYST_TMP}/seed-permissions"
    rm -rf "${SEED_FIX_DIR}"
    mkdir -p "${SEED_FIX_DIR}"
    tar -C "${SEED_FIX_DIR}" -xJf "${SEED_TARBALL}" \
        --xattrs-include='*.*' --numeric-owner --no-same-permissions
    chmod 0755 "${SEED_FIX_DIR}/etc" "${SEED_FIX_DIR}/etc/portage"
    chmod 1777 "${SEED_FIX_DIR}/tmp"
    XZ_OPT="-T${BUILD_JOBS} -1" tar -C "${SEED_FIX_DIR}" \
        -cpJf "${SEED_TARBALL}.tmp" --xattrs-include='*.*' --numeric-owner .
    mv "${SEED_TARBALL}.tmp" "${SEED_TARBALL}"
    rm -rf "${SEED_FIX_DIR}"
    touch "${SEED_FIX_MARKER}"
fi

ln -sf "${CATALYST_DIR}/overlay" "${CATALYST_TMP}/config/stages/overlay" 2>/dev/null || true
ln -sf "${CATALYST_DIR}/cosmic-overlay" "${CATALYST_TMP}/config/stages/cosmic-overlay" 2>/dev/null || true
cp -a "${CATALYST_DIR}/overlay/etc/portage/." "${CATALYST_TMP}/config/stages/"
OVERLAY_CACHE="${CATALYST_TMP}/overlay-cache"
rm -rf "${OVERLAY_CACHE}"
mkdir -p "${OVERLAY_CACHE}" /var/db/repos
cp -a "${CATALYST_DIR}/cosmic-overlay" "${OVERLAY_CACHE}/"
cp -a "${REGICIDE_DIR}/overlays/regicide-rust" "${OVERLAY_CACHE}/"
chmod -R a+rX "${OVERLAY_CACHE}"
ln -sfn "${OVERLAY_CACHE}/cosmic-overlay" /var/db/repos/cosmic-overlay
ln -sfn "${OVERLAY_CACHE}/regicide-rust" /var/db/repos/regicide-rust
mkdir -p "${CATALYST_TMP}/config/stages/package.mask"
(
    cd "${OVERLAY_CACHE}/cosmic-overlay"
    find . -name '*-9999.ebuild' | sed -E 's|^\./([^/]+)/[^/]+/([^/]+)\.ebuild$|=\1/\2|' | sort -u > /tmp/regicide-mask-all
    find . -name '*.ebuild' ! -name '*-9999.ebuild' -print0 \
        | xargs -0 grep -hoE '[a-z0-9._-]+/[a-z0-9._-]+-9999' \
        | sed -E 's|^([a-z0-9._-]+/[a-z0-9._-]+-9999).*$|=\1|' | sort -u > /tmp/regicide-mask-keep
    echo '=cosmic-utils/minimon-9999' >> /tmp/regicide-mask-keep
    grep -Fvx -f /tmp/regicide-mask-keep /tmp/regicide-mask-all
) > "${CATALYST_TMP}/config/stages/package.mask/cosmic-overlay-live"
chmod -R a+rX "${CATALYST_TMP}/config/stages"

NATIVE_ROOT_OVERLAY="${CATALYST_TMP}/native-root-overlay"
rm -rf "${NATIVE_ROOT_OVERLAY}"
mkdir -p "${NATIVE_ROOT_OVERLAY}"
"${CATALYST_DIR}/stage-update-sources.sh" "${NATIVE_ROOT_OVERLAY}"
chmod -R a+rX "${NATIVE_ROOT_OVERLAY}"

if [[ -f /tmp/snapshot_hash ]]; then
    SNAPSHOT_HASH=$(cat /tmp/snapshot_hash)
else
    SNAPSHOT_HASH=$(date +%Y%m%d)
fi
sed -e "s|\[CATALYST_DIR\]|${CATALYST_DIR}/|g" \
    -e "s|\[SNAPSHOT_HASH\]|${SNAPSHOT_HASH}|g" \
    -e "s|\[NATIVE_ROOT_OVERLAY\]|${NATIVE_ROOT_OVERLAY}|g" \
    "${SPEC}" > "${CATALYST_TMP}/config/stages/stage4-systemd-cosmic.spec"

SNAPSHOT="${CATALYST_TMP}/snapshots/gentoo-${SNAPSHOT_HASH}.sqfs"
SNAPSHOT_VALID=0
if [[ -f "${SNAPSHOT}" ]] && unsquashfs -cat "${SNAPSHOT}" profiles/repo_name >/dev/null 2>&1; then
    SNAPSHOT_VALID=1
fi
if [[ "${SNAPSHOT_VALID}" -ne 1 ]]; then
    echo "Creating Catalyst Portage snapshot ${SNAPSHOT_HASH}..."
    mkdir -p "${CATALYST_TMP}/snapshots"
    tar -C /var/db/repos/gentoo -cf - . | tar2sqfs "${SNAPSHOT}" \
        -q -f -j"${BUILD_JOBS}" -c gzip
fi

echo "Building RegicideOS COSMIC stage4..."
echo "  Spec: ${CATALYST_TMP}/config/stages/stage4-systemd-cosmic.spec"
echo "  Output: ${CATALYST_TMP}/builds/default/"

catalyst -a -f "${CATALYST_TMP}/config/stages/stage4-systemd-cosmic.spec"

TARBALL=$(ls -t "${CATALYST_TMP}/builds/default/"stage4-amd64-cosmic-systemd*.tar.xz 2>/dev/null | head -n1)
if [[ -f "${TARBALL}" ]]; then
    # Provide a stable filename for downstream tooling (e.g. Dagger pipelines).
    ln -sf "$(basename "${TARBALL}")" "${CATALYST_TMP}/builds/default/stage4-amd64-systemd-cosmic.tar.xz"

    echo ""
    echo "Stage4 tarball complete: ${TARBALL}"
    echo ""
    echo "Creating SquashFS image..."

    IMG_DIR="${REGICIDE_DIR}/build-system/catalyst/output"
    mkdir -p "${IMG_DIR}"

    # Use /var/tmp so the extracted rootfs does not exhaust a tmpfs-backed /tmp.
    ROOT_DIR=$(mktemp -d -p /var/tmp regicide-squashfs-root-XXXXXX)
    trap 'rm -rf "${ROOT_DIR}"' EXIT

    echo "Extracting tarball to ${ROOT_DIR}..."
    tar -C "${ROOT_DIR}" -xpJf "${TARBALL}"

    IMG_PATH="${IMG_DIR}/regicide-cosmic.img"
    echo "Creating SquashFS at ${IMG_PATH} (available space):"
    echo "  zstd compression level: ${SQUASHFS_COMP_LEVEL}"
    echo "  mksquashfs processors: ${SQUASHFS_PROCESSORS}"
    df -h "${IMG_DIR}"

    mksquashfs "${ROOT_DIR}" "${IMG_PATH}" \
        -comp zstd -Xcompression-level "${SQUASHFS_COMP_LEVEL}" \
        -processors "${SQUASHFS_PROCESSORS}" -noappend
    rm -rf "${ROOT_DIR}"
    
    echo ""
    echo "SquashFS image created: ${IMG_PATH}"
    echo ""
    echo "To install to a drive:"
    echo "  ./target/release/installer --image ${IMG_PATH} /dev/sdX"
    echo ""
    echo "To deploy to ROOTS partition manually:"
    echo "  cp ${IMG_PATH} /mnt/roots/"
else
    echo "Build may have failed. Check logs:"
    echo "  ${CATALYST_TMP}/logs/"
    exit 1
fi
