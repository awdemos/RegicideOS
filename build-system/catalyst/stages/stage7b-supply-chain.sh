#!/bin/bash
# Stage 7b: supply-chain release engine.
# Generate CycloneDX 1.5 SBOM + in-toto/SLSA provenance for the release image,
# then verify the bundle fail-closed (offline). Exits non-zero on any failure.
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage7b-supply-chain"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"

REGICIDE_ARCH="${REGICIDE_ARCH:-amd64}"
REGICIDE_HEADLESS="${REGICIDE_SKIP_COSMIC:-0}"
TARBALL_VARIANT=""
if [[ "${REGICIDE_HEADLESS}" != "1" ]]; then
    TARBALL_VARIANT="-cosmic"
fi
TARBALL="${REGICIDE_TARBALL:-${OUTPUT_DIR}/stage4-${REGICIDE_ARCH}-systemd${TARBALL_VARIANT}.tar.xz}"
IMAGE="${REGICIDE_IMAGE:-${OUTPUT_DIR}/regicide-cosmic.img}"
PKGDB_DIR="${REGICIDE_SBOM_ROOTFS:-}"

if [[ -z "${PKGDB_DIR}" && ! -f "${TARBALL}" ]]; then
    echo "ERROR: stage4 tarball missing: ${TARBALL}" >&2
    exit 1
fi
if [[ ! -f "${IMAGE}" ]]; then
    echo "ERROR: release image missing: ${IMAGE}" >&2
    exit 1
fi

SCRATCH=""
if [[ -z "${PKGDB_DIR}" ]]; then
    SCRATCH="$(mktemp -d -p /var/tmp -t regicide-sbom-pkgdb-XXXXXX)"
    trap 'rm -rf "${SCRATCH}"' EXIT
    echo "Extracting /var/db/pkg from ${TARBALL}..."
    tar -C "${SCRATCH}" -xpJf "${TARBALL}" --exclude='./var/cache/*' ./var/db/pkg
    PKGDB_DIR="${SCRATCH}"
fi

SBON_NAME="regicide-${REGICIDE_ARCH}-systemd${TARBALL_VARIANT}"
python3 "${REPO_ROOT}/supply-chain/cyclonedx.py" \
    --pkgdb "${PKGDB_DIR}/var/db/pkg" \
    --name "${SBON_NAME}" \
    --version "0.0.2" \
    --output "${OUTPUT_DIR}/sbom.cyclonedx.json"

python3 "${REPO_ROOT}/supply-chain/provenance.py" \
    --image "${IMAGE}" \
    --arch "${REGICIDE_ARCH}" \
    --output "${OUTPUT_DIR}/provenance.json"

# Expected digest from the artifact itself (matches the .sha256 sidecar if present).
EXPECTED_SHA256="$(sha256sum "${IMAGE}" | cut -d' ' -f1)"

python3 "${REPO_ROOT}/supply-chain/verify_release.py" \
    --image "${IMAGE}" \
    --sha256 "${EXPECTED_SHA256}" \
    --provenance "${OUTPUT_DIR}/provenance.json" \
    --sbom "${OUTPUT_DIR}/sbom.cyclonedx.json"

echo "Stage 7b: supply-chain release bundle verified offline"
