# -*- coding: utf-8 -*-
"""A fake `virsh` for test_libvirt.py: `python fake_virsh.py <state.json> -c URI <command> ...`.

It models what labhand relies on in libvirt 12 (read in its sources): `create` over a stopped
persistent domain runs the given XML and leaves the saved one alone; a <transient/> disk sends
guest writes to an overlay that is dropped at stop; `--reset-nvram` rewrites the UEFI variable
file from its template; an internal snapshot skips a non-qcow2 disk silently; a revert also
brings back the settings of the snapshot's time.
"""
import json
import sys
import xml.etree.ElementTree as ET


def opts(args):
    d, flags, i = {}, set(), 0
    takes = ("--domain", "--file", "--name", "--snapshotname", "--description")
    while i < len(args):
        if args[i] in takes:
            d[args[i]] = args[i + 1]
            i += 2
        else:
            flags.add(args[i])
            i += 1
    return d, flags


def fail(msg):
    sys.stderr.write(f"error: {msg}\n")
    return 1


def disks(xml):
    return [d for d in ET.fromstring(xml).findall("./devices/disk") if d.get("device") != "cdrom"]


def guest_writes(s, value):
    """The guest changes every disk and its UEFI variables."""
    for d in disks(s["live"]):
        where = s["overlay"] if d.find("transient") is not None else s["disk"]
        where[d.find("source").get("file")] = value
    nv = ET.fromstring(s["live"]).find("./os/nvram")
    if nv is not None:
        s["nvram"][nv.text] = value


def power_off(s):
    s["state"], s["live"], s["overlay"] = "shut off", None, {}


def boot(s, xml, flags):
    nv = ET.fromstring(xml).find("./os/nvram")
    if nv is not None and ("--reset-nvram" in flags or nv.text not in s["nvram"]):
        s["nvram"][nv.text] = s["nvram"][nv.get("template")]
    s["state"], s["live"] = "running", xml


def run(s, cmd, args):
    if s.get("connect_error"):
        sys.stderr.write("error: failed to connect to the hypervisor\nerror: " + s["connect_error"] + "\n")
        return 1
    o, flags = opts(args)
    if cmd in ("create", "define"):
        with open(o["--file"], encoding="utf-8") as fh:
            xml = fh.read()
        if s.get("fail") == cmd:
            return fail(f"{cmd} went wrong")
        if cmd == "define":
            s["xml"] = xml
        elif s["state"] != "shut off":
            return fail("domain is already active")
        else:
            boot(s, xml, flags)
        return 0
    if o.get("--domain") != s["name"]:
        return fail(f"failed to get domain '{o.get('--domain')}'")
    if cmd == "domstate":
        print(s["state"] + "\n")
    elif cmd == "dominfo":
        print(f"Name:           {s['name']}\nManaged save:   {'yes' if s.get('managed_save') else 'no'}\n")
    elif cmd == "dumpxml":
        print(s["xml"] if "--inactive" in flags or not s["live"] else s["live"])
    elif cmd == "start":
        if s["state"] != "shut off":
            return fail("Domain is already active")
        boot(s, s["xml"], flags)
    elif cmd == "shutdown":
        if s["state"] == "shut off":
            return fail("domain is not running")
        if not s.get("ignores_shutdown"):
            power_off(s)
    elif cmd == "destroy":
        if s.get("goes_down_first"):
            power_off(s)
        if s["state"] == "shut off":
            return fail("Requested operation is not valid: domain is not running")
        if s.get("fail") == cmd:
            return fail("Failed to terminate process with SIGTERM: Device or resource busy")
        power_off(s)
    elif cmd == "snapshot-list":
        print("\n".join(s["snaps"]))
    elif cmd == "snapshot-create-as":
        if o["--name"] in s["snaps"]:
            return fail("snapshot already exists")
        s["snaps"][o["--name"]] = {"description": o.get("--description", ""), "xml": s["xml"], "disk": {
            d.find("source").get("file"): s["disk"][d.find("source").get("file")]
            for d in disks(s["xml"]) if d.find("driver").get("type") == "qcow2"}}
    elif cmd in ("snapshot-dumpxml", "snapshot-revert", "snapshot-delete"):
        snap = s["snaps"].get(o["--snapshotname"])
        if snap is None:
            return fail("Domain snapshot not found")
        if cmd == "snapshot-dumpxml":
            covered = "".join(f"<disk name='{d.find('target').get('dev')}' snapshot='"
                              + ("internal" if d.find("source").get("file") in snap["disk"] else "no") + "'/>"
                              for d in disks(snap["xml"]))
            print(f"<domainsnapshot><description>{snap['description']}</description><disks>{covered}</disks>"
                  f"{snap['xml']}</domainsnapshot>")
        elif s.get("fail") == cmd:
            return fail(f"{cmd} went wrong")
        elif cmd == "snapshot-revert":
            s["disk"].update(snap["disk"])
            s["xml"] = snap["xml"]
        else:
            del s["snaps"][o["--snapshotname"]]
    else:
        return fail(f"unknown command: '{cmd}'")
    return 0


if __name__ == "__main__":
    path, argv = sys.argv[1], sys.argv[2:]
    with open(path, encoding="utf-8") as fh:
        st = json.load(fh)
    assert argv[0] == "-c"
    st["uri"] = argv[1]
    st["calls"].append(argv[2:])
    rc = run(st, argv[2], argv[3:])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    sys.exit(rc)
