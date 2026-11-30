#!/bin/bash
set -euo pipefail

TARGET_ROOT="${1:?target rootfs or overlay directory is required}"
CATALYST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${CATALYST_DIR}/../.." && pwd)"
REGICIDE_UPDATE_STAGING="${TARGET_ROOT}/var/tmp/regicide_update_src"

rm -rf "${REGICIDE_UPDATE_STAGING}"
install -d "${REGICIDE_UPDATE_STAGING}/src" "${REGICIDE_UPDATE_STAGING}/data" \
    "${REGICIDE_UPDATE_STAGING}/build-system/catalyst"
cp -a "${REPO_ROOT}/src/regicide_update" "${REGICIDE_UPDATE_STAGING}/src/"
cp "${REPO_ROOT}/pyproject.toml" "${REGICIDE_UPDATE_STAGING}/"
cp "${REPO_ROOT}/build-system/catalyst/seed-overlays.sh" \
    "${REGICIDE_UPDATE_STAGING}/build-system/catalyst/"
cp "${REPO_ROOT}/data/regicide-rollback-apply.service" \
    "${REGICIDE_UPDATE_STAGING}/data/"
install -d "${REGICIDE_UPDATE_STAGING}/data/fastfetch/logos" \
    "${REGICIDE_UPDATE_STAGING}/data/desktop" \
    "${REGICIDE_UPDATE_STAGING}/data/homepage"
cp "${REPO_ROOT}/data/fastfetch/logos/regicideos.txt" \
    "${REGICIDE_UPDATE_STAGING}/data/fastfetch/logos/" 2>/dev/null || true
cp "${REPO_ROOT}/data/desktop/README.md" \
    "${REGICIDE_UPDATE_STAGING}/data/desktop/README.md"
cp "${REPO_ROOT}/data/homepage/homepage.html" \
    "${REGICIDE_UPDATE_STAGING}/data/homepage/homepage.html"
cp "${REPO_ROOT}/data/homepage/Rent-a-GPU.desktop" \
    "${REGICIDE_UPDATE_STAGING}/data/homepage/Rent-a-GPU.desktop"
