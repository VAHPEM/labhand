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
. "$SEED/lab-common.sh"

ssh_server() {
    passwd -l kali              # the image's own account has a public password
    key_only_ssh
}
packages() {
    export DEBIAN_FRONTEND=noninteractive
    # Kali's CDN instead of the redirector, which can pick a very slow mirror
    sed -i 's|https\?://http.kali.org/kali|https://kali.download/kali|' /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null
    local want=(python3-venv python3-pip python3-dev python3-gi gir1.2-atspi-2.0 at-spi2-core dbus dbus-x11 \
        xvfb xauth xdotool imagemagick gdb strace ltrace binutils file build-essential git unzip \
        radare2 checksec yara ssdeep libfuzzy-dev afl++ qemu-user binwalk upx-ucl ghidra default-jdk-headless)
    retry apt-get -o Acquire::IndexTargets::deb::Contents-deb::DefaultEnabled=false update || return 1
    install_packages "${want[@]}"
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
