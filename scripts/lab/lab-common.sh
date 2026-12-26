# Shell functions of the Linux machines' first boot, sourced by kali-setup.sh and ubuntu-setup.sh (as root).
# The caller has set SEED, LAB_USER, LAB_ADDRESS (with /24), LAB_HASH and failed="".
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
key_only_ssh() {
    printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' \
        > /etc/ssh/sshd_config.d/10-labhand.conf
    ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1 || ssh-keygen -A
    systemctl enable ssh && systemctl restart ssh
}
install_packages() {
    # several connections at once; apt checks the hash of every file afterwards and gets what is missing
    apt-get -y --print-uris --no-install-recommends install "$@" | grep -oE "^'[^']+' [^ ]+" | tr -d "'" |
        (cd /var/cache/apt/archives && xargs -r -P 12 -L 1 sh -c 'curl -sfL --retry 3 -o "$1" "$0"')
    retry apt-get -y -o Dpkg::Options::=--force-confold install --no-install-recommends "$@"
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
