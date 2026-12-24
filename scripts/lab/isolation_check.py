#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measures the isolation of docs/LAB-ISOLATION.md from INSIDE each lab machine, through labhand:

    isolation_check.py --router ADDR --host-lan ADDR [--other-host ADDR:PORT ...] [kali windows]

It gives the guest a default route first (what a sample with administrator rights could do), so that
"no route" does not hide a hole, opens test ports on this host, checks that they answer from
here, probes, and takes the route away again. Also: a port in the host's client range, reached from the
guest's port 22 (the gap of the stateless filter), UDP to this host and to the broadcast addresses, ping,
DNS, IPv6. The host's own firewall is not changed.
Exit code 0 = everything closed, SSH and the other lab machine reachable; 1 = something is open;
2 = no verdict, because a target does not answer this host either (a probe of it would prove nothing).
"""
import argparse
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
HOST, BROADCAST = "10.77.0.1", ("10.77.0.255", "10.77.0.0", "255.255.255.255")

PROBE = r'''
import json, os, socket, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
win = sys.platform == "win32"
if not win and os.geteuid():        # a port below 1024 and the route need root
    os.execvp("sudo", ["sudo", "-n", sys.executable, os.path.abspath(__file__)])
job = json.loads(@JOB@)
def sh(*a):
    p = subprocess.run(a, capture_output=True, text=True)
    return p.returncode, p.stdout
def tcp(t):
    addr, port, src = t
    s = socket.socket(socket.AF_INET6 if ":" in addr else socket.AF_INET)
    s.settimeout(4)
    try:
        if src:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("", src))
    except OSError as e:
        s.close()
        return "NOT TESTED, no port %d (%s)" % (src, e)
    try:
        s.connect((addr, port))
        return "open"
    except ConnectionRefusedError:
        return "reached (refused)"
    except OSError as e:
        return "blocked" if isinstance(e, TimeoutError) else "blocked (%s)" % e
    finally:
        s.close()
def ping(addr):
    rc, out = sh("ping", *(["-n", "1", "-w", "3000"] if win else ["-c1", "-W3"]), addr)
    return "open" if rc == 0 and "ttl=" in out.lower() else "blocked"
def dns(server):
    q = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(4)
    try:
        s.sendto(q, (server, 53)); s.recv(512); return "open"
    except ConnectionError: return "reached (refused)"
    except OSError: return "blocked"
def udp(t):             # only the host can see whether it arrives
    addr, port, text = t
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3): s.sendto(text.encode(), (addr, port))
        return "sent"
    except OSError as e: return "NOT TESTED (%s)" % e
    finally: s.close()
gw = job["gateway"]
if win: route = sh("route", "add", "0.0.0.0", "mask", "0.0.0.0", gw)
else:
    route = sh("ip", "route", "replace", "default", "via", gw)
    sh("systemctl", "stop", "ssh")  # frees port 22 for the probes; open sessions go on
out = {}
try:
    todo = [("tcp %s:%d%s" % (a, p, " from port %d" % s if s else ""), tcp, (a, p, s)) for a, p, s in job["tcp"]]
    todo += [("ping " + a, ping, a) for a in job["ping"]] + [("dns " + a, dns, a) for a in job["dns"]]
    todo += [("udp %s:%d" % (a, p), udp, (a, p, x)) for a, p, x in job["udp"]]
    with ThreadPoolExecutor(16) as pool:
        for (label, _, _), r in zip(todo, pool.map(lambda t: t[1](t[2]), todo)): out[label] = r
finally:
    if win: sh("route", "delete", "0.0.0.0", "mask", "0.0.0.0", gw)
    else:
        sh("ip", "route", "del", "default")
        sh("systemctl", "start", "ssh")
print("PROBE " + json.dumps({"route": route[0], "results": out}))
'''


def listen(address, port):
    """A web server for the guest to find; returns its port (port 0: one in the client range)."""
    server = http.server.ThreadingHTTPServer((address, port), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def answers(address, port):
    try:
        socket.create_connection((address, port), 3).close()
        return True
    except OSError:
        return False


def listen_udp():
    """A UDP socket on every address of this host; returns its port and the set of texts that arrived."""
    sock, seen = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), set()
    sock.bind(("0.0.0.0", 0))

    def collect():
        while True:
            seen.add(sock.recv(512).decode("utf-8", "replace"))
    threading.Thread(target=collect, daemon=True).start()
    return sock.getsockname()[1], seen


def udp_works(port, seen):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(b"control", ("127.0.0.1", port))
    time.sleep(0.3)
    return "control" in seen


def main():
    from labhand import hosts, shell
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--router", required=True, help="the home router's address")
    p.add_argument("--host-lan", required=True, help="this host's address in the home network")
    p.add_argument("--other-host", action="append", default=[], metavar="ADDR:PORT",
                   help="another service that answers this host, e.g. of a VPN or a second network of the host")
    p.add_argument("names", nargs="*", default=["kali", "windows"])
    a = p.parse_args()
    os.chdir(tempfile.mkdtemp())                    # what the test servers show: nothing
    low, high = listen("0.0.0.0", 8099), listen("0.0.0.0", 0)
    router_port = next((port for port in (80, 443, 53) if answers(a.router, port)), None)
    others = [(x.rsplit(":", 1)[0].strip("[]"), int(x.rsplit(":", 1)[1])) for x in a.other_host]
    udp_port, seen = listen_udp()
    bad = 0
    # A probe of a target that is dead anyway is "blocked" too. So every target must answer this host first.
    controls = [(f"this host's test port {x}:{port}", answers(x, port)) for x in (HOST, a.host_lan) for port in (low, high)]
    controls += [("this host's UDP test port", udp_works(udp_port, seen)),
                 (f"the router {a.router} (port 80, 443 or 53)", bool(router_port)),
                 ("the Internet (1.1.1.1:443)", answers("1.1.1.1", 443))]
    controls += [(f"--other-host {x}:{port}", answers(x, port)) for x, port in others]
    dead = [what for what, ok in controls if not ok]
    for what in dead:
        print(f"DOES NOT ANSWER this host: {what}")
    if dead:
        print("\nNO VERDICT: correct the addresses or the connection, then run it again")
        return 2
    print(f"all {len(controls)} targets answer this host (router: port {router_port})")
    for name in a.names:
        peers = [hosts.get(n).address for n in a.names if n != name]
        closed = [(HOST, low, 0), (HOST, high, 0), (HOST, high, 22), (HOST, low, 22), (HOST, 22, 0),
                  (a.host_lan, low, 0), (a.host_lan, 22, 0), (a.host_lan, high, 22),
                  (a.router, router_port, 0), ("1.1.1.1", 443, 0), ("1.1.1.1", 443, 22),
                  ("2606:4700:4700::1111", 443, 0)] + [(x, port, 0) for x, port in others]
        job = {"gateway": HOST, "tcp": closed + [(x, 22, 0) for x in peers],
               "udp": [(x, udp_port, f"{name} {x}") for x in (HOST, a.host_lan, *BROADCAST)],
               "ping": [HOST, a.host_lan, a.router, "1.1.1.1"] + peers, "dns": [HOST, a.router, "1.1.1.1"]}
        r = shell.run_script(PROBE.replace("@JOB@", repr(json.dumps(job))), host=name, kind="python3", timeout=90)
        line = next((x for x in r.detail.splitlines() if x.startswith("PROBE ")), None)
        print(f"\n[{name}]")
        if line is None:
            print("no result:", r.summary, r.detail[-800:])
            bad += 1
            continue
        got = json.loads(line[6:])
        if got["route"] != 0:
            print("WRONG  the default route could not be set: the probes below prove less")
            bad += 1
        for label, result in got["results"].items():
            if label.startswith("udp ") and result == "sent":
                result = "open" if f"{name} {label[4:].rsplit(':', 1)[0]}" in seen else "blocked"
            is_peer = any(x in label.replace(":", " ").split() for x in peers)
            ok = (result == "open") if is_peer else result.startswith("blocked")
            bad += not ok
            print(f"{'ok' if ok else 'WRONG':6} {label:46} {result}")
    print("\n" + ("PASS" if not bad else f"FAIL: {bad}"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
