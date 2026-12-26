#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Builds the lab on a Linux host with libvirt, without sudo: docs/LAB-SETUP.md has the order.

    lab_setup.py network                        define and start the network `lab` and its filter
    lab_setup.py kali    --image X.qcow2        a Kali machine from the official QEMU image
    lab_setup.py ubuntu  --image X.img          an Ubuntu machine with GNOME from the official cloud image
    lab_setup.py windows --iso W.iso --payload DIR   a Windows 11 machine from the setup ISO
    lab_setup.py finish  --name NAME            machine off: take away the setup media, put it on `lab`

Secrets (SSH key, console passwords) and seed ISOs go to --state (default ~/lab-setup), which must be
outside any git checkout. Standard library only; uses virsh, qemu-img, xorriso, ssh-keygen, openssl.
"""
import argparse
import base64
import contextlib
import ipaddress
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
URI = os.environ.get("LABHAND_LIBVIRT_URI", "").strip() or "qemu:///system"
POOL = "default"
HOST_ADDRESS, PREFIX = "10.77.0.1", 24          # as in lab-network.xml
FIRMWARE = "/usr/share/OVMF/OVMF_CODE_4M.ms.fd"
FIRMWARE_VARS = "/usr/share/OVMF/OVMF_VARS_4M.ms.fd"

SETUP_UNIT = """[Unit]
Description=Lab setup from the seed ISO
Wants=network-online.target
After=network-online.target
[Service]
Type=exec
ExecStart=/bin/sh -c 'mkdir -p /run/labseed && mount -o ro /dev/disk/by-label/LABSEED /run/labseed && exec bash /run/labseed/@SCRIPT@'
"""
SETUP_WANTS = "[Unit]\nWants=lab-setup.service\n"


def run(*args, **kw):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE, **kw).stdout


def virsh(*args):
    return run("virsh", "-c", URI, *args)


def smbios_units(script):
    """The setup unit as systemd credentials in SMBIOS strings: systemd (256 or newer) in the guest
    reads them at boot, so the untouched official image runs `script` from the seed ISO without a keystroke."""
    def cred(name, text):
        return f"io.systemd.credential.binary:{name}={base64.b64encode(text.encode()).decode()}"
    return [cred("systemd.extra-unit.lab-setup.service", SETUP_UNIT.replace("@SCRIPT@", script)),
            cred("systemd.unit-dropin.multi-user.target", SETUP_WANTS)]


def domain_xml(name, kind, disk, memory_gb, cpus, network="lab", cdroms=(), oem=(), nvram=None):
    """The libvirt definition of a lab machine: one disk, one network card, VNC on this host only.
    No shared folder, clipboard, USB redirection, guest agent or vsock (docs/LAB-ISOLATION.md, 3).
    kind: windows, linux, or desktop = linux whose pointer is the USB tablet, not QEMU's VMware mouse."""
    windows = kind == "windows"
    cd = "".join(f"""
    <disk type='file' device='cdrom'>
      <driver name='qemu' type='raw'/><source file='{escape(path)}'/>
      <target dev='sd{chr(97 + i)}' bus='sata'/><readonly/>{"<boot order='2'/>" if windows and i == 0 else ""}
    </disk>""" for i, path in enumerate(cdroms))
    filt = "<filterref filter='lab-guest'/>" if network == "lab" else ""
    firmware = f"""
    <loader readonly='yes' secure='yes' type='pflash'>{FIRMWARE}</loader>
    <nvram format='qcow2'>{escape(nvram)}</nvram>""" if nvram else ""
    sysinfo = "<sysinfo type='smbios'><oemStrings>" + "".join(
        f"<entry>{escape(s)}</entry>" for s in oem) + "</oemStrings></sysinfo>" if oem else ""
    smbios = "<smbios mode='sysinfo'/>" if oem else ""
    hyperv = """
    <hyperv mode='custom'><relaxed state='on'/><vapic state='on'/><spinlocks state='on' retries='8191'/>
      <vpindex state='on'/><synic state='on'/><stimer state='on'/><frequencies state='on'/></hyperv>
    <smm state='on'/>""" if windows else ""
    vmport = "<vmport state='off'/>" if kind == "desktop" else ""
    timer = "<timer name='hypervclock' present='yes'/>" if windows else ""
    tpm = "<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>" if windows else ""
    video = "vga" if windows else "virtio"
    return f"""<domain type='kvm'>
  <name>{escape(name)}</name>
  <memory unit='GiB'>{memory_gb}</memory>
  <vcpu>{cpus}</vcpu>
  {sysinfo}
  <os><type arch='x86_64' machine='q35'>hvm</type>{firmware}{smbios}</os>
  <features><acpi/><apic/>{hyperv}{vmport}</features>
  <cpu mode='host-passthrough'><topology sockets='1' cores='{cpus}' threads='1'/></cpu>
  <clock offset='utc'><timer name='rtc' tickpolicy='catchup'/><timer name='hpet' present='no'/>{timer}</clock>
  <devices>
    <disk type='file' device='disk'>
      <driver name='qemu' type='qcow2' discard='unmap'/><source file='{escape(disk)}'/>
      <target dev='vda' bus='virtio'/><boot order='1'/>
    </disk>{cd}
    <interface type='network'><source network='{escape(network)}'/><model type='virtio'/>{filt}</interface>
    <input type='tablet' bus='usb'/>
    <graphics type='vnc' port='-1' listen='127.0.0.1'/>
    <video><model type='{video}'/></video>
    <rng model='virtio'><backend model='random'>/dev/urandom</backend></rng>
    <memballoon model='none'/>{tpm}
  </devices>
</domain>
"""


def answer_file(text, values):
    """autounattend.xml.in with every @NAME@ filled in."""
    for key, value in values.items():
        text = text.replace(f"@{key}@", escape(value))
    return text


class NewMachine:
    """The volumes and the definition one run creates in libvirt."""

    def __init__(self, name):
        self.name, self.volumes, self.defined = name, [], False

    def volume(self, volume, size, fmt):
        """An empty volume in the storage pool; returns its path."""
        virsh("vol-create-as", POOL, volume, str(size), "--format", fmt)
        self.volumes.append(volume)
        return virsh("vol-path", "--pool", POOL, volume).strip()

    def upload(self, path, volume, fmt):
        """Copy a local file into the storage pool (libvirtd writes it); returns its path there."""
        there = self.volume(volume, os.path.getsize(path), fmt)
        virsh("vol-upload", "--pool", POOL, volume, path)
        return there

    def start(self, xml):
        define(xml)
        self.defined = True
        virsh("start", self.name)

    def undo(self):
        if self.defined:
            subprocess.run(["virsh", "-c", URI, "undefine", self.name, "--keep-nvram"], capture_output=True)
        for volume in self.volumes:
            subprocess.run(["virsh", "-c", URI, "vol-delete", "--pool", POOL, volume], capture_output=True)


@contextlib.contextmanager
def new_machine(name, volumes):
    """Refuses, before anything is changed, if the machine or one of its `volumes` exists. If the block
    fails, what it created in libvirt is deleted again, so that the next run can start afresh. Whatever writes
    (the state directory, its key and password too) belongs inside the block."""
    there = [f"machine {name}"] if name in virsh("list", "--all", "--name").split() else []
    pool = {line.split()[0] for line in virsh("vol-list", POOL).splitlines() if line.strip()}
    there += [f"volume {v}" for v in volumes if v in pool]
    if there:
        sys.exit(f"exists already: {', '.join(there)}. Nothing was changed. Use another --name, or delete it first "
                 f"(virsh undefine; virsh vol-delete --pool {POOL})")
    new = NewMachine(name)
    try:
        yield new
    except BaseException:
        new.undo()
        raise


def seed_iso(state, name, files):
    """An ISO labelled LABSEED holding `files` ({name in the ISO: local path or bytes}); its local path."""
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        for target, source in files.items():
            dest = os.path.join(tmp, target)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if isinstance(source, bytes):
                with open(dest, "wb") as fh:
                    fh.write(source)
            elif os.path.isdir(source):
                shutil.copytree(source, dest)
            else:
                shutil.copy(source, dest)
        iso = os.path.join(state, f"{name}-seed.iso")
        if os.path.exists(iso):
            os.unlink(iso)
        run("xorriso", "-as", "mkisofs", "-quiet", "-V", "LABSEED", "-J", "-joliet-long", "-r", "-o", iso, tmp)
        os.chmod(iso, 0o600)                    # it holds the console password
    return iso


def state_dir(path):
    path = os.path.abspath(os.path.expanduser(path))
    there = path                                # the check comes before the first directory is made
    while not os.path.isdir(there):
        there = os.path.dirname(there)
    if subprocess.run(["git", "-C", there, "rev-parse"], capture_output=True).returncode == 0:
        sys.exit(f"{path} is inside a git checkout; keys and passwords must not go there (--state)")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def ssh_key(state):
    """The key labhand uses for every lab machine; its public half."""
    key = os.path.join(state, "labhand_ed25519")
    if not os.path.exists(key):
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "labhand", "-f", key)
    return key + ".pub"


def console_password(state, name):
    path = os.path.join(state, f"{name}.password")
    if not os.path.exists(path):
        with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as fh:
            fh.write("Lab-" + secrets.token_hex(8))
    with open(path) as fh:
        return fh.read().strip()


def define(xml, command="define"):
    with tempfile.NamedTemporaryFile("w", suffix=".xml") as fh:
        fh.write(xml)
        fh.flush()
        virsh(command, fh.name)


def network_facts(xml):
    """What decides whether a network is the isolated one: forward, DHCP, DNS, bridge, addresses."""
    net = ET.fromstring(xml)
    dns = net.find("dns")
    return {"forward": net.find("forward") is not None, "dhcp": net.find("./ip/dhcp") is not None,
            "dns": dns is None or dns.get("enable") != "no", "bridge": net.find("bridge").get("name"),
            "addresses": [str(ipaddress.ip_interface(f"{i.get('address')}/{i.get('netmask') or i.get('prefix')}"))
                          for i in net.findall("ip")]}


def cmd_network(a):
    exists = "lab" in virsh("net-list", "--all", "--name").split()
    if exists:
        with open(os.path.join(HERE, "lab-network.xml"), encoding="utf-8") as fh:
            want = network_facts(fh.read())
        have = network_facts(virsh("net-dumpxml", "lab"))
        if have != want:
            wrong = ", ".join(f"{k} is {have[k]}, not {want[k]}" for k in want if have[k] != want[k])
            sys.exit(f"a different network `lab` exists ({wrong}). Nothing was changed. If nothing uses it: "
                     "virsh net-destroy lab; virsh net-undefine lab")
    with open(os.path.join(HERE, "lab-guest-filter.xml"), encoding="utf-8") as fh:
        text = fh.read()
    for line in virsh("nwfilter-list").splitlines():        # an existing one is updated, also in running machines
        if line.split()[1:] == ["lab-guest"]:
            text = text.replace("chain='root'>", f"chain='root'>\n  <uuid>{line.split()[0]}</uuid>", 1)
    define(text, "nwfilter-define")
    if not exists:
        virsh("net-define", os.path.join(HERE, "lab-network.xml"))
    virsh("net-autostart", "lab")
    if "lab" not in virsh("net-list", "--name").split():    # the active ones
        virsh("net-start", "lab")
    print(virsh("net-info", "lab"))


def linux_machine(a, script, extra, kind="linux", disk_gb=None):
    """A machine from an official qcow2 image that runs `script` at its first boot; `extra`: more files of
    this directory for the seed ISO; `disk_gb`: the disk's size when it is not the image's."""
    with new_machine(a.name, [f"{a.name}.qcow2", f"{a.name}-seed.iso"]) as new:
        state = state_dir(a.state)
        pub = ssh_key(state)
        hashed = run("openssl", "passwd", "-6", "-stdin", input=console_password(state, a.name)).strip()
        config = f"LAB_USER='{a.user}'\nLAB_ADDRESS='{a.address}/{PREFIX}'\nLAB_HASH='{hashed}'\n"
        files = {name: os.path.join(HERE, name) for name in (script, "lab-common.sh", *extra)}
        files.update({"authorized_keys": pub, "config": config.encode()})
        disk = new.upload(a.image, f"{a.name}.qcow2", "qcow2")
        if disk_gb:
            virsh("vol-resize", "--pool", POOL, f"{a.name}.qcow2", f"{disk_gb}G")
        cd = new.upload(seed_iso(state, a.name, files), f"{a.name}-seed.iso", "raw")
        save_machine(state, a, kind, disk, None)
        new.start(domain_xml(a.name, kind, disk, a.memory, a.cpus, network="default", cdroms=[cd],
                             oem=smbios_units(script)))
    print(f"{a.name} is setting itself up on the NAT network; its address: virsh net-dhcp-leases default")


def cmd_kali(a):
    linux_machine(a, "kali-setup.sh", ["fetch_wheels.py"])


def cmd_ubuntu(a):
    linux_machine(a, "ubuntu-setup.sh", ["ubuntu-apps"], "desktop", a.disk)


def cmd_windows(a):
    iso_in_pool = a.iso.startswith("/var/lib/libvirt/")
    volumes = [f"{a.name}.qcow2", f"{a.name}_VARS.fd", f"{a.name}-seed.iso"] + (
        [] if iso_in_pool else [f"{a.name}-setup.iso"])
    with new_machine(a.name, volumes) as new:
        state = state_dir(a.state)
        pub = ssh_key(state)
        password = console_password(state, a.name)
        with open(os.path.join(HERE, "autounattend.xml.in"), encoding="utf-8") as fh:
            answer = answer_file(fh.read(), {"LANGUAGE": a.language, "EDITION": a.edition, "USER": a.user,
                                             "PASSWORD": password, "COMPUTER": a.computer})
        config = json.dumps({"user": a.user, "password": password, "address": a.address, "prefix": PREFIX,
                             "host": HOST_ADDRESS})
        files = {"autounattend.xml": answer.encode(), "config.json": config.encode(), "authorized_keys": pub,
                 "windows-setup.ps1": os.path.join(HERE, "windows-setup.ps1")}
        for item in ("drivers", "wheels", "python.exe", "openssh.msi", "x64dbg.zip"):
            files[item] = os.path.join(a.payload, item)
        seed = new.upload(seed_iso(state, a.name, files), f"{a.name}-seed.iso", "raw")
        iso = a.iso if iso_in_pool else new.upload(a.iso, f"{a.name}-setup.iso", "raw")
        disk = new.volume(f"{a.name}.qcow2", f"{a.disk}G", "qcow2")
        # UEFI variables with Microsoft's keys, as qcow2 so that snapshots include them
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            local = os.path.join(tmp, "vars")
            run("qemu-img", "convert", "-f", "raw", "-O", "qcow2", FIRMWARE_VARS, local)
            nvram = new.upload(local, f"{a.name}_VARS.fd", "qcow2")
        save_machine(state, a, "windows", disk, nvram)
        new.start(domain_xml(a.name, "windows", disk, a.memory, a.cpus, network="lab", cdroms=[iso, seed], nvram=nvram))
    # "Press any key to boot from CD or DVD": only now, with the disk still empty
    for _ in range(24):
        subprocess.run(["virsh", "-c", URI, "send-key", a.name, "KEY_SPACE"], capture_output=True)
        subprocess.run(["sleep", "0.5"])
    print(f"{a.name} is installing itself, about 15 minutes; it answers SSH at {a.address} when Windows is up")


def save_machine(state, a, kind, disk, nvram):
    with open(os.path.join(state, f"{a.name}.json"), "w") as fh:
        json.dump({"kind": kind, "disk": disk, "nvram": nvram, "memory": a.memory, "cpus": a.cpus}, fh)


def cmd_finish(a):
    """The machine's final definition: on `lab`, no setup media, no setup strings."""
    state = state_dir(a.state)
    with open(os.path.join(state, f"{a.name}.json")) as fh:
        m = json.load(fh)
    if virsh("domstate", a.name).strip() != "shut off":
        sys.exit(f"{a.name} is not off; shut it down first")
    old = virsh("domuuid", a.name).strip()
    mac = virsh("domiflist", a.name, "--inactive").split("\n")[2].split()[-1]
    xml = domain_xml(a.name, m["kind"], m["disk"], m["memory"], m["cpus"], nvram=m["nvram"])
    xml = xml.replace("</name>", f"</name>\n  <uuid>{old}</uuid>", 1)       # the TPM state hangs on the UUID
    xml = xml.replace("<source network='lab'/>", f"<mac address='{mac}'/><source network='lab'/>", 1)
    define(xml)
    for volume in (f"{a.name}-seed.iso", f"{a.name}-setup.iso"):            # the seed holds the password
        subprocess.run(["virsh", "-c", URI, "vol-delete", "--pool", POOL, volume], capture_output=True)
    print(virsh("domiflist", a.name, "--inactive"))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("network").set_defaults(run=cmd_network)
    k, u, w, f = (sub.add_parser(name) for name in ("kali", "ubuntu", "windows", "finish"))
    for s, func, name in ((k, cmd_kali, "lab-kali"), (u, cmd_ubuntu, "lab-ubuntu"),
                          (w, cmd_windows, "lab-win11"), (f, cmd_finish, None)):
        s.set_defaults(run=func)
        s.add_argument("--state", default="~/lab-setup")
        s.add_argument("--name", default=name, required=name is None)
    for s, address, memory, cpus in ((k, "10.77.0.10", 8, 4), (u, "10.77.0.12", 8, 4), (w, "10.77.0.11", 12, 6)):
        s.add_argument("--user", default="analyst")
        s.add_argument("--address", default=address)
        s.add_argument("--memory", type=int, default=memory, help="GiB")
        s.add_argument("--cpus", type=int, default=cpus)
    k.add_argument("--image", required=True, help="the .qcow2 from Kali's QEMU archive, signature checked")
    u.add_argument("--image", required=True, help="Ubuntu's server cloud image (.img), signature checked")
    u.add_argument("--disk", type=int, default=40, help="GiB, grows as needed")
    w.add_argument("--iso", required=True)
    w.add_argument("--payload", required=True, help="drivers/ wheels/ python.exe openssh.msi x64dbg.zip")
    w.add_argument("--edition", default="Windows 11 Pro", help="a name from the ISO's install.wim")
    w.add_argument("--language", default="en-GB", help="the ISO's language")
    w.add_argument("--computer", default="DESKTOP-W11")
    w.add_argument("--disk", type=int, default=120, help="GiB, grows as needed")
    a = p.parse_args(argv)
    a.run(a)


if __name__ == "__main__":
    main()
