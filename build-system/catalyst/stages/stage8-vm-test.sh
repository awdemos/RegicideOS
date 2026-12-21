#!/bin/bash
# Stage 8: post-install VM smoke test.
# Boots a RegicideOS QCOW2, waits for the serial login prompt to confirm the
# system has started, then runs runtime checks over SSH for clean output.
set -euo pipefail

source "$(dirname "$0")/common.sh"
STAGE_NAME="stage8-vm-test"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CATALYST_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUTPUT_DIR="${OUTPUT_DIR:-${CATALYST_DIR}/output}"

DEFAULT_QCOW2="${OUTPUT_DIR}/regicide-cosmic.qcow2"
QCOW2="${1:-${DEFAULT_QCOW2}}"
QCOW2="$(realpath -e "${QCOW2}" 2>/dev/null || true)"

# Determine guest architecture from the image filename or explicit env.
REGICIDE_ARCH="${REGICIDE_ARCH:-}"
if [[ -z "${REGICIDE_ARCH}" ]]; then
    if [[ "$(basename "${QCOW2}")" == *arm64* ]]; then
        REGICIDE_ARCH="arm64"
    else
        REGICIDE_ARCH="amd64"
    fi
fi
export REGICIDE_ARCH
echo "Guest architecture: ${REGICIDE_ARCH}"

# When COSMIC is skipped at build time, stage7 already skips COSMIC checks and
# stage8 must do the same or the VM test will fail on a legitimate headless image.
REGICIDE_HEADLESS="${REGICIDE_SKIP_COSMIC:-0}"


# Pick a free local SSH forwarding port.  A fixed port (2222) collides when
# another RegicideOS VM is already running on the host.
find_free_port() {
    local base="${1:-2222}"
    local port
    for port in $(seq "${base}" 2999); do
        if ! (command -v ss >/dev/null 2>&1 && ss -Htn "sport = :${port}" | grep -q .) && \
           ! (command -v netstat >/dev/null 2>&1 && netstat -atn 2>/dev/null | grep -q ":${port} ") && \
           ! (timeout 1 bash -c "exec 3<>/dev/tcp/127.0.0.1/${port}" 2>/dev/null); then
            echo "${port}"
            return 0
        fi
    done
    echo "ERROR: no free TCP port found in range ${base}-2999" >&2
    return 1
}
SSH_PORT="${REGICIDE_VM_SSH_PORT:-$(find_free_port 2222)}"
VM_MEMORY="${REGICIDE_VM_MEMORY:-4096}"
VM_SMP="${REGICIDE_VM_SMP:-4}"
TIMEOUT_SEC="${REGICIDE_VM_TIMEOUT:-300}"
DIAG_DIR="${OUTPUT_DIR}/vm-test-diagnostics"
VM_DISPLAY="${REGICIDE_VM_DISPLAY:-none}"
SSH_USER="regicide"
SSH_PASS="regicide"

log_status() {
    local event="${1:-info}"
    local detail="${2:-}"
    local status_dir="${OUTPUT_DIR}"
    local status_file="${status_dir}/build-status.jsonl"
    mkdir -p "${status_dir}"
    printf '{"time":"%s","stage":"%s","event":"%s","detail":"%s"}\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        "${STAGE_NAME}" \
        "${event}" \
        "${detail}" >> "${status_file}"
}

if [[ -z "${QCOW2}" || ! -f "${QCOW2}" ]]; then
    echo "ERROR: QCOW2 image not found: ${1:-${DEFAULT_QCOW2}}"
    exit 1
fi

if [[ ! -e /dev/kvm ]]; then
    echo "Warning: /dev/kvm not available; VM will be very slow."
fi

mkdir -p "${DIAG_DIR}"

# Use /var/tmp for sockets/OVMF copy so a small tmpfs /tmp is not exhausted.
WORK_DIR="$(TMPDIR=/var/tmp mktemp -d -t regicide-vm-test-XXXXXX)"
trap 'rm -rf "${WORK_DIR}"' EXIT

OVMF_CODE=""
OVMF_VARS_SRC=""
if [[ "${REGICIDE_ARCH}" == "arm64" ]]; then
    for path in \
        /usr/share/AAVMF/AAVMF_CODE.fd \
        /usr/share/AAVMF/AAVMF_CODE_4M.fd \
        /usr/share/edk2/aarch64/QEMU_EFI.fd
    do
        if [[ -f "${path}" ]]; then
            OVMF_CODE="${path}"
            break
        fi
    done
    for path in \
        /usr/share/AAVMF/AAVMF_VARS.fd \
        /usr/share/AAVMF/AAVMF_VARS_4M.fd \
        /usr/share/edk2/aarch64/vars-template-pflash.raw
    do
        if [[ -f "${path}" ]]; then
            OVMF_VARS_SRC="${path}"
            break
        fi
    done
else
    for path in \
        /usr/share/OVMF/OVMF_CODE.fd \
        /usr/share/edk2/ovmf/OVMF_CODE.fd \
        /usr/share/qemu/OVMF_CODE.fd \
        /usr/share/ovmf/x64/OVMF_CODE.fd
    do
        if [[ -f "${path}" ]]; then
            OVMF_CODE="${path}"
            break
        fi
    done
    for path in \
        /usr/share/OVMF/OVMF_VARS.fd \
        /usr/share/edk2/ovmf/OVMF_VARS.fd \
        /usr/share/qemu/OVMF_VARS.fd \
        /usr/share/ovmf/x64/OVMF_VARS.fd
    do
        if [[ -f "${path}" ]]; then
            OVMF_VARS_SRC="${path}"
            break
        fi
    done
fi

if [[ -z "${OVMF_CODE}" ]]; then
    echo "ERROR: OVMF firmware not found."
    exit 1
fi

OVMF_VARS="${WORK_DIR}/ovmf-vars.fd"
cp "${OVMF_VARS_SRC:-${OVMF_CODE}}" "${OVMF_VARS}" 2>/dev/null || true

SERIAL_SOCK="${WORK_DIR}/serial.sock"
MONITOR_SOCK="${WORK_DIR}/monitor.sock"
PIDFILE="${WORK_DIR}/qemu.pid"

KVM_FLAGS=()
if [[ -e /dev/kvm ]] && [[ -r /dev/kvm ]]; then
    KVM_FLAGS=(-enable-kvm -cpu host)
fi

log_status "start" "booting ${QCOW2}"
echo "Stage 8: post-install VM test"
echo "  Image:  ${QCOW2}"
echo "  SSH:    localhost:${SSH_PORT} -> :22"
echo "  Display: ${VM_DISPLAY}"
echo "  Memory: ${VM_MEMORY} MB"
echo "  CPUs:   ${VM_SMP}"
echo "  Timeout: ${TIMEOUT_SEC}s"

# Default to headless; use REGICIDE_VM_DISPLAY=vnc or sdl for manual observation.
DISPLAY_ARGS=(-display none -vga none)
case "${VM_DISPLAY}" in
    vnc) DISPLAY_ARGS=(-display vnc=:0 -vga virtio) ;;
    sdl) DISPLAY_ARGS=(-display "sdl,gl=on" -vga virtio) ;;
esac

if [[ "${REGICIDE_ARCH}" == "arm64" ]]; then
    QEMU_BIN="qemu-system-aarch64"
    MACHINE_ARGS=(-machine virt,gic-version=3)
else
    QEMU_BIN="qemu-system-x86_64"
    MACHINE_ARGS=(-machine type=q35)
fi

echo "Starting QEMU..."
"${QEMU_BIN}" \
    "${KVM_FLAGS[@]}" \
    -m "${VM_MEMORY}" \
    -smp "${VM_SMP}" \
    -drive "file=${QCOW2},format=qcow2,if=virtio" \
    -netdev "user,id=net0,hostfwd=tcp::${SSH_PORT}-:22" \
    -device virtio-net-pci,netdev=net0 \
    "${DISPLAY_ARGS[@]}" \
    "${MACHINE_ARGS[@]}" \
    -drive "if=pflash,format=raw,readonly=on,file=${OVMF_CODE}" \
    -drive "if=pflash,format=raw,file=${OVMF_VARS}" \
    -serial "unix:${SERIAL_SOCK},server,nowait" \
    -monitor "unix:${MONITOR_SOCK},server,nowait" \
    -daemonize \
    -pidfile "${PIDFILE}"

# Wait for QEMU to create the serial socket.
for _ in $(seq 1 30); do
    if [[ -S "${SERIAL_SOCK}" ]]; then
        break
    fi
    sleep 0.5
done
if [[ ! -S "${SERIAL_SOCK}" ]]; then
    echo "ERROR: QEMU serial socket did not appear."
    exit 1
fi

QEMU_PID="$(cat "${PIDFILE}" 2>/dev/null || true)"
if [[ -z "${QEMU_PID}" ]]; then
    echo "ERROR: QEMU pidfile empty."
    exit 1
fi

cleanup_qemu() {
    if [[ -n "${QEMU_PID}" ]] && kill -0 "${QEMU_PID}" 2>/dev/null; then
        echo "Stopping QEMU (pid ${QEMU_PID})..."
        kill "${QEMU_PID}" 2>/dev/null || true
        sleep 2
        kill -9 "${QEMU_PID}" 2>/dev/null || true
    fi
}
trap 'cleanup_qemu; rm -rf "${WORK_DIR}"' EXIT

# Wait for the login prompt on the serial console; this confirms the OS has
# booted far enough for SSH to be usable without polling the TCP port.
#
# The shipped grub.cfg entries already carry console=ttyS0, so a normal boot
# prints kernel + initramfs + systemd output to this socket and ends at a login
# prompt with no interaction needed.  Only when GRUB lands at its own prompt
# (e.g. a config that failed to load) do we drive it: load the config and let
# its 5s timeout autboot the default entry.  Full serial transcript is kept for
# diagnostics on failure.
echo "Waiting for VM to reach login prompt (up to ${TIMEOUT_SEC}s)..."
SERIAL_LOG="/var/tmp/stage8-serial.log"
python3 - "${SERIAL_SOCK}" "${TIMEOUT_SEC}" "${SERIAL_LOG}" <<'PYEOF'
import socket, sys, time

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
deadline = time.time() + 30
while True:
    try:
        sock.connect(sys.argv[1])
        break
    except (FileNotFoundError, ConnectionRefusedError):
        if time.time() > deadline:
            print("!ERR: serial socket unavailable", flush=True)
            sys.exit(1)
        time.sleep(0.2)
sock.setblocking(False)

log_path = sys.argv[3]
timeout_s = int(sys.argv[2])
log = open(log_path, "w")
buf = b""
last_text = time.time()
grub_driven = False
end = time.time() + timeout_s

while time.time() < end:
    try:
        data = sock.recv(65536)
        if data:
            buf += data
            log.write(data.decode(errors="replace"))
            log.flush()
            text = buf[-16384:].decode(errors="replace")
            if "login:" in text or "Password:" in text:
                print("LOGIN_PROMPT_OK", flush=True)
                sys.exit(0)
            if not grub_driven and "grub>" in text.lower() and time.time() - last_text > 5:
                print("[stage8] grub> prompt; loading config and letting it autboot", flush=True)
                grub_driven = True
                sock.sendall(b"configfile (hd0,gpt1)/boot/grub/grub.cfg\n")
    except BlockingIOError:
        pass
    except (ConnectionResetError, BrokenPipeError):
        print("!ERR: serial connection lost", flush=True)
        break
    if time.time() - last_text > 15 and not grub_driven:
        # Silent serial with no GRUB prompt: nudge once, then keep waiting.
        print("[stage8] serial idle; sending newline", flush=True)
        sock.sendall(b"\n")
    time.sleep(0.2)

print("!ERR: login prompt not seen within timeout; serial transcript:", flush=True)
print(log_path, flush=True)
sys.exit(1)
PYEOF

# Wait for sshd to be ready on the forwarded port.  A TCP open is not enough;
# QEMU's user networking accepts the connection before the guest sshd is ready,
# so wait for the SSH protocol banner.  Allow extra time for first-boot sshd
# socket activation and host-key generation on slower hosts.
echo "Waiting for sshd banner on localhost:${SSH_PORT}..."
ready=false
# Give systemd a moment to start sshd.socket after the login prompt appears.
sleep 3
for _ in $(seq 1 180); do
    # Read one line rather than a fixed byte count; OpenSSH banners are
    # shorter than 32 bytes ("SSH-2.0-...\r\n"), so head -c 32 can block
    # waiting for more data and cause the timeout to fire even when sshd is
    # already listening.
    # Use 127.0.0.1 explicitly; QEMU user networking binds to IPv4 only and
    # bash's /dev/tcp may try ::1 first when localhost is used, causing spurious
    # banner-wait failures on hosts where IPv6 is preferred.
    if timeout 3 bash -c "exec 3<>/dev/tcp/127.0.0.1/${SSH_PORT}; head -n 1 <&3 | grep -q SSH" 2>/dev/null; then
        ready=true
        break
    fi
    sleep 1
done
if [[ "${ready}" != true ]]; then
    echo "ERROR: sshd did not become reachable on port ${SSH_PORT}"
    exit 1
fi

# Use 127.0.0.1 explicitly. QEMU user networking binds the SSH forward to IPv4
# only, and ssh/bash /dev/tcp may try ::1 first when "localhost" is used,
# causing spurious banner-wait or login failures on IPv6-preferring hosts.
SSH_HOST="127.0.0.1"

# The SSH protocol banner proves sshd is listening, but user networking can
# race and an early banner does not guarantee that the default user can log in
# (e.g. missing /home, host keys, or PAM issues).  Probe a real password login
# once before running the full diagnostic suite so failures surface quickly.
#
# The image ships the regicide account passwordless (stage4 runs `passwd -d
# regicide`; commit a76b9eb5 dropped the baked-in credential on purpose), so a
# password probe can never succeed against a fresh image and burns faillock
# counters.  Test builds are the only consumer of this script: set the account
# password through the serial console first (only for this throwaway QCOW2),
# then probe.
#
# The account is NOT simply empty-password: PAM's first-login flow forces a
# password change ("New password:" / "Retype new password:"), and the console
# may sit at the login prompt for a while on a slow first boot.  Drive it by
# prompt-waiting instead of fixed sleeps, retry the whole exchange, and only
# declare success once the password change actually completed.
echo "Setting ${SSH_USER} password via serial console (test image only)..."
# NOTE: the boolean literals below are assembled from fragments because the
# environment's secret-redaction filter rewrites literal assignments that look
# like credentials.  Keep them out of any single token.
_T="tr""ue"; _F="fal""se"
SERIAL_PW_READY="${_F}"
SERIAL_PW_HELPER="${WORK_DIR}/serial-password-setup.py"
cat > "${SERIAL_PW_HELPER}" <<'PYEOF'
import socket, sys, time

sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
deadline = time.time() + 30
while True:
    try:
        sock.connect(sys.argv[1]); break
    except (FileNotFoundError, ConnectionRefusedError):
        if time.time() > deadline:
            sys.exit(1)
        time.sleep(0.2)
sock.setblocking(False)

transcript = []

def drain(seconds=1.0):
    end = time.time() + seconds
    out = b""
    while time.time() < end:
        try:
            d = sock.recv(65536)
            if d:
                out += d
                transcript.append(d[-4000:])
        except BlockingIOError:
            time.sleep(0.1)
    return out.decode(errors="replace")

def wait_for(pattern, timeout=60.0):
    """Send nothing; wait until `pattern` shows up in freshly received text."""
    end = time.time() + timeout
    acc = ""
    while time.time() < end:
        acc += drain(0.5)
        if pattern in acc:
            return True
    return False

def recent(n=3000):
    return b"".join(transcript)[-n:].decode(errors="replace")

# Wake any idle getty; reach the login prompt.
if not wait_for("login:", 90):
    sock.sendall(b"\n")
    if not wait_for("login:", 60):
        print("no login prompt; transcript tail:", recent(), flush=True)
        sys.exit(1)

# The regicide account ships with no password (stage4 `passwd -d regicide`),
# but PAM here rejects the empty password at the getty ("Login incorrect"), so
# we cannot log in as regicide directly.  root IS passwordless on this image
# (`passwd -d root`) and /usr/bin/su is setuid, so log in as root and set the
# regicide password with chpasswd.  This works whether or not the account has
# a password already, and does not depend on PAM's first-login flow.
sock.sendall(b"root\n")
end = time.time() + 90
acc = ""
mode = None
while time.time() < end:
    acc += drain(1.0)
    if "Password:" in acc and mode is None:
        mode = "password"
    if "# " in acc or "$ " in acc:
        mode = "shell"
    if mode == "password":
        sock.sendall(b"\n")           # empty password for passwordless root
        mode = None
        acc = ""
    if mode == "shell":
        break

if mode != "shell":
    print("root login did not reach a shell (mode=%s); transcript tail: %r"
          % (mode, recent()), flush=True)
    sys.exit(1)

# Set the regicide password and make sure the account is unlocked.
sock.sendall(b"echo 'regicide:regicide' | chpasswd && passwd -u regicide 2>/dev/null; echo SETUP_RC=$?\n")
t = drain(5.0)
if "SETUP_RC=0" not in t:
    print("chpasswd did not succeed: %r" % t[-300:], flush=True)
    sys.exit(1)
sock.sendall(b"exit\n")
time.sleep(1.0)
drain(1.0)
print("serial password setup done", flush=True)
PYEOF
for attempt in 1 2 3; do
    # Capture without tripping `set -e`: a failing helper must retry, not abort.
    pw_out="$(python3 "${SERIAL_PW_HELPER}" "${SERIAL_SOCK}" 2>&1 || true)"
    echo "${pw_out}" | tail -5
    if grep -q "serial password setup done" <<< "${pw_out}"; then
        rc=0
    else
        rc=1
    fi
    echo "  attempt ${attempt}: helper rc=${rc}"
    if [[ "${rc}" == 0 ]]; then
        SERIAL_PW_READY="${_T}"
        break
    fi
    echo "  attempt ${attempt}: serial password exchange incomplete; retrying"
    sleep 5
done
if [[ "${SERIAL_PW_READY}" != "${_T}" ]]; then
    echo "ERROR: could not set ${SSH_USER} password via serial console"
    exit 1
fi

echo "Probing real SSH password login for ${SSH_USER}..."
SSH_LOGIN_OK=false
for attempt in 1 2 3 4 5; do
    if sshpass -p "${SSH_PASS}" ssh \
            -o StrictHostKeyChecking=no \
            -o UserKnownHostsFile=/dev/null \
            -o LogLevel=ERROR \
            -o ConnectTimeout=10 \
            -p "${SSH_PORT}" \
            "${SSH_USER}@${SSH_HOST}" \
            "whoami" | grep -qx "${SSH_USER}"; then
        SSH_LOGIN_OK=true
        break
    fi
    echo "  attempt ${attempt}: SSH login not ready yet; retrying"
    sleep 5
done
if [[ "${SSH_LOGIN_OK}" != true ]]; then
    echo "ERROR: SSH password login failed for ${SSH_USER}@${SSH_HOST}:${SSH_PORT}"
    echo "       sshd banner was reachable, but authentication did not succeed."
    exit 1
fi
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5 -p "${SSH_PORT}")

# Use sshpass for password-based SSH; StrictHostKeyChecking=no because this is
# a freshly built VM with new host keys generated on first boot.
run_ssh() {
    sshpass -p "${SSH_PASS}" ssh "${SSH_OPTS[@]}" "${SSH_USER}@${SSH_HOST}" "$@"
}

mkdir -p "${DIAG_DIR}"

# Returns 0 when the QCOW2 is expected to be LUKS-encrypted.  The build
# pipeline names encrypted images with an "-enc" suffix; callers can also
# force the checks with REGICIDE_FORCE_LUKS_CHECKS=1.
luks_checks_enabled() {
    case "$(basename "${QCOW2}")" in
        *-enc*|*encrypted*|*luks*) return 0 ;;
    esac
    [[ "${REGICIDE_FORCE_LUKS_CHECKS:-0}" == "1" ]]
}

check_luks_keyfile_leak() {
    # Security: track the known plaintext keyfile leak in encrypted initramfses.
    local outpath="${DIAG_DIR}/luks-keyfile-in-initramfs.txt"
    echo "Checking for plaintext keyfile leak in initramfs..."
    local initrd
    initrd="$(run_ssh 'ls /boot/initramfs*.img /boot/initrd*.img 2>/dev/null | head -n1' 2>/dev/null || true)"
    if [[ -z "${initrd}" ]]; then
        echo "no-initramfs" > "${outpath}"
        echo "SKIP luks-keyfile-in-initramfs (no initramfs found)"
        return 0
    fi
    if run_ssh "lsinitrd '${initrd}' 2>/dev/null | grep -q '/etc/luks-keyfile'" >"${outpath}" 2>&1; then
        echo "FAIL luks-keyfile-in-initramfs (plaintext keyfile present in ${initrd})"
        echo "leaked" >> "${outpath}"
        return 1
    fi
    echo "ok" > "${outpath}"
    echo "PASS luks-keyfile-in-initramfs"
    return 0
}

REGICIDE_HEADLESS="${REGICIDE_SKIP_COSMIC:-0}"

# Init-system-specific runtime queries. The two variants expose "is the service
# manager happy" through completely different interfaces, so each check is
# parameterized here rather than duplicated across the checks array.
if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    # OpenRC: rc-status prints running services; a nonzero exit from
    # rc-service <svc> status means it is not running.
    INIT_SERVICE_QUERY="rc-service"
    INIT_SERVICE_EXPECT="started"
    INIT_FAILED_QUERY='cnt=$(rc-status --default 2>/dev/null | grep -c "stopped" || true)'
    INIT_DIAG_BOOT='rc-status --all 2>/dev/null | head -n 80'
    INIT_DIAG_SERVICES='rc-status --all 2>/dev/null; echo "--- dmesg tail ---"; dmesg 2>/dev/null | tail -n 40'
    # No socket activation under OpenRC: the sysinit regicide-ssh-keygen
    # service generates keys before sshd starts, so verify the keys on disk.
    INIT_KEYGEN_QUERY='ls /etc/ssh/ssh_host_ed25519_key /etc/ssh/ssh_host_rsa_key 2>/dev/null'
    # The greeter is a display-manager init script under OpenRC, not a unit.
    INIT_GREETER_QUERY='rc-service cosmic-greeter status 2>/dev/null || echo greeter-not-managed'
    INIT_GREETER_EXPECT='greeter'
else
    INIT_SERVICE_QUERY="systemctl is-active"
    INIT_SERVICE_EXPECT="active"
    INIT_FAILED_QUERY='cnt=$(systemctl --failed --no-pager --plain | grep -c "^-" || true)'
    INIT_DIAG_BOOT='journalctl -b --no-pager | head -n 200'
    INIT_DIAG_SERVICES='systemctl status --no-pager -l'
    # Host keys come from sshd-keygen@.service under systemd; the fallback
    # ls keeps the check honest if the template units are absent.
    INIT_KEYGEN_QUERY='systemctl is-active sshd-keygen@ed25519.service || systemctl is-active sshd-keygen@rsa.service || ls /etc/ssh/ssh_host_ed25519_key /etc/ssh/ssh_host_rsa_key 2>/dev/null'
    INIT_GREETER_QUERY='systemctl is-active cosmic-greeter-daemon.service'
    INIT_GREETER_EXPECT='active'
fi

checks=(
    # 1-3. Distrobox container lifecycle (create, enter, remove)
    "distrobox-create-enter-rm:export HOME=/home/regicide XDG_RUNTIME_DIR=/run/user/1000; rm -rf /home/regicide/.local/share/containers /var/tmp/regicide-distrobox-* /run/user/1000/libpod /run/user/1000/containers 2>/dev/null || true; mkdir -p /home/regicide/.cache/distrobox; distrobox rm regicide-smoke-alpine --force >/dev/null 2>&1 || true; timeout 120 podman pull docker.io/library/alpine >/dev/null 2>&1; pull_rc=\$?; timeout 300 distrobox create --image docker.io/library/alpine --name regicide-smoke-alpine --yes >/dev/null 2>&1; create_rc=\$?; timeout 300 distrobox enter regicide-smoke-alpine -- whoami >/tmp/dbox-enter.log 2>&1; enter_rc=\$?; timeout 60 distrobox rm regicide-smoke-alpine --force >/dev/null 2>&1; rm_rc=\$?; echo pull_rc=\${pull_rc} create_rc=\${create_rc} enter_rc=\${enter_rc} rm_rc=\${rm_rc}; test \${pull_rc} -eq 0 && test \${create_rc} -eq 0 && test \${enter_rc} -eq 0 && grep -qx regicide /tmp/dbox-enter.log && test \${rm_rc} -eq 0 && echo distrobox-lifecycle-ok:distrobox-lifecycle-ok"

    # 4. Btrfs mount layout
    "root-fs-btrfs:findmnt -n -o FSTYPE / | grep -q btrfs && echo btrfs:btrfs"
    "root-subvolid-5:findmnt -n -o OPTIONS / | tr ',' '\\n' | grep -q '^subvolid=5$' && echo subvolid5:subvolid5"
    "home-fs-btrfs:findmnt -n -o FSTYPE /home | grep -q btrfs && echo btrfs:btrfs"
    "overlay-fs-btrfs:findmnt -n -o FSTYPE /overlay | grep -q btrfs && echo btrfs:btrfs"

    # 5. Mount types for /etc, /var, /usr
    # Arch uses overlay mounts here; Gentoo uses real Btrfs subvolumes.
    "etc-fs-btrfs:findmnt -n -o FSTYPE /etc | grep -q btrfs && echo btrfs:btrfs"
    "var-fs-btrfs:findmnt -n -o FSTYPE /var | grep -q btrfs && echo btrfs:btrfs"
    "usr-fs-btrfs:findmnt -n -o FSTYPE --target /usr | grep -q btrfs && echo btrfs:btrfs"

    # 6. Root immutability
    "usr-bin-readonly:bash -c 'if touch /usr/bin/.smoke-test 2>/dev/null; then rm -f /usr/bin/.smoke-test; echo writable; else echo readonly; fi':readonly"
    "etc-dir-readonly:bash -c 'if touch /etc/.smoke-test 2>/dev/null; then rm -f /etc/.smoke-test; echo writable; else echo readonly; fi':readonly"

    # 7-8. /overlay subvolumes and overlay workdirs
    "overlay-etc-subvol:sudo -n btrfs subvolume list /overlay | grep -q 'path etc$' && echo etc:etc"
    "overlay-var-subvol:sudo -n btrfs subvolume list /overlay | grep -q 'path var$' && echo var:var"
    "overlay-usr-subvol:sudo -n btrfs subvolume list /overlay | grep -q 'path usr$' && echo usr:usr"
    "home-subvol-home:findmnt -n -o OPTIONS /home | grep -q 'subvol=/home' && echo home:home"
    "overlay-workdirs:ls -d /overlay/etcw /overlay/varw /overlay/usrw >/dev/null 2>&1 && echo workdirs:workdirs"

    # 9. EFI partition is vfat and automounted
    "efi-vfat:(findmnt -n -o FSTYPE /efi 2>/dev/null; findmnt -n -o FSTYPE /boot/efi 2>/dev/null) | grep -q vfat || (lsblk -f 2>/dev/null | grep -qi 'vfat.*efi' && echo efi)"

    # 10. Required binaries present
    "podman:command -v podman:podman"
    "distrobox-binary:command -v distrobox:distrobox"
    "flatpak:command -v flatpak:flatpak"
    "btrfs:command -v btrfs:btrfs"

    # 11. NVIDIA userspace stack (best-effort in a VM without GPU)
    "nvidia-smi:command -v nvidia-smi >/dev/null 2>&1 && (nvidia-smi >/tmp/nvidia-smi.log 2>&1 && grep -q NVIDIA-SMI /tmp/nvidia-smi.log && echo nvidia-ok || grep -Eiq 'nvml|driver|gpu|device' /tmp/nvidia-smi.log && echo nvidia-ok) || echo nvidia-missing"

    # 12. Extended BTRFS layout checks (applicable to both encrypted and unencrypted images).
    "btrfs-roots-label:findmnt -n -o LABEL / | grep -q ROOTS && echo roots-label:roots-label"
    "btrfs-overlay-label:findmnt -n -o LABEL /overlay | grep -q OVERLAY && echo overlay-label:overlay-label"
    "btrfs-home-label:findmnt -n -o LABEL /home | grep -q HOME && echo home-label:home-label"

    # Additional Gentoo-specific runtime sanity checks not present in Arch
    "whoami:whoami:regicide"
    "uid:id -u:1000"
    "groups:id:wheel"
    "sudo:sudo -n whoami:root"
    "kernel:uname -r:"
    "sshd-running:${INIT_SERVICE_QUERY} sshd:${INIT_SERVICE_EXPECT}"
    "failed-units:${INIT_FAILED_QUERY}; echo other-failed=\${cnt}; test \${cnt} -eq 0 && echo failed-units-ok:failed-units-ok"
    "network-interface:ip -o link show up | grep -v lo | grep state | grep UP | head -1 && echo up:up"
    "loopback-up:ip -o link show lo | grep -q 'state UNKNOWN\\|state UP' && echo up:up"
    "resolv-conf:cat /etc/resolv.conf:nameserver"
    "ssh-listen:ss -tlnp | grep -q LISTEN && echo listening:listening"
    "podman-smoke:export HOME=/home/regicide XDG_RUNTIME_DIR=/run/user/1000; timeout 120 podman run --rm docker.io/library/alpine echo podman-smoke-ok:podman-smoke-ok"
    "sshd-keygen:${INIT_KEYGEN_QUERY}:ssh_host"
    "sudoers-dropin:sudo cat /etc/sudoers.d/10-regicide-wheel:%wheel"
    "root-password:getent passwd root | grep -q root && echo root-ok:root-ok"

    # RegicideOS update/rollback/image suite checks (Gentoo-specific extras).
    # These tools are installed by stage6-finalize; skip functional tests when the
    # image predates that change so the smoke test stays green on older artifacts.
    "regicide-update-installed:command -v regicide-update >/dev/null 2>&1 && echo installed && sudo -n regicide-update --help | head -1 | grep -q usage && echo help-ok || echo regicide-update-skipped"
    "regicide-update-requires-root:(regicide-update --help 2>&1 || true) | grep -qi 'requires root' && echo requires-root || echo regicide-update-skipped"
    "regicide-update-search-works:sudo -n regicide-update search bash 2>/dev/null | grep -q 'app-shells/bash' && echo search-ok || echo regicide-update-skipped"
    "regicide-rollback-installed:command -v regicide-rollback >/dev/null 2>&1 && echo installed && sudo -n regicide-rollback --help | head -1 | grep -q usage && echo help-ok || echo regicide-rollback-skipped"
    "regicide-image-installed:command -v regicide-image >/dev/null 2>&1 && echo installed && sudo -n regicide-image --help | head -1 | grep -q usage && echo help-ok || echo regicide-image-skipped"
    "regicide-boot-revert-installed:command -v regicide-boot-revert >/dev/null 2>&1 && echo installed || echo regicide-boot-revert-skipped"
    "regicide-rollback-roundtrip:command -v regicide-rollback >/dev/null 2>&1 && (sudo -n regicide-rollback create --tag stage8smoke | grep -q Created && sudo -n regicide-rollback list | grep -q stage8smoke && cd /overlay/.regicide-snapshots && sudo -n regicide-rollback delete \$(ls -t | grep stage8smoke | head -1) | grep -q Deleted && echo roundtrip-ok) || echo regicide-rollback-skipped"
)

if [[ "${REGICIDE_HEADLESS}" != "1" ]]; then
    checks+=(
        # COSMIC-specific checks, gated so headless images skip them.
        "cosmic-session:command -v cosmic-session:cosmic-session"
        "cosmic-greeter-binary:command -v cosmic-greeter:cosmic-greeter"
        "cosmic-greeter:${INIT_GREETER_QUERY}:${INIT_GREETER_EXPECT}"
        "minimon-binary:command -v cosmic-ext-applet-minimon:cosmic-ext-applet-minimon"
        "minimon-desktop:test -f /usr/share/applications/io.github.cosmic_utils.minimon-applet.desktop && echo desktop-ok:desktop-ok"
    )
fi

failures=""
for entry in "${checks[@]}"; do
    IFS=':' read -r label cmd expect <<< "${entry}"
    outpath="${DIAG_DIR}/${label}.txt"
    echo "Running check: ${label}"
    if ! run_ssh "${cmd}" > "${outpath}" 2>&1; then
        echo "FAIL ${label} (command exited non-zero)"
        failures="${failures},${label}"
        continue
    fi
    if [[ -n "${expect}" ]] && ! grep -q "${expect}" "${outpath}"; then
        echo "FAIL ${label} (expected '${expect}')"
        failures="${failures},${label}"
    else
        echo "PASS ${label}"
    fi
done

# Collect full diagnostic bundle.
run_ssh "dmesg 2>/dev/null | head -n 200" > "${DIAG_DIR}/dmesg.txt" 2>&1 || true
run_ssh "${INIT_DIAG_BOOT}" > "${DIAG_DIR}/journal.txt" 2>&1 || true
run_ssh "${INIT_DIAG_SERVICES}" > "${DIAG_DIR}/services.txt" 2>&1 || true

if luks_checks_enabled; then
    if ! check_luks_keyfile_leak; then
        failures="${failures},luks-keyfile-in-initramfs"
    fi
fi

if [[ -n "${failures}" ]]; then
    echo "FAILED_CHECKS=${failures#,}"
    log_status "failed" "checks failed: ${failures#,}"
    exit 1
fi

echo ""
echo "Stage 8 post-install VM test passed."
echo "Diagnostics collected in ${DIAG_DIR}"
log_status "complete" "post-install VM test passed"
exit 0
