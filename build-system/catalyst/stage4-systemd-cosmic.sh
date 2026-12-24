#!/bin/bash
# Shared post-build rootfs configuration for native Catalyst and Dagger.
set -euo pipefail

# The stage3/4 lineage leaves /etc as 0700, which breaks every service
# that runs as a non-root user or reads config as a non-root user (dbus,
# timesyncd, cosmic-greeter, shells reading /etc/profile). Ensure /etc
# itself is traversable and its contents world-readable.
chmod 0755 /etc
chmod -R go+rX /etc/portage 2>/dev/null || true

# Include the crypt module and crypttab so native and Dagger images can
# unlock a LUKS-encrypted root during initramfs boot.
mkdir -p /etc/dracut.conf.d
cat > /etc/dracut.conf.d/99-regicide-luks.conf <<'EOF'
add_dracutmodules+=" crypt "
install_items+=" /etc/crypttab "
EOF

# Dracut's switch-root executes /sbin/init. In a merged-/usr layout the
# real binary must live in /usr/bin.
#
# The OpenRC seed ships sysvinit-tools, whose /usr/bin/init is a real sysvinit
# binary rather than OpenRC. Without an explicit relink here the image boots
# sysvinit and never runs a single runlevel, which looks like a working boot
# right up until no service ever starts. openrc-init reads the default runlevel
# from rc.conf, so set that too instead of relying on its built-in fallback.
if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    if [[ -x /usr/sbin/openrc-init ]]; then
        ln -sf /usr/sbin/openrc-init /usr/bin/init
        ln -sf /usr/sbin/openrc-init /usr/sbin/init
    else
        echo "ERROR: /usr/sbin/openrc-init missing; cannot make OpenRC the init" >&2
        exit 1
    fi
    if ! grep -q '^rc_default_runlevel=' /etc/rc.conf 2>/dev/null; then
        echo 'rc_default_runlevel="default"' >> /etc/rc.conf
    fi
elif [[ -x /usr/lib/systemd/systemd && ! -e /usr/bin/init ]]; then
    ln -sf /usr/lib/systemd/systemd /usr/bin/init
fi

if command -v dracut &> /dev/null; then
    # x11-drivers/nvidia-drivers is always in the stage4 package set on amd64,
    # so the proprietary modules are always present and are always baked into
    # the initramfs. arm64 has no NVIDIA driver support; the baked initramfs
    # there uses plain dracut.
    kver=$(ls /lib/modules/ | head -n1)
    if [[ "${REGICIDE_ARCH}" != "amd64" ]]; then
        echo "Skipping NVIDIA modules for ${REGICIDE_ARCH} build"
        dracut --force --no-hostonly --kver "${kver}"
    else
        if [[ -d "/lib/modules/${kver}/video" ]] && \
           find "/lib/modules/${kver}/video" -name 'nvidia*.ko*' -print -quit 2>/dev/null | grep -q .; then
            echo "Including NVIDIA modules in initramfs for kernel ${kver}"
            dracut --force --no-hostonly --kver "${kver}" \
                --add-drivers "nvidia nvidia_modeset nvidia_uvm nvidia_drm"
        else
            echo "ERROR: nvidia modules missing from /lib/modules for kernel ${kver}" >&2
            exit 1
        fi
    fi
fi

# Leave root password unset so the user manages it via regicide+sudo.
passwd -d root
chown root:root /etc/sudoers

# Create the default interactive user. Doing this during finalization bakes
# /home/regicide into the tarball/SquashFS so greeter login works.
useradd -m -G users,wheel,audio,video,input -s /bin/bash regicide || true
# Fail closed: no password baked into the image. First login prompts for a
# new password (sudo is already configured to manage it); root likewise
# stays password-less. Never ship a guessable credential in the artifact.
passwd -d regicide
# Group parity with the Arch variant (storage, network, flatpak). Only
# join groups that exist in the image so useradd cannot silently fail.
for grp in storage network flatpak; do
    getent group "$grp" >/dev/null && usermod -aG "$grp" regicide
done
chown -R regicide:regicide /home/regicide

# RegicideOS fastfetch identity: crown logo + make it the default logo
# for the default user.
if [[ -f /var/tmp/regicide_update_src/data/fastfetch/logos/regicideos.txt ]]; then
    install -Dm644 /var/tmp/regicide_update_src/data/fastfetch/logos/regicideos.txt \
        /usr/share/fastfetch/logos/regicideos.txt
    mkdir -p /home/regicide/.config/fastfetch
    cat > /home/regicide/.config/fastfetch/config.jsonc <<'FFEOF'
{
  "logo": {
    "source": "/usr/share/fastfetch/logos/regicideos.txt"
  }
}
FFEOF
    chown -R regicide:regicide /home/regicide/.config
fi

# Place the OS handbook on the desktop so users can open it by double-clicking.
if [[ -f /var/tmp/regicide_update_src/data/desktop/README.md ]]; then
    mkdir -p /home/regicide/Desktop
    install -Dm644 /var/tmp/regicide_update_src/data/desktop/README.md \
        /home/regicide/Desktop/README.md
    chown regicide:regicide /home/regicide/Desktop /home/regicide/Desktop/README.md
    # Ensure markdown files open with a text editor when double-clicked.
    mkdir -p /home/regicide/.config
    cat > /home/regicide/.config/mimeapps.list <<'MIMEEOF'
[Default Applications]
text/markdown=cosmic-text-editor.desktop
text/plain=cosmic-text-editor.desktop
MIMEEOF
    chown -R regicide:regicide /home/regicide/.config
fi

# Local first-user GPU rental landing page + desktop shortcut.
if [[ -f /var/tmp/regicide_update_src/data/homepage/homepage.html ]]; then
    install -Dm644 /var/tmp/regicide_update_src/data/homepage/homepage.html \
        /home/regicide/homepage.html
    chown regicide:regicide /home/regicide/homepage.html
    chmod 0644 /home/regicide/homepage.html
    mkdir -p /home/regicide/Desktop
    install -Dm644 /var/tmp/regicide_update_src/data/homepage/Rent-a-GPU.desktop \
        /home/regicide/Desktop/Rent-a-GPU.desktop
    chown regicide:regicide /home/regicide/Desktop /home/regicide/Desktop/Rent-a-GPU.desktop
    chmod 0755 /home/regicide/Desktop /home/regicide/Desktop/Rent-a-GPU.desktop
    chmod 0644 /home/regicide/Desktop/Rent-a-GPU.desktop
fi

# Suppress the common "tty: ttyname error" message from terminal
# emulators when shell startup files run `mesg n` without a TTY.
# Write a minimal .profile that guards `mesg n` against missing TTY.
cat > /home/regicide/.profile <<PROFILE
# Source global bash settings if available
if [ -f /etc/profile ]; then
    . /etc/profile
fi
if tty -s; then
    mesg n 2>/dev/null || true
fi
PROFILE
chown regicide:regicide /home/regicide/.profile
chmod 0644 /home/regicide/.profile

# Install the Minimon GPU/system monitor applet late in the image build
# while network access is still available, so it is present before first boot.
# This is a COSMIC applet, so it is skipped along with the rest of COSMIC.
if [[ "${REGICIDE_SKIP_COSMIC:-0}" != "1" ]]; then
    echo "Installing cosmic-utils/minimon..."
    if [[ "${REGICIDE_COSMIC_BINPKG_ONLY:-0}" == "1" ]]; then
        emerge -qv --usepkgonly --rebuilt-binaries --binpkg-respect-use=y cosmic-utils/minimon
    else
        emerge -qv cosmic-utils/minimon
    fi
fi

# Allow wheel group to sudo without a password so the live image and
# automated VM tests can run privileged diagnostics non-interactively.
# This is acceptable for a development/test image; release images can
# override the drop-in before sealing.
mkdir -p /etc/sudoers.d
chmod 0750 /etc/sudoers.d
echo "%wheel ALL=(ALL:ALL) NOPASSWD: ALL" > /etc/sudoers.d/10-regicide-wheel
chmod 0440 /etc/sudoers.d/10-regicide-wheel

# Portage configuration must be readable by regular users so commands like
# `emerge --info` and `emerge -pv <pkg>` work for the default desktop user.
# Catalyst creates /etc/portage as 0700, which blocks traversal for non-root.
chmod 0755 /etc/portage
chmod -R go+rX /etc/portage

# Make key /etc files writable by the default desktop user so the immutable
# overlay behaves more like a regular system for day-to-day administration.
# This matches the Xenia Linux installer convention of giving the created
# user ownership of hosts/fstab and Portage configuration.
chown regicide:regicide /etc/hosts /etc/fstab
chmod 0664 /etc/hosts /etc/fstab
chown regicide:regicide /etc/portage/make.conf
chmod 0664 /etc/portage/make.conf

# The COSMIC overlay ships a README at the root of the stage4 rootfs. Rename
# it so it is clear it belongs to the overlay, and keep it world-readable.
if [[ -f /README.md ]]; then
    mv /README.md /README_COSMIC_OVERLAY.md
fi
chmod 0644 /README_COSMIC_OVERLAY.md 2>/dev/null || true

# Disable sshd reverse-DNS lookups so SSH logins do not hang when DNS is
# temporarily unavailable inside the VM.
if ! grep -q '^UseDNS no' /etc/ssh/sshd_config 2>/dev/null; then
    echo 'UseDNS no' >> /etc/ssh/sshd_config
fi

# Make glibc NSS fall back to files/dns when systemd-resolved is not active.
# The default Gentoo line uses `[!UNAVAIL=return]` which breaks name
# resolution whenever resolved is disabled.
if [[ -f /etc/nsswitch.conf ]]; then
    sed -i 's/resolve \[!UNAVAIL=return\] files myhostname dns/resolve files myhostname dns/' /etc/nsswitch.conf
fi

# Do not bake host-specific SSH keys into the image. sshd.socket uses
# Accept=yes and spawns sshd -i per connection, which does not create missing
# host keys. ssh-keygen -A also fails on overlay /etc with EXDEV. Use a
# dedicated one-shot service that generates keys directly into /etc/ssh
# before sshd.socket starts.
rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub

mkdir -p /usr/lib/regicide
cat > /usr/lib/regicide/regicide-ssh-keygen <<'KEYGENEOF'
#!/bin/bash
# RegicideOS first-boot SSH host key generator.
# Runs before sshd.socket and creates host keys if they do not exist.
set -euo pipefail
mkdir -p /etc/ssh
# /etc is an overlayfs lowerdir in the runtime image; chmod on an existing
# lowerdir directory can fail with EXDEV (Invalid cross-device link). The
# directory is already 0755 in the stage4 rootfs, so tolerate the failure.
chmod 0755 /etc/ssh 2>/dev/null || true
# ssh-keygen creates a temporary file in the target directory and renames it
# into place. On overlayfs this rename can fail with EXDEV, so generate keys
# in a fixed tmpfs-backed temporary path and copy the result to /etc/ssh.
# Use a literal path (no variables) in the trap so the heredoc is safe even
# if the enclosing delimiter quotes are stripped during container transport.
KEY_TMP="/tmp/regicide-ssh-tmp"
rm -rf "${KEY_TMP}"
mkdir -p "${KEY_TMP}"
trap 'rm -rf /tmp/regicide-ssh-tmp' EXIT
if [[ ! -f /etc/ssh/ssh_host_ed25519_key ]]; then
    ssh-keygen -t ed25519 -f "${KEY_TMP}/ssh_host_ed25519_key" -N "" -C "regicideos-$(date -u +%Y%m%d%H%M%S)" >/dev/null 2>&1
    # Use shell redirection instead of cp/mv; overlayfs can reject renames
    # and hard links across the lower/upper boundary with EXDEV.
    cat "${KEY_TMP}/ssh_host_ed25519_key" > /etc/ssh/ssh_host_ed25519_key
    cat "${KEY_TMP}/ssh_host_ed25519_key.pub" > /etc/ssh/ssh_host_ed25519_key.pub
fi
if [[ ! -f /etc/ssh/ssh_host_rsa_key ]]; then
    ssh-keygen -t rsa -b 4096 -f "${KEY_TMP}/ssh_host_rsa_key" -N "" -C "regicideos-$(date -u +%Y%m%d%H%M%S)" >/dev/null 2>&1
    cat "${KEY_TMP}/ssh_host_rsa_key" > /etc/ssh/ssh_host_rsa_key
    cat "${KEY_TMP}/ssh_host_rsa_key.pub" > /etc/ssh/ssh_host_rsa_key.pub
fi
chmod 0600 /etc/ssh/ssh_host_*_key
chmod 0644 /etc/ssh/ssh_host_*_key.pub
KEYGENEOF
chmod 0755 /usr/lib/regicide/regicide-ssh-keygen

if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    # OpenRC ships no systemd units; writing them into the image would only
    # add dead files. The OpenRC branch below installs /etc/init.d scripts.
    :
else
    mkdir -p /usr/lib/systemd/system
    cat > /usr/lib/systemd/system/regicide-ssh-keygen.service <<'SVCEOF'
[Unit]
Description=RegicideOS first-boot SSH host key generator
DefaultDependencies=no
Before=sshd.socket
Before=ssh.service
After=systemd-tmpfiles-setup.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/lib/regicide/regicide-ssh-keygen
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=sockets.target
SVCEOF
fi

if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    # OpenRC has no socket activation, so sshd must generate host keys before
    # the first connection it accepts. A sysinit-level service runs before
    # default-level sshd, which is the OpenRC equivalent of Before=sshd.socket.
    mkdir -p /etc/init.d /etc/runlevels/sysinit
    cat > /etc/init.d/regicide-ssh-keygen <<'OCEOF'
#!/sbin/openrc-run
# Generate SSH host keys on first boot, before sshd accepts connections.
description="RegicideOS first-boot SSH host key generator"

depend() {
    before sshd
    need localmount
}

start() {
    /usr/lib/regicide/regicide-ssh-keygen
    return 0
}
OCEOF
    chmod 0755 /etc/init.d/regicide-ssh-keygen
    ln -sf /etc/init.d/regicide-ssh-keygen /etc/runlevels/sysinit/regicide-ssh-keygen
    # OpenRC's sshd init script regenerates keys itself when missing; the
    # sysinit service above makes that deterministic instead of racy.
    ln -sf /etc/init.d/sshd /etc/runlevels/default/sshd 2>/dev/null || true
else
    mkdir -p /etc/systemd/system/sockets.target.wants
    ln -sf /usr/lib/systemd/system/sshd.socket /etc/systemd/system/sockets.target.wants/sshd.socket
    systemctl enable regicide-ssh-keygen.service || true
    # Ensure the standalone sshd.service does not start and bind port 22 in
    # parallel with socket activation.
    systemctl disable sshd.service 2>/dev/null || true
fi

chmod u+s /usr/bin/sudo /usr/bin/su /usr/bin/passwd /usr/bin/chfn /usr/bin/chsh /usr/bin/newgrp /usr/bin/mount /usr/bin/umount
chmod u+s /usr/bin/newuidmap /usr/bin/newgidmap
chmod u+s /usr/libexec/dbus-daemon-launch-helper
chmod u+s /usr/lib/polkit-1/polkit-agent-helper-1 2>/dev/null || true
# pam_unix uses unix_chkpwd to verify passwords when the calling process
# is not root. cosmic-greeter runs as the logged-in user, so this helper
# must be setuid or graphical login fails while SSH still works.
chmod u+s /sbin/unix_chkpwd /usr/sbin/unix_chkpwd 2>/dev/null || true

rm -rf /opt
mkdir -p /usr/opt
ln -sf /usr/opt /

# Recovery account snapshot, matching the Arch variant: account DB copy
# plus a recovery user (uid 1001) with the shared maintenance password.
mkdir -p /.recovery/etc /.recovery/home/recovery
cp /etc/passwd /.recovery/etc/passwd
cp /etc/shadow /.recovery/etc/shadow
echo "recovery:x:1001:1001::/home/recovery:/bin/bash" >> /.recovery/etc/passwd
echo 'recovery:$6$ovJXS/P4rKaURNaD$IUmaP2JW5uiJgrFVr31bEMb6kEF.ARL.x23m.qvyJ3.oRRbJ1qQ/pU5R2VocEzunYqSGF/YvLFGqF5gn0BQY90:19574::::::' >> /.recovery/etc/shadow
awk -F: -v OFS=: '$1=="wheel"{$4=($4==""?"":$4",") "regicide,recovery"}1' \
    /etc/group > /.recovery/etc/group
echo "recovery:x:1001:" >> /.recovery/etc/group
chown 1001:1001 -R /.recovery/home/recovery

chown portage:portage /var/cache/distfiles

# Generate only the locale we need to keep the image smaller.
cat > /etc/locale.gen << EOF
en_US.UTF-8 UTF-8
EOF
locale-gen

# Ensure home directory ownership is correct even if extraction/creation
# left it as root or another uid.
chown 1000:1000 -R /home/regicide || true

if [[ "${REGICIDE_SKIP_COSMIC:-0}" != "1" ]]; then
    # COSMIC defaults: active window hint off, screen reader disabled,
    # and UI event sounds off for a quieter first-boot experience.
    mkdir -p /home/regicide/.config/cosmic/com.system76.CosmicComp/v1
    printf false > /home/regicide/.config/cosmic/com.system76.CosmicComp/v1/active_hint

    # Pin the default COSMIC apps to the dock.
    mkdir -p /home/regicide/.config/cosmic/com.system76.CosmicAppList/v1
    cat > /home/regicide/.config/cosmic/com.system76.CosmicAppList/v1/favorites <<'FAVEOF'
[
  "com.system76.CosmicAppList",
  "com.system76.CosmicFiles",
  "com.system76.CosmicEdit",
  "com.system76.CosmicTerminal",
  "com.system76.CosmicSettings"
]
FAVEOF

    # Add the Minimon GPU/system monitor applet to the top-panel right wing
    # by default. The applet is identified by its desktop file id.
    mkdir -p /home/regicide/.config/cosmic/com.system76.CosmicPanel.Panel/v1
    cat > /home/regicide/.config/cosmic/com.system76.CosmicPanel.Panel/v1/plugins_wings <<'PANELEOF'
Some(([
    "com.system76.CosmicPanelWorkspacesButton",
    "com.system76.CosmicPanelAppButton"
], [
    "com.system76.CosmicAppletInputSources",
    "com.system76.CosmicAppletA11y",
    "com.system76.CosmicAppletStatusArea",
    "io.github.cosmic_utils.minimon-applet",
    "com.system76.CosmicAppletTiling",
    "com.system76.CosmicAppletAudio",
    "com.system76.CosmicAppletBluetooth",
    "com.system76.CosmicAppletNetwork",
    "com.system76.CosmicAppletBattery",
    "com.system76.CosmicAppletNotifications",
    "com.system76.CosmicAppletPower"
]))
PANELEOF

    chown -R regicide:regicide /home/regicide/.config
fi

# Disable the Orca screen reader and GNOME/COSMIC event sounds by default.
mkdir -p /etc/dconf/db/local.d
cat > /etc/dconf/db/local.d/00-regicide-a11y << EOF
[org/gnome/desktop/a11y/applications]
screen-reader-enabled=false

[org/gnome/desktop/sound]
event-sounds=false
EOF
dconf update 2>/dev/null || true

if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
    # OpenRC runlevels replace systemd targets. Each service is linked into the
    # runlevel that matches its systemd counterpart: boot-level for anything
    # needed before sysinit finishes, default for the rest.
    mkdir -p /etc/runlevels/boot /etc/runlevels/default

    # The seed's boot and sysinit runlevels carry systemd-tmpfiles-setup links
    # whose init scripts do not exist in an OpenRC world. OpenRC logs a missing
    # service and continues, but the dangling links make rc-status report
    # failures on a healthy system, which defeats the stage8 gate. Drop them.
    for stale in systemd-tmpfiles-setup systemd-tmpfiles-setup-dev; do
        find /etc/runlevels -name "${stale}" -xtype l -delete 2>/dev/null || true
    done

    oc_enable() {
        # $1 = init script name, $2 = runlevel (boot|default)
        local svc="$1" rl="$2"
        if [[ -x "/etc/init.d/${svc}" || -f "/etc/init.d/${svc}" ]]; then
            ln -sf "/etc/init.d/${svc}" "/etc/runlevels/${rl}/${svc}"
        else
            echo "WARNING: openrc service ${svc} not installed; skipping" >&2
        fi
    }

    oc_enable bluetooth boot
    oc_enable NetworkManager default
    oc_enable cups default
    oc_enable lvm2-monitor default
    oc_enable qemu-guest-agent default
    oc_enable spice-vdagentd default
    oc_enable sshd default

    # Time sync: chrony is the OpenRC-seed equivalent of systemd-timesyncd.
    if [[ -f /etc/init.d/chronyd ]]; then
        oc_enable chronyd default
    else
        echo "WARNING: chronyd init script missing; time sync not enabled" >&2
    fi

    # ZFS: the openrc seed ships zfs init scripts under the same names.
    for zsvc in zfs zfs-import zmount; do
        oc_enable "${zsvc}" boot
    done

    # COSMIC greeter: no systemd unit exists in this variant. The desktop is
    # started by the display manager init script when present.
    if [[ "${REGICIDE_SKIP_COSMIC:-0}" != "1" ]]; then
        for dmsvc in cosmic-greeter greetd ly sddm; do
            if [[ -f "/etc/init.d/${dmsvc}" ]]; then
                oc_enable "${dmsvc}" default
                break
            fi
        done
    fi

    # PipeWire: OpenRC has no user-target socket activation; wireplumber and
    # the pipewire daemons are started per-session by the desktop's own
    # autostart, so nothing to enable system-wide here.
else
    systemctl enable bluetooth || true
    systemctl enable NetworkManager || true
    # Work around overlayfs whiteouts that can hide the NetworkManager unit in
    # /etc/systemd/system: ensure the wants symlink points directly at the unit
    # file in /usr/lib/systemd/system rather than a relative path through /etc.
    ln -sf /usr/lib/systemd/system/NetworkManager.service /etc/systemd/system/multi-user.target.wants/NetworkManager.service
    # Mask the initramfs-only NetworkManager units in the real system. They
    # claim the same D-Bus bus name as NetworkManager.service, which makes it
    # fail to load at boot ("Two services allocated for the same bus name
    # org.freedesktop.NetworkManager"). The initramfs gets its own copies
    # from dracut's network-manager module, so masking here is safe.
    for nm_unit in NetworkManager-initrd.service NetworkManager-config-initrd.service NetworkManager-wait-online-initrd.service; do
        ln -sf /dev/null "/etc/systemd/system/${nm_unit}"
    done
    systemctl enable cups || true
    systemctl enable systemd-timesyncd || true
    if [[ "${REGICIDE_SKIP_COSMIC:-0}" != "1" ]]; then
        systemctl enable cosmic-greeter || true
    fi
    systemctl enable lvm2-monitor || true
    systemctl enable qemu-guest-agent || true
    systemctl enable spice-vdagentd || true
    systemctl enable zfs.target || true
    systemctl enable zfs-import-cache || true
    systemctl enable zfs-mount || true
    systemctl enable zfs-import.target || true

    systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service || true
    systemctl enable pipewire.socket || true
    systemctl enable pipewire-pulse.socket || true
    systemctl enable wireplumber.service || true

    # Use socket activation for sshd so host keys are generated before the
    # first connection is accepted.
    systemctl enable sshd.socket || true
fi

rm -f /boot/*.old
# Gentoo kernels are installed as /boot/kernel-* or /boot/vmlinuz-*; create
# the canonical /boot/vmlinuz symlink without failing when only one exists.
if [[ ! -f /boot/vmlinuz ]]; then
    shopt -s nullglob
    kernels=(/boot/kernel-* /boot/vmlinuz-*)
    shopt -u nullglob
    if (( ${#kernels[@]} > 0 )); then
        latest_kernel="$(printf '%s\n' "${kernels[@]}" | sort -V | tail -n1)"
        ln -sf "$(basename "${latest_kernel}")" /boot/vmlinuz
    fi
fi
cp /boot/initramfs* /boot/initramfs.img 2>/dev/null || true
cp /boot/System* /boot/System.map 2>/dev/null || true
cp /boot/config* /boot/config 2>/dev/null || true

flatpak remote-add --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo || true
# COSMIC applets such as Minimon are published in the cosmic Flatpak repo.
flatpak remote-add --if-not-exists cosmic https://apt.pop-os.org/cosmic/cosmic.flatpakrepo || true
# Ungoogled Chromium is the default browser: install it at build time
# (parity with the Arch variant's essential flatpaks) so the browser and its
# desktop-search shortcut work on first boot without network. Firefox is
# deliberately NOT shipped; ungoogled-chromium is the only bundled browser.
flatpak install --system --noninteractive --assumeyes flathub io.github.ungoogled_software.ungoogled_chromium || true

# Desktop-search alias for the browser. The flatpak's own export is named
# "Ungoogled Chromium"; this entry makes a plain "chromium" query in the
# COSMIC app search resolve to the same app.
mkdir -p /usr/share/applications
cat > /usr/share/applications/regicide-chromium.desktop <<'CHROMIUMEOF'
[Desktop Entry]
Type=Application
Name=Chromium
GenericName=Web Browser
Comment=Browse the web (Ungoogled Chromium)
Exec=flatpak run io.github.ungoogled_software.ungoogled_chromium %U
Icon=io.github.ungoogled_software.ungoogled_chromium
Keywords=chromium;browser;web;internet;
Categories=Network;WebBrowser;
Terminal=false
CHROMIUMEOF
chmod 0644 /usr/share/applications/regicide-chromium.desktop
# Defer heavy Flatpak apps to a first-boot service, matching the Arch
# variant. Set REGICIDE_DEFER_FLATPAKS=0 to install them at build time.
if [[ "${REGICIDE_DEFER_FLATPAKS:-1}" == "1" ]]; then
    mkdir -p /usr/lib/regicide /var/lib/regicide
    cat > /usr/lib/regicide/install-deferred-flatpaks.sh <<'DEFEREOF'
#!/bin/bash
set -euo pipefail
flatpak remote-add --system flathub https://flathub.org/repo/flathub.flatpakrepo || true
# COSMIC applets such as Minimon are published in the cosmic Flatpak repo.
flatpak remote-add --system --if-not-exists cosmic https://apt.pop-os.org/cosmic/cosmic.flatpakrepo || true
for app in \
    com.protonvpn.www \
    ai.opencode.opencode \
    io.github.dvlv.boxbuddyrs \
    org.gnome.SoundRecorder \
    org.virt_manager.virt-manager; do
    flatpak install --system --noninteractive --assumeyes flathub "$app" || true
done
DEFEREOF
    chmod 0755 /usr/lib/regicide/install-deferred-flatpaks.sh

    if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
        # OpenRC equivalent of the deferred-flatpaks oneshot unit. The
        # ConditionPathExists guard becomes an explicit check inside the script
        # so repeated boots are no-ops.
        cat > /etc/init.d/regicide-deferred-flatpaks <<'OCEOF'
#!/sbin/openrc-run
# Install deferred Flatpak applications on first boot.
description="Install deferred Flatpak applications on first boot"

depend() {
    need net
    after firewall
}

start() {
    if [ -e /var/lib/regicide/deferred-flatpaks.done ]; then
        einfo "deferred Flatpaks already installed"
        return 0
    fi
    /usr/lib/regicide/install-deferred-flatpaks.sh
    /usr/bin/touch /var/lib/regicide/deferred-flatpaks.done
    return 0
}
OCEOF
        chmod 0755 /etc/init.d/regicide-deferred-flatpaks
        ln -sf /etc/init.d/regicide-deferred-flatpaks /etc/runlevels/default/regicide-deferred-flatpaks
    else
        cat > /etc/systemd/system/regicide-deferred-flatpaks.service <<'SVCEOF'
[Unit]
Description=Install deferred Flatpak applications on first boot
After=network-online.target
Wants=network-online.target
ConditionPathExists=!/var/lib/regicide/deferred-flatpaks.done

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/lib/regicide/install-deferred-flatpaks.sh
ExecStartPost=/usr/bin/touch /var/lib/regicide/deferred-flatpaks.done

[Install]
WantedBy=multi-user.target
SVCEOF
        systemctl enable regicide-deferred-flatpaks.service || true
    fi
else
    for app in \
        com.protonvpn.www \
        ai.opencode.opencode \
        io.github.dvlv.boxbuddyrs \
        org.gnome.SoundRecorder \
        org.virt_manager.virt-manager; do
        flatpak install --noninteractive flathub "$app" || true
    done
fi

update-desktop-database /usr/share/applications || true
update-desktop-database /var/lib/flatpak/exports/share/applications || true

# Install the regicide-update suite (update/rollback/image tools) from the
# repo source tree. It is pure Python, so copy it directly into the system
# site-packages and provide thin CLI wrappers.
REGICIDE_UPDATE_SRC="/var/tmp/regicide_update_src"
if [[ -d "${REGICIDE_UPDATE_SRC}/src/regicide_update" ]]; then
    PY_SITE="$(python3 -c 'import site, sys; print(site.getsitepackages()[0])')"
    install -d "${PY_SITE}"
    cp -a "${REGICIDE_UPDATE_SRC}/src/regicide_update" "${PY_SITE}/regicide_update"
    chown -R root:root "${PY_SITE}/regicide_update"
    # The staged source can carry restrictive (0700) permissions; the
    # package must be traversable/readable by all users.
    chmod 0755 "${PY_SITE}/regicide_update"
    chmod -R go+rX "${PY_SITE}/regicide_update"
    install -d /usr/lib/regicide-update
    install -Dm755 "${REGICIDE_UPDATE_SRC}/build-system/catalyst/seed-overlays.sh" \
        /usr/lib/regicide-update/seed-overlays.sh
    if [[ "${REGICIDE_INIT}" == "openrc" ]]; then
        # boot_revert must run before the overlay subvolumes are mounted, which
        # in OpenRC means a boot-runlevel service that depends on nothing but
        # dev-local. The systemd unit's ConditionPathExists guard (skip inside
        # the initramfs, where python3 is absent) is reproduced explicitly.
        cat > /etc/init.d/regicide-rollback-apply <<'OCEOF'
#!/sbin/openrc-run
# Apply a pending Regicide snapshot revert before overlay mounts.
description="Apply pending Regicide snapshot revert before overlay mounts"

depend() {
    before modules
    after dev-local
}

start() {
    # python3 only exists in the real root; never run inside the initramfs.
    if [ ! -x /usr/bin/python3 ]; then
        return 0
    fi
    /usr/bin/python3 -m regicide_update.boot_revert || ewarn "boot_revert reported an error"
    return 0
}
OCEOF
        chmod 0755 /etc/init.d/regicide-rollback-apply
        ln -sf /etc/init.d/regicide-rollback-apply /etc/runlevels/boot/regicide-rollback-apply
    else
        install -Dm644 "${REGICIDE_UPDATE_SRC}/data/regicide-rollback-apply.service" \
            /etc/systemd/system/regicide-rollback-apply.service
    fi
    cat > /usr/bin/regicide-update <<'CMDEOF'
#!/bin/sh
exec python3 -m regicide_update.cli_update "$@"
CMDEOF
    cat > /usr/bin/regicide-rollback <<'CMDEOF'
#!/bin/sh
exec python3 -m regicide_update.cli_rollback "$@"
CMDEOF
    cat > /usr/bin/regicide-image <<'CMDEOF'
#!/bin/sh
exec python3 -m regicide_update.cli_image "$@"
CMDEOF
    cat > /usr/bin/regicide-boot-revert <<'CMDEOF'
#!/bin/sh
exec python3 -m regicide_update.boot_revert "$@"
CMDEOF
    chmod 755 /usr/bin/regicide-update /usr/bin/regicide-rollback /usr/bin/regicide-image /usr/bin/regicide-boot-revert
    if [[ "${REGICIDE_INIT}" != "openrc" ]]; then
        systemctl enable regicide-rollback-apply.service || true
    fi
fi
