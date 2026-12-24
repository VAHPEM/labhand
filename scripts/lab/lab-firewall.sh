#!/bin/bash
# The host side of the lab's isolation. The human runs it once, with sudo:
#
#   sudo scripts/lab/lab-firewall.sh install    write the rules and a systemd unit, load them now
#   sudo scripts/lab/lab-firewall.sh status     show the rules and what they have dropped so far
#   sudo scripts/lab/lab-firewall.sh remove     take all of it away again
#        scripts/lab/lab-firewall.sh print      show the rules only (no sudo)
#
# What it adds to the rest: lab-guest-filter.xml (libvirt) already stops nearly everything, but it
# keeps no connection state. These rules do: a lab machine can answer the host and start nothing.
#
# It writes exactly two files:
#   /etc/lab-guests.nft                        the rules, one nftables table of its own ("inet labhand")
#   /etc/systemd/system/labhand-nft.service    loads the table at boot, before a machine can start
# ufw, libvirt's and Docker's rules and /etc/nftables.conf are not touched.
set -euo pipefail

RULES=${LAB_RULES:-/etc/lab-guests.nft}
UNIT=${LAB_UNIT:-/etc/systemd/system/labhand-nft.service}

rules() { cat <<'NFT'
#!/usr/sbin/nft -f
# Drops what lab machines start. Written by scripts/lab/lab-firewall.sh.
table inet labhand
delete table inet labhand
table inet labhand {
    chain guests {
        # before ufw's, libvirt's and Docker's own rules
        type filter hook prerouting priority mangle; policy accept;
        iifname "virbr-lab"  jump lab
        iifname "virbr-inst" jump install
    }
    # network `lab`: machines that may run hostile files
    chain lab {
        ct state established accept                 # answers to what the host opened (SSH)
        # lab machines see each other. Seen here only if br_netfilter is loaded; `unicast` is
        # never an address of this host.
        ip saddr 10.77.0.0/24 ip daddr 10.77.0.0/24 fib daddr type unicast accept
        counter drop                                # all else: this host, home network, Internet, IPv6
    }
    # network `labhand-install`: a clean machine that fetches updates (docs/LAB-ISOLATION.md, 4)
    chain install {
        ct state established accept
        fib daddr type { local, broadcast } udp dport 67 accept
        fib daddr type local meta l4proto { tcp, udp } th dport 53 accept
        fib daddr type local counter drop
        meta nfproto ipv6 counter drop
        ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16, 224.0.0.0/3 } counter drop
    }
}
NFT
}

unit() { cat <<UNITEND
[Unit]
Description=Lab machines may not start connections
DefaultDependencies=no
Wants=network-pre.target
Before=network-pre.target libvirtd.service libvirtd.socket virtqemud.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $RULES

[Install]
WantedBy=multi-user.target
UNITEND
}

need_root() { [ "$(id -u)" = 0 ] || { echo "run this with sudo" >&2; exit 1; }; }

case "${1:-}" in
print)  rules ;;
install)
    need_root
    tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
    rules > "$tmp"
    nft -c -f "$tmp"                                # a syntax error stops here, nothing changed yet
    install -o root -g root -m 0644 "$tmp" "$RULES"
    unit > "$UNIT"; chmod 0644 "$UNIT"
    systemctl daemon-reload
    systemctl enable labhand-nft.service
    systemctl restart labhand-nft.service           # restart: also loads changed rules
    nft list table inet labhand
    echo "OK: a lab machine can no longer start a connection to this host, the home network or the Internet." ;;
status)
    need_root
    systemctl is-enabled labhand-nft.service || true
    nft list table inet labhand ;;
remove)
    need_root
    systemctl disable --now labhand-nft.service || true
    nft delete table inet labhand 2>/dev/null || true
    rm -f "$RULES" "$UNIT"
    systemctl daemon-reload
    echo "removed" ;;
*)  sed -n '2,8p' "$0"; exit 2 ;;
esac
