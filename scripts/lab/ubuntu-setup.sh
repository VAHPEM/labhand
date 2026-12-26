#!/bin/bash
# Runs inside the new Ubuntu machine at its first boot, as root, from the seed ISO (lab_setup.py ubuntu).
# Needs the Internet (NAT network). Can be run again: every step checks or overwrites.
# Result: a GNOME Shell Wayland session that logs in by itself, test applications, compilers, the sources of
# two other projects (not built), a fixed address on `lab`, no gateway, no DNS.
# Log: /var/log/lab-setup.log; last line "SETUP OK" or "SETUP FAILED ...".
set -uo pipefail
SEED=$(cd "$(dirname "$0")" && pwd)
. "$SEED/config"            # LAB_USER, LAB_ADDRESS (with /24), LAB_HASH (crypt hash of the console password)
exec >>/var/log/lab-setup.log 2>&1
failed=""
. "$SEED/lab-common.sh"
export DEBIAN_FRONTEND=noninteractive
H="/home/$LAB_USER"

RUST=1.95.0                 # computer-use-linux needs 1.95, Ubuntu 26.04 has 1.93
ELECTRON=45.8.2
ELECTRON_SHA=fac4e412c83c71d4fe78c098aba46486db84e76e7511bce28dfe914ee2c737a3
DESKWRIGHT="https://github.com/tristanmuzzu/deskwright c34e3c216006d8cdac75e46da026fdecb43d4a11 v0.2.0b1 Apache-2.0"
CUL="https://github.com/agent-sh/computer-use-linux ddfc02a4028f3c5fdf79bec2e3272bb9a3b44abc v0.7.77 MIT"

online() {          # the cloud image waits for cloud-init to configure the network; there is none here
    touch /etc/cloud/cloud-init.disabled
    printf 'network:\n  version: 2\n  ethernets:\n    nat:\n      match: {name: "en*"}\n      renderer: networkd\n      dhcp4: true\n' \
        > /etc/netplan/90-setup.yaml
    chmod 0600 /etc/netplan/90-setup.yaml
    netplan apply
    for n in $(seq 60); do getent hosts archive.ubuntu.com && return 0; sleep 1; done
    return 1
}
grow_disk() {
    local part disk; part=$(findmnt -no SOURCE /); disk=/dev/$(lsblk -no PKNAME "$part")
    growpart "$disk" "$(cat "/sys/class/block/${part##*/}/partition")" || [ $? = 1 ]    # 1: has its full size already
    resize2fs "$part"
}
ssh_server() {      # a service like on Kali: the socket would keep port 22 when isolation_check.py stops ssh
    systemctl disable --now ssh.socket
    key_only_ssh
}
packages() {
    retry apt-get update || return 1
    local want=(linux-generic ubuntu-desktop-minimal ubuntu-session network-manager gnome-keyring libpam-gnome-keyring \
        gnome-text-editor gnome-calculator ptyxis loupe xdg-desktop-portal-gnome xdg-utils gsettings-ubuntu-schemas \
        yaru-theme-gnome-shell yaru-theme-gtk yaru-theme-icon ubuntu-wallpapers ibus ibus-gtk ibus-unikey \
        fonts-ubuntu fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji locales snapd \
        pipewire pipewire-pulse pipewire-bin wireplumber gstreamer1.0-pipewire gstreamer1.0-plugins-good gir1.2-gstreamer-1.0 \
        python3-gi python3-gi-cairo gir1.2-atspi-2.0 gir1.2-gtk-4.0 gir1.2-adw-1 at-spi2-core python3-pil python3-pyqt6 qt6-wayland \
        python3-dev python3-venv python3-pip pipx python3-dbus python3-pytest libinput-tools evtest wl-clipboard tesseract-ocr \
        build-essential pkg-config rustup git curl unzip jq strace libssl-dev libclang-dev libpipewire-0.3-dev \
        libwayland-dev libxkbcommon-dev libei-dev libdbus-1-dev libcairo2-dev libgirepository-2.0-dev)
    local fast=/etc/dpkg/dpkg.cfg.d/lab-setup       # no sync after each file: a machine that fails here is built again
    echo force-unsafe-io > $fast
    install_packages "${want[@]}"; local rc=$?
    rm -f $fast; sync
    return $rc
}
session() {         # logs in by itself, never locks or sleeps, accessibility on
    locale-gen en_US.UTF-8 && update-locale LANG=en_US.UTF-8
    hostnamectl set-hostname ubuntu
    grep -q '^127.0.1.1' /etc/hosts || echo '127.0.1.1 ubuntu' >> /etc/hosts
    printf '[daemon]\nAutomaticLoginEnable=true\nAutomaticLogin=%s\n' "$LAB_USER" > /etc/gdm3/custom.conf
    mkdir -p /var/lib/AccountsService/users /etc/dconf/profile /etc/dconf/db/local.d
    printf '[User]\nSession=ubuntu\nSystemAccount=false\n' > "/var/lib/AccountsService/users/$LAB_USER"
    grep -qs '^system-db:local' /etc/dconf/profile/user || printf 'user-db:user\nsystem-db:local\n' > /etc/dconf/profile/user
    cat > /etc/dconf/db/local.d/00-lab <<'DCONF'
[org/gnome/desktop/interface]
toolkit-accessibility=true
[org/gnome/desktop/session]
idle-delay=uint32 0
[org/gnome/desktop/screensaver]
lock-enabled=false
ubuntu-lock-on-suspend=false
[org/gnome/desktop/lockdown]
disable-lock-screen=true
[org/gnome/settings-daemon/plugins/power]
sleep-inactive-ac-type='nothing'
idle-dim=false
[org/gnome/shell]
welcome-dialog-last-shown-version='999'
[com/ubuntu/update-notifier]
no-show-notifications=true
DCONF
    dconf update
    printf 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1\n' > /etc/environment.d/90-lab.conf
    as_user mkdir -p "$H/.config"
    as_user touch "$H/.config/gnome-initial-setup-done"
    systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
    systemctl set-default graphical.target
}
no_updates() {
    printf 'APT::Periodic::Update-Package-Lists "0";\nAPT::Periodic::Unattended-Upgrade "0";\n' > /etc/apt/apt.conf.d/99-lab
    systemctl disable --now apt-daily.timer apt-daily-upgrade.timer
    systemctl mask unattended-upgrades.service motd-news.timer fwupd-refresh.timer ua-timer.timer \
        update-notifier-download.timer update-notifier-motd.timer apport.service
    local f
    for f in update-notifier ubuntu-report-on-upgrade; do
        f=/etc/xdg/autostart/$f.desktop
        [ ! -f "$f" ] || grep -q '^Hidden=true' "$f" || sed -i '/^\[Desktop Entry\]/a Hidden=true' "$f"
    done
}
chromium() {        # Ubuntu ships Chromium as a snap only
    snap wait system seed.loaded
    snap list chromium >/dev/null 2>&1 || retry snap install chromium && snap refresh --hold
}
electron() {
    local z=/var/tmp/electron.zip
    [ -x /opt/electron/electron ] && return 0
    retry curl -sfL --retry 3 -o $z "https://github.com/electron/electron/releases/download/v$ELECTRON/electron-v$ELECTRON-linux-x64.zip" &&
        echo "$ELECTRON_SHA  $z" | sha256sum -c && mkdir -p /opt/electron && unzip -qo $z -d /opt/electron || return 1
    chown -R root:root /opt/electron && chmod -R u+rwX,go+rX /opt/electron && chmod 4755 /opt/electron/chrome-sandbox
    rm -f $z
}
apps() {            # in the home directory: the Chromium snap may not read /opt
    rm -rf "$H/lab-apps" && cp -r "$SEED/ubuntu-apps" "$H/lab-apps" && chmod -R u+rwX "$H/lab-apps"
    install -m 0755 "$SEED/ubuntu-apps/lab-app" /usr/local/bin/lab-app
    chown -R "$LAB_USER:$LAB_USER" "$H/lab-apps"
}
source_of() {       # $1: directory; then the URL, commit, tag and licence
    local d="$H/third-party/$1"
    [ -d "$d/.git" ] || retry as_user git clone -q "$2" "$d" || return 1
    as_user git -C "$d" -c advice.detachedHead=false checkout -q "$3" && [ "$(as_user git -C "$d" rev-parse HEAD)" = "$3" ] &&
        echo "$1 $2 commit $3 ($4) licence $5" >> "$H/third-party/SOURCES.txt"
}
sources() {         # fetched, not built and not started: cargo fetch and wheels run no code of the projects
    as_user mkdir -p "$H/third-party" && rm -f "$H/third-party/SOURCES.txt"
    # shellcheck disable=SC2086
    source_of deskwright $DESKWRIGHT && source_of computer-use-linux $CUL || return 1
    chown "$LAB_USER:$LAB_USER" "$H/third-party/SOURCES.txt"
    retry as_user python3 -m pip -q download --only-binary :all: -d "$H/third-party/wheels" 'setuptools>=77' wheel Pillow || return 1
    retry as_user rustup toolchain install "$RUST" --profile minimal -c rustfmt -c clippy && as_user rustup default "$RUST" &&
        retry as_user cargo fetch -q --locked --manifest-path "$H/third-party/computer-use-linux/Cargo.toml"
}
lab_network() {     # NetworkManager takes the card over at the next boot, as on an Ubuntu desktop
    rm -f /etc/netplan/*.yaml
    printf 'network:\n  version: 2\n  renderer: NetworkManager\n' > /etc/netplan/01-network-manager-all.yaml
    chmod 0600 /etc/netplan/01-network-manager-all.yaml
    systemctl disable systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service
    network
}

step online online
step user user
step ssh ssh_server
step disk grow_disk
step packages packages
step session session
step updates no_updates
step apps apps
chromium & c=$!
electron & e=$!
sources & s=$!
step chromium wait $c
step electron wait $e
step sources wait $s
apt-get clean
[ -z "$failed" ] && step network lab_network
if [ -z "$failed" ]; then echo "SETUP OK"; else echo "SETUP FAILED:$failed"; fi
