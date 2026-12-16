#!/bin/bash
# Stage 3c: install Forge (third-party zero-LLVM rustc backend) into the rootfs.
# (installs under /usr/opt/forge; the stage-6 finalizer replaces /opt with a
#  symlink to /usr/opt)
#
# Pins a tag + SHA-256 fail-closed; no rustup side-load; no unpinned downloads.
# The toolchain the plugin loads is the image's own rustc — if Forge cannot
# load the plugin against it, stage5 reports a loud warning and falls back to
# the stock Gentoo toolchain (or aborts with REGICIDE_FORGE_STRICT=1).
#
# Env overrides:
#   REGICIDE_FORGE_TAG       (default v0.1.5)
#   REGICIDE_FORGE_SHA256    (default: published SHA256SUMS.txt value for x86_64-unknown-linux-gnu)
#   REGICIDE_SKIP_FORGE=1    skip stage entirely (offline / musl hosts)
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage3c-forge"

FORGE_TAG="${REGICIDE_FORGE_TAG:-v0.1.5}"

if [[ "${REGICIDE_SKIP_FORGE:-0}" == "1" ]]; then
    echo "Forge install skipped (REGICIDE_SKIP_FORGE=1)"
    exit 0
fi

case "$(uname -m)" in
    x86_64|amd64) FORGE_TARGET="x86_64-unknown-linux-gnu" ;;
    aarch64|arm64) FORGE_TARGET="aarch64-unknown-linux-gnu" ;;
    *) echo "ERROR: no Forge prebuilt for $(uname -m)"; exit 1 ;;
esac

# Fail closed unless the caller supplies a digest for the target that will be
# used, or the target is x86_64 (where we pin the published checksum).
FORGE_SHA256="${REGICIDE_FORGE_SHA256:-}"
if [[ -z "${FORGE_SHA256}" ]]; then
    if [[ "${FORGE_TARGET}" == "x86_64-unknown-linux-gnu" ]]; then
        FORGE_SHA256="d8b9cf6bac8a615e73b6417a2ee02828ead95628ed59b8d48eef93cb5ad7825d"
    else
        echo "ERROR: REGICIDE_FORGE_SHA256 required for ${FORGE_TARGET}" >&2
        exit 1
    fi
fi

FORGE_ARCHIVE="forge-${FORGE_TAG}-${FORGE_TARGET}.tar.gz"
FORGE_URL="https://github.com/0xtlt/forge/releases/download/${FORGE_TAG}/${FORGE_ARCHIVE}"
FORGE_HOME="${ROOTFS}/usr/opt/forge"

log_status "start" "installing Forge ${FORGE_TAG}"

mkdir -p "${FORGE_HOME}/tmp"
ARCHIVE="${FORGE_HOME}/tmp/${FORGE_ARCHIVE}"
echo "Downloading ${FORGE_URL} ..."
curl -fsSL --retry 3 --connect-timeout 30 --max-time 600 -o "${ARCHIVE}" "${FORGE_URL}"

echo "Verifying SHA-256 ..."
echo "${FORGE_SHA256}  ${ARCHIVE}" | sha256sum -c - || {
    echo "ERROR: Forge archive SHA-256 mismatch — refusing to install" >&2
    exit 1
}

# Refuse archive entries that would escape FORGE_HOME (absolute paths or
# .. traversal). The ./ prefix release tarballs use is benign: extraction
# runs with --strip-components=1.
if tar -tzf "${ARCHIVE}" | grep -E "(^/|(^|/)\.\.(/|$))"; then
    echo "ERROR: tarball contains suspicious paths - refusing to extract" >&2
    exit 1
fi

rm -rf "${FORGE_HOME}/backend" "${FORGE_HOME}/bin" "${FORGE_HOME}/manifest.json"
tar -xzf "${ARCHIVE}" -C "${FORGE_HOME}" --strip-components=1 --no-same-owner
rm -rf "${FORGE_HOME}/tmp"

chmod 755 "${FORGE_HOME}/bin/forge"
mkdir -p "${ROOTFS}/usr/local/bin"
ln -sf "/usr/opt/forge/bin/forge" "${ROOTFS}/usr/local/bin/forge"

# Make cargo resolve to Forge: `forge <cargo-arg>` passes unknown args
# through to cargo unchanged and wraps build/test/clippy/etc with the
# Forge backend.  Danger: the plugin must load into the image's rustc (built
# for 1.100.1).  stage5 checks `forge doctor` in the chroot and falls back
# to stock cargo if the ABI does not match.
mkdir -p "${ROOTFS}/usr/local/bin"
# Always (re)write the shim: a stale or missing shim would silently fall back.
cat > "${ROOTFS}/usr/local/bin/cargo" <<'EOF'
#!/bin/sh
# Forge cargo shim: `forge <any cargo command>` forwards unknown subcommands
# to cargo and wraps build-ish subcommands with the Forge backend.
exec /usr/opt/forge/bin/forge "$@"
EOF
chmod 755 "${ROOTFS}/usr/local/bin/cargo"
echo "Installed cargo shim -> /usr/opt/forge/bin/forge"

log_status "complete" "Forge ${FORGE_TAG} installed into ${FORGE_HOME}"
echo "Stage 3c (Forge) complete."
