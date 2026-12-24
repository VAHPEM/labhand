#!/bin/bash
# Runs inside the new Kali machine at its first boot, as root, from the seed ISO (lab_setup.py kali).
# Needs the Internet (NAT network). Can be run again: every step checks or overwrites.
# Result: a user for labhand (key only), the tools labhand's docs name, a fixed address on `lab`,
# no gateway, no DNS. Log: /var/log/lab-setup.log; last line "SETUP OK" or "SETUP FAILED ...".
set -uo pipefail
SEED=$(cd "$(dirname "$0")" && pwd)
. "$SEED/config"            # LAB_USER, LAB_ADDRESS (with /24), LAB_HASH (crypt hash of the console password)
exec >>/var/log/lab-setup.log 2>&1
failed=""
step() { echo "== $(date +%T) $1"; shift; "$@" || { echo "!! failed: $*"; failed="$failed $1"; }; }
retry() { for n in 1 2 3; do "$@" && return 0; sleep 5; done; return 1; }
as_user() { runuser -u "$LAB_USER" -- env HOME="/home/$LAB_USER" "$@"; }

user() {
    id "$LAB_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$LAB_USER"
    printf '%s:%s\n' "$LAB_USER" "$LAB_HASH" | chpasswd -e
    install -d -o "$LAB_USER" -g "$LAB_USER" -m 0700 "/home/$LAB_USER/.ssh"
    install -o "$LAB_USER" -g "$LAB_USER" -m 0600 "$SEED/authorized_keys" "/home/$LAB_USER/.ssh/authorized_keys"
    install -d -o "$LAB_USER" -g "$LAB_USER" "/home/$LAB_USER/samples"
    # a free-action lab: the user may do anything here (and labhand needs `sudo -n systemctl poweroff`)
    echo "$LAB_USER ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/labhand
    chmod 0440 /etc/sudoers.d/labhand && visudo -cf /etc/sudoers.d/labhand
}
ssh_server() {
    # the image's own account has a public password: no password may log in over the network
    printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' \
        > /etc/ssh/sshd_config.d/10-labhand.conf
    passwd -l kali
    ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1 || ssh-keygen -A
    systemctl enable ssh && systemctl restart ssh
}
packages() {
    export DEBIAN_FRONTEND=noninteractive
    # Kali's CDN instead of the redirector, which can pick a very slow mirror
    sed -i 's|https\?://http.kali.org/kali|https://kali.download/kali|' /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null
    local want=(python3-venv python3-pip python3-dev python3-gi gir1.2-atspi-2.0 at-spi2-core dbus dbus-x11 \
        xvfb xauth xdotool imagemagick gdb strace ltrace binutils file build-essential git unzip \
        radare2 checksec yara ssdeep libfuzzy-dev afl++ qemu-user binwalk upx-ucl ghidra default-jdk-headless)
    retry apt-get -o Acquire::IndexTargets::deb::Contents-deb::DefaultEnabled=false update || return 1
    # several connections at once; apt checks the hash of every file afterwards and gets what is missing
    apt-get -y --print-uris --no-install-recommends install "${want[@]}" | grep -oE "^'[^']+' [^ ]+" | tr -d "'" |
        (cd /var/cache/apt/archives && xargs -r -P 12 -L 1 sh -c 'curl -sfL --retry 3 -o "$1" "$0"')
    retry apt-get -y -o Dpkg::Options::=--force-confold install --no-install-recommends "${want[@]}"
}
analysis_venv() {     # $@: the packages. Resolved by uv, fetched in many ranges, hashes checked
    local home="/home/$LAB_USER" v="/home/$LAB_USER/analysis-venv" t
    [ -x "$v/bin/python3" ] || as_user python3 -m venv "$v"
    [ -x "$v/bin/uv" ] || retry as_user "$v/bin/pip" -q install uv || return 1
    t=$(as_user mktemp -d "$home/wheels.XXXX")
    printf '%s\n' "$@" | as_user tee "$t/req.txt" >/dev/null
    retry as_user "$v/bin/uv" pip compile -q --python "$v/bin/python3" --format pylock.toml "$t/req.txt" -o "$t/pylock.toml" &&
        retry as_user python3 "$SEED/fetch_wheels.py" "$t/pylock.toml" "$t/wheels" &&
        retry as_user "$v/bin/uv" pip install -q --python "$v/bin/python3" --find-links "$t/wheels" -r "$t/req.txt"
    local rc=$?
    rm -rf "$t"
    ln -sf "$v/bin/capa" "$v/bin/vol" /usr/local/bin/
    return $rc
}
capa_rules() {
    local v; v=$(/usr/local/bin/capa --version | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
    cd "/home/$LAB_USER" && { [ -d capa-rules ] || retry as_user git clone -q --depth 1 --branch "v$v" \
        https://github.com/mandiant/capa-rules capa-rules; }
}
pyghidra() {        # from the Ghidra package itself, so that the versions match; linux_ghidra uses python3
    local d; d=$(dirname "$(find -L /usr/share/ghidra /opt -name 'pyghidra-*.whl' 2>/dev/null | head -1)")
    as_user python3 -m pip -q install --user --break-system-packages --no-index -f "$d" pyghidra
}
network() {         # the last step: from the next boot on, a fixed address without gateway and DNS
    rm -f /etc/NetworkManager/system-connections/*
    cat > /etc/NetworkManager/system-connections/lab.nmconnection <<NM
[connection]
id=lab
type=ethernet
autoconnect=true

[ipv4]
method=manual
address1=$LAB_ADDRESS
never-default=true

[ipv6]
method=disabled
NM
    chmod 0600 /etc/NetworkManager/system-connections/lab.nmconnection
    printf '[main]\nno-auto-default=*\ndns=none\n' > /etc/NetworkManager/conf.d/10-lab.conf
    systemctl reload NetworkManager             # so that it does not write the NAT network's DNS server again
    : > /etc/resolv.conf
}

step user user
step ssh ssh_server
step packages packages
step venv analysis_venv flare-capa volatility3 pefile py-tlsh pyelftools capstone unicorn keystone-engine \
    pwntools z3-solver frida-tools
step angr analysis_venv flare-capa volatility3 angr      # apart: it is the one most likely to lack a wheel
step capa-rules capa_rules
step pyghidra pyghidra
systemctl disable --now apt-daily.timer apt-daily-upgrade.timer 2>/dev/null
apt-get clean
[ -z "$failed" ] && step network network
if [ -z "$failed" ]; then echo "SETUP OK"; else echo "SETUP FAILED:$failed"; fi
