#!/bin/bash
# Determinism check: re-run the build and verify byte-identity of outputs.
#
# Usage:
#   supply-chain/check_determinism.sh [output-dir] [build-command]
#
# Without a current output directory, hashes the current artifacts and
# exits 0. With a second argument, re-runs that build command, then hashes
# both and compares. Exit 1 on mismatch.
set -euo pipefail

OUT_DIR="${1:-build-system/catalyst/output}"
BUILD_CMD="${2:-}"

hash_artifacts() {
    (cd "${OUT_DIR}" && sha256sum regicide-cosmic.img stage4-*.tar.xz sbom.spdx.json 2>/dev/null || true) | sort -k2
}

FIRST_HASHES="$(hash_artifacts)"

if [[ -z "${BUILD_CMD}" ]]; then
    echo "Current artifact hashes:"
    echo "${FIRST_HASHES}"
    exit 0
fi

echo "Re-running build for determinism check: ${BUILD_CMD}"
# shellcheck disable=SC2086
${BUILD_CMD}

SECOND_HASHES="$(hash_artifacts)"

if [[ "${FIRST_HASHES}" == "${SECOND_HASHES}" ]]; then
    echo "PASS: rebuilt artifacts are byte-identical"
    echo "${SECOND_HASHES}"
    exit 0
fi

echo "FAIL: rebuilt artifacts differ from first build" >&2
diff <(echo "${FIRST_HASHES}") <(echo "${SECOND_HASHES}") >&2 || true
exit 1
