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

# Install regidicedb (product optional). Enabled by default; set
# REGICIDE_INCLUDE_REGICIDEDB=0 to exclude it from the image. Only ships a
# prebuilt binary for amd64; arm64 builds skip with a loud warning.
REGICIDE_INCLUDE_REGICIDEDB="${REGICIDE_INCLUDE_REGICIDEDB:-1}"
REGICIDEDB_BIN_DIR="${REGICIDEDB_BIN_DIR:-}"
if [[ "${REGICIDE_INCLUDE_REGICIDEDB}" != "1" ]]; then
    echo "Stage 6: regicideDB excluded (REGICIDE_INCLUDE_REGICIDEDB=${REGICIDE_INCLUDE_REGICIDEDB})"
elif [[ "${REGICIDE_ARCH:-amd64}" != "amd64" ]]; then
    echo "Stage 6: regicideDB skipped — no prebuilt ${REGICIDE_ARCH} binary; build one and set REGICIDEDB_BIN_DIR" >&2
elif [[ -z "${REGICIDEDB_BIN_DIR}" || ! -x "${REGICIDEDB_BIN_DIR}/regidicedb" || ! -x "${REGICIDEDB_BIN_DIR}/regidicedb-server" ]]; then
    echo "Stage 6: regicideDB enabled but binaries missing (REGICIDEDB_BIN_DIR='${REGICIDEDB_BIN_DIR}') — skipping install" >&2
else
    echo "Stage 6: installing regidicedb binaries from ${REGICIDEDB_BIN_DIR}"
    install -Dm755 "${REGICIDEDB_BIN_DIR}/regidicedb" "${ROOTFS}/usr/local/bin/regidicedb"
    install -Dm755 "${REGICIDEDB_BIN_DIR}/regidicedb-server" "${ROOTFS}/usr/local/bin/regidicedb-server"
    install -Dm644 "${CATALYST_DIR}/../../data/regidicedb.service" "${ROOTFS}/etc/systemd/system/regidicedb.service"
    mkdir -p "${ROOTFS}/var/lib/regidicedb"
    run_in_chroot bash -c 'chown -R regicide:regicide /var/lib/regidicedb 2>/dev/null || true'
fi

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
# Init system is part of the artifact name: systemd and OpenRC images are not
# interchangeable, and stage7/stage8 pick their checks from this suffix.
TARBALL_NAME="stage4-${REGICIDE_ARCH:-amd64}-${INIT_SUFFIX}${TARBALL_VARIANT}.tar.xz"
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
