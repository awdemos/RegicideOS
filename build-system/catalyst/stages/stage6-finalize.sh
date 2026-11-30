#!/bin/bash
# Stage 6: post-build configuration, cleanup, and stage4 tarball creation.
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage6-finalize"

log_status "start" "post-build configuration and tarball creation"
echo "Applying post-build configuration..."

# Use /var/tmp, not /tmp: run_in_chroot mounts a fresh tmpfs over /tmp, which
# would mask the staged sources needed by the shared finalizer.
"${CATALYST_DIR}/stage-update-sources.sh" "${ROOTFS}"
run_in_chroot bash < "${CATALYST_DIR}/stage4-systemd-cosmic.sh"

echo "Cleaning up..."
run_in_chroot bash <<'STAGE6CLEANEOF'
    rm -rf /var/tmp/portage/* /var/tmp/portage/.*[!.]* 2>/dev/null || true
    rm -rf /var/tmp/regicide_update_src 2>/dev/null || true
    rm -rf /tmp/* /tmp/.*[!.]* 2>/dev/null || true
STAGE6CLEANEOF

echo "Creating stage4 tarball..."
REGICIDE_HEADLESS="${REGICIDE_SKIP_COSMIC:-0}"
TARBALL_VARIANT=""
if [[ "${REGICIDE_HEADLESS}" != "1" ]]; then
    TARBALL_VARIANT="-cosmic"
fi
TARBALL_NAME="stage4-${REGICIDE_ARCH:-amd64}-systemd${TARBALL_VARIANT}.tar.xz"
log_status "tarball" "creating ${TARBALL_NAME}"
mkdir -p "${OUTPUT_DIR}"
OUTPUT_FILE="${OUTPUT_DIR}/${TARBALL_NAME}"

# stage7-sbom and stage8-vm-test key off the same filename pattern.
export REGICIDE_HEADLESS

XZ_OPT="-T${BUILD_JOBS} -1" tar -C "${ROOTFS}" -cpJf "${OUTPUT_FILE}" \
    --xattrs-include='*.*' \
    --numeric-owner \
    --exclude='./var/tmp/*' \
    --exclude='./tmp/*' \
    --exclude='./var/cache/distfiles/*' \
    --exclude='./var/cache/binpkgs/*' \
    .

log_status "complete" "stage4 tarball created"
echo "Stage 6 complete."
echo "Output: ${OUTPUT_FILE}"
