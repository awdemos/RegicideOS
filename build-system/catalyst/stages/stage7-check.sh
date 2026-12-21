#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage7-check"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REGICIDE_ARCH="${REGICIDE_ARCH:-amd64}"
REGICIDE_HEADLESS="${REGICIDE_SKIP_COSMIC:-0}"
TARBALL_VARIANT=""
if [[ "${REGICIDE_HEADLESS}" != "1" ]]; then
    TARBALL_VARIANT="-cosmic"
fi
TARBALL="${REGICIDE_TARBALL:-${OUTPUT_DIR}/stage4-${REGICIDE_ARCH}-${INIT_SUFFIX}${TARBALL_VARIANT}.tar.xz}"
VERIFY_SCRATCH_DIR="${REGICIDE_VERIFY_DIR:-/var/tmp}"
mkdir -p "${VERIFY_SCRATCH_DIR}"
ROOTS_DIR="$(mktemp -d -p "${VERIFY_SCRATCH_DIR}" -t regicide-check-XXXXXX)"
trap 'chmod -R +w "${ROOTS_DIR}" 2>/dev/null || true; rm -rf "${ROOTS_DIR}"' EXIT

if [[ ! -f "${TARBALL}" ]]; then
    echo "ERROR: stage4 tarball missing: ${TARBALL}" >&2
    exit 1
fi

echo "Extracting stage4 once for SBOM and verification..."
tar -C "${ROOTS_DIR}" -xpJf "${TARBALL}" --overwrite \
    --exclude='./var/cache/distfiles/*' \
    --exclude='./var/cache/binpkgs/*' \
    --exclude='./var/tmp/*' \
    --exclude='./tmp/*' .

REGICIDE_SBOM_ROOTFS="${ROOTS_DIR}" "${SCRIPT_DIR}/stage7-sbom.sh"
REGICIDE_VERIFY_ROOTFS="${ROOTS_DIR}" "${SCRIPT_DIR}/stage7-verify.sh"
