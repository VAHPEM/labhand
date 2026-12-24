#!/bin/bash
# Tests the rules of lab-firewall.sh without sudo and without touching this machine's network:
# in throw-away network namespaces with a bridge of the same name, two lab machines, one LAN machine.
# Prints one line per path and "PASS" / "FAIL". Needs unprivileged user namespaces.
set -u
here=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" != inside ]; then exec unshare -Urnmpf --mount-proc bash "$here/test-firewall.sh" inside; fi

mount -t tmpfs none /run; mkdir /run/netns
ip link set lo up
ip link add virbr-lab type bridge; ip addr add 10.77.0.1/24 dev virbr-lab; ip link set virbr-lab up
node() {    # name, address, bridge ("" = a plain LAN link)
    ip netns add "$1"; ip link add "v$1" type veth peer name eth0 netns "$1"
    [ -n "$3" ] && ip link set "v$1" master "$3"
    ip link set "v$1" up
    ip -n "$1" addr add "$2/24" dev eth0; ip -n "$1" link set eth0 up; ip -n "$1" link set lo up
}
node g1 10.77.0.10 virbr-lab; node g2 10.77.0.11 virbr-lab; node lan 192.0.2.2 ""
ip addr add 192.0.2.1/24 dev vlan
ip -n g1 route add default via 10.77.0.1; ip -n lan route add default via 192.0.2.1
echo 1 > /proc/sys/net/ipv4/ip_forward      # worse than the real lab: the host would forward
serve() { ip netns exec "$1" python3 -m http.server "$2" >/dev/null 2>&1 & }
python3 -m http.server 8000 >/dev/null 2>&1 &
serve g1 22; serve g2 22; serve lan 80
sleep 1.5
bad=0; n=0
t() { n=$((n + 1)); probe "$@" > "/run/out.$(printf %02d $n)" & jobs="$jobs $!"; }    # all at once; all() collects
probe() {   # wanted, label, namespace ("" = host), address, port [, source port]
    local run=(); [ -n "$3" ] && run=(ip netns exec "$3")
    if "${run[@]}" python3 -c '
import socket, sys
s = socket.socket(); s.settimeout(1.5); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
if len(sys.argv) > 3: s.bind(("", int(sys.argv[3])))
s.connect((sys.argv[1], int(sys.argv[2])))' "${@:4}" 2>/dev/null; then got=open; else got=blocked; fi
    [ "$got" = "$1" ] && r=ok || { r=WRONG; }
    printf '%-6s %-34s %s\n' "$r" "$2" "$got"
}
all() {
    jobs=""; rm -f /run/out.*
    paths "$1"; wait $jobs                  # only the probes: the test servers keep running
    cat /run/out.*; ! grep -q ^WRONG /run/out.* || bad=1
}
paths() {   # wanted for what a lab machine starts
    t "$1" "lab machine -> host" g1 10.77.0.1 8000
    t "$1" "lab machine, from port 23 -> host" g1 10.77.0.1 8000 23
    t "$1" "lab machine -> host's LAN address" g1 192.0.2.1 8000
    t "$1" "lab machine -> LAN machine" g1 192.0.2.2 80
    t open "lab machine -> lab machine" g1 10.77.0.11 22
    t open "host -> lab machine, SSH port" "" 10.77.0.10 22
}
echo "without the rules:"; all open
"$here/lab-firewall.sh" print > /run/r.nft && nft -f /run/r.nft && nft -f /run/r.nft || bad=1   # twice: loading again must work
echo "with the rules:"; all blocked
nft list chain inet labhand lab | grep counter
[ $bad = 0 ] && echo PASS || echo FAIL
exit $bad
