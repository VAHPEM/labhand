# -*- coding: utf-8 -*-
"""scripts/lab: the definitions, the answer file and the rules, without a VM."""
import importlib.util
import io
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

LAB = os.path.join(os.path.dirname(__file__), "..", "scripts", "lab")


def _load(name):
    spec = importlib.util.spec_from_file_location("lab_" + name, os.path.join(LAB, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


lab = _load("lab_setup")


def _read(name):
    with open(os.path.join(LAB, name), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("kind", ["linux", "desktop", "windows"])
def test_lab_setup_final_definition_is_isolated(kind):
    root = ET.fromstring(lab.domain_xml("m", kind, "/d.qcow2", 8, 4, nvram="/m_VARS.fd" if kind == "windows" else None))
    nics = root.findall("./devices/interface")
    assert [(n.get("type"), n.find("source").get("network"), n.find("filterref").get("filter")) for n in nics] == [
        ("network", "lab", "lab-guest")]
    graphics = root.findall("./devices/graphics")
    assert [(g.get("type"), g.get("listen")) for g in graphics] == [("vnc", "127.0.0.1")]
    for tag in ("filesystem", "redirdev", "hostdev", "vsock", "channel", "shmem", "serial", "console"):
        assert root.find(f"./devices/{tag}") is None, tag
    assert root.find("sysinfo") is None and not [d for d in root.findall("./devices/disk") if d.get("device") == "cdrom"]


def test_lab_setup_definitions_work_with_labhand_sessions_and_snapshots():
    from labhand import _libvirt
    for kind, nvram in (("linux", None), ("desktop", None), ("windows", "/x/m_VARS.fd")):
        xml = lab.domain_xml("m", kind, "/d.qcow2", 8, 4, nvram=nvram)
        session = ET.fromstring(_libvirt.session_xml(xml))      # raises Refused if something would be kept
        assert session.find("./devices/disk/transient") is not None
        assert ET.fromstring(xml).find("./devices/disk/driver").get("type") == "qcow2"


def test_lab_setup_only_the_desktop_machine_loses_the_vmware_mouse():
    for kind, state in (("linux", None), ("windows", None), ("desktop", "off")):
        vmport = ET.fromstring(lab.domain_xml("m", kind, "/d", 8, 4)).find("./features/vmport")
        assert (vmport.get("state") if vmport is not None else None) == state


def test_lab_setup_windows_has_secure_boot_and_tpm():
    root = ET.fromstring(lab.domain_xml("w", "windows", "/d", 8, 4, cdroms=["/a.iso", "/b.iso"], nvram="/w_VARS.fd"))
    assert root.find("./os/loader").get("secure") == "yes" and root.find("./os/nvram").get("format") == "qcow2"
    assert root.find("./devices/tpm/backend").get("version") == "2.0"
    assert len([d for d in root.findall("./devices/disk") if d.get("device") == "cdrom"]) == 2


@pytest.mark.parametrize("script", ["kali-setup.sh", "ubuntu-setup.sh"])
def test_lab_setup_first_boot_unit_travels_in_smbios_strings(script):
    import base64
    root = ET.fromstring(lab.domain_xml("k", "linux", "/d", 8, 4, network="default", oem=lab.smbios_units(script)))
    entries = [e.text for e in root.findall("./sysinfo/oemStrings/entry")]
    names = [e.split(":", 1)[1].split("=", 1)[0] for e in entries]
    assert names == ["systemd.extra-unit.lab-setup.service", "systemd.unit-dropin.multi-user.target"]
    unit = base64.b64decode(entries[0].split("=", 1)[1]).decode()
    assert f"/run/labseed/{script}'" in unit and "@" not in unit
    assert root.find("./os/smbios").get("mode") == "sysinfo"


def test_lab_setup_answer_file_is_complete_and_has_no_key():
    values = {"LANGUAGE": "en-GB", "EDITION": "Windows 11 Pro", "USER": "analyst", "PASSWORD": "a<&b", "COMPUTER": "PC"}
    text = lab.answer_file(_read("autounattend.xml.in"), values)
    root = ET.fromstring(text)
    ns = {"u": "urn:schemas-microsoft-com:unattend"}
    assert not re.search(r"@[A-Z]+@", text)
    assert not (root.find(".//u:ProductKey/u:Key", ns).text or "")
    assert not re.search(r"\b(?:[A-Z0-9]{5}-){4}[A-Z0-9]{5}\b", text)
    assert root.find(".//u:AutoLogon/u:Password/u:Value", ns).text == "a<&b"


def test_lab_setup_files_agree_on_the_addresses():
    net = ET.fromstring(_read("lab-network.xml"))
    assert net.findtext("name") == "lab" and net.find("forward") is None and net.find("./ip/dhcp") is None
    assert net.find("dns").get("enable") == "no"
    host = net.find("ip").get("address")
    assert host == lab.HOST_ADDRESS
    subnet, broadcast = (host.rsplit(".", 1)[0] + end for end in (".0", ".255"))
    guard = ET.fromstring(_read("lab-guest-filter.xml"))
    assert {e.get("dstipaddr") for e in guard.iter("ip")} - {None} == {host, subnet, broadcast}
    assert _load("isolation_check").HOST == host and {subnet, broadcast} < set(_load("isolation_check").BROADCAST)
    assert f"ip saddr {subnet}/24 ip daddr {subnet}/24" in _read("lab-firewall.sh")
    assert f'iifname "{net.find("bridge").get("name")}"' in _read("lab-firewall.sh")


def test_lab_setup_filter_lets_only_ssh_answers_reach_the_host():
    rules = ET.fromstring(_read("lab-guest-filter.xml")).findall("rule")
    for layer in (("mac", "ip"), ("tcp", "all")):       # each layer alone ends with "drop everything"
        mine = sorted((r for r in rules if r[0].tag in layer), key=lambda r: int(r.get("priority")))
        last = mine[-1]
        assert (last.get("action"), last.get("direction"), last[0].attrib) == ("drop", "inout", {})
        host_drop = [int(r.get("priority")) for r in mine
                     if r.get("action") == "drop" and r[0].get("dstipaddr") == lab.HOST_ADDRESS]
        before = [r for r in mine if r.get("action") == "accept" and int(r.get("priority")) < host_drop[0]
                  and r.get("direction") != "in" and r[0].get("protocolid") != "arp"]
        assert [r[0].get("srcportstart") for r in before] == (["22"] if "ip" in layer else [])


def test_lab_setup_filter_drops_subnet_broadcast():
    rules = ET.fromstring(_read("lab-guest-filter.xml")).findall("rule")
    for tag in ("ip", "all"):                           # in each layer, before "lab machines see each other"
        mine = [r for r in rules if r[0].tag == tag]
        accept = min(int(r.get("priority")) for r in mine if r.get("action") == "accept" and r[0].get("dstipmask"))
        dropped = {r[0].get("dstipaddr") for r in mine if r.get("action") == "drop" and r.get("direction") == "out"
                   and int(r.get("priority")) < accept and set(r[0].attrib) == {"dstipaddr"}}
        assert dropped == {lab.HOST_ADDRESS, "10.77.0.255", "10.77.0.0"}


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
def test_lab_setup_shell_scripts_parse_and_firewall_needs_root():
    for name in ("lab-firewall.sh", "test-firewall.sh", "lab-common.sh", "kali-setup.sh", "ubuntu-setup.sh",
                 "ubuntu-apps/lab-app"):
        subprocess.run(["bash", "-n", os.path.join(LAB, name)], check=True)
    script = os.path.join(LAB, "lab-firewall.sh")
    rules = subprocess.run(["bash", script, "print"], capture_output=True, text=True, check=True).stdout
    assert "policy accept" in rules and rules.count("{") == rules.count("}")
    if os.getuid() != 0:
        p = subprocess.run(["bash", script, "install"], capture_output=True, text=True)
        assert p.returncode == 1 and "sudo" in p.stderr


def test_lab_setup_state_must_be_outside_git(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for path in (repo, repo / "new" / "state"):
        with pytest.raises(SystemExit, match="git checkout"):
            lab.state_dir(str(path))
    assert not (repo / "new").exists()                  # refused before anything was made
    assert lab.state_dir(str(tmp_path / "s")) == str(tmp_path / "s")


def test_lab_setup_rpm_payload_reader():
    fetch = _load("fetch_payload")

    def entry(name, data, mode, inode=1, links=1):
        raw = name.encode() + b"\0"
        head = b"070701" + b"".join(b"%08x" % v for v in (inode, mode, 0, 0, links, 0, len(data), 0, 0, 0, 0, len(raw), 0))
        out = head + raw
        out += b"\0" * (-len(out) % 4)
        return out + data + b"\0" * (-len(data) % 4)
    archive = (entry("./d", b"", 0o040755) + entry("./d/a.sys", b"12345", 0o100644)
               + entry("./d/b", b"", 0o100644)
               + entry("./x/l.inf", b"", 0o100644, 7, 2) + entry("./y/l.inf", b"inf", 0o100644, 7, 2) + entry("TRAILER!!!", b"", 0))
    assert list(fetch.cpio_files(io.BytesIO(archive))) == [("./d/a.sys", b"12345"), ("./d/b", b""),
                                                         ("./x/l.inf", b"inf"), ("./y/l.inf", b"inf")]


class FakeLibvirt:
    """Stands in for lab_setup.run and subprocess.run: volumes, machines and networks are sets."""

    def __init__(self, volumes=(), machines=(), networks=(), active=(), net_xml="", fail=None):
        self.volumes, self.machines, self.networks = set(volumes), set(machines), set(networks)
        self.active, self.net_xml, self.fail, self.calls = set(active), net_xml, fail, []

    def run(self, *args, **kw):
        self.calls.append(args)
        if args[0] != "virsh":
            if args[0] in ("xorriso", "qemu-img"):
                with open(args[-2] if args[0] == "xorriso" else args[-1], "w") as fh:
                    fh.write("x")
            return "x"
        cmd, rest = args[3], args[4:]
        if cmd == self.fail:
            raise subprocess.CalledProcessError(1, args)
        if cmd == "list":
            return "\n".join(self.machines) + "\n"
        if cmd == "vol-list":
            return " Name   Path\n------\n" + "".join(f" {v}   /pool/{v}\n" for v in self.volumes)
        if cmd == "vol-create-as":
            assert rest[1] not in self.volumes
            self.volumes.add(rest[1])
        elif cmd == "vol-delete":
            self.volumes.discard(rest[-1])
        elif cmd == "vol-path":
            return f"/pool/{rest[-1]}\n"
        elif cmd == "define":
            self.machines.add(ET.parse(rest[0]).findtext("name"))
        elif cmd == "undefine":
            self.machines.discard(rest[0])
        elif cmd == "net-list":
            return "\n".join(self.networks if "--all" in rest else self.active) + "\n"
        elif cmd == "net-dumpxml":
            return self.net_xml
        elif cmd == "net-define":
            self.networks.add("lab")
        elif cmd == "net-start":
            assert "lab" in self.networks and "lab" not in self.active
            self.active.add("lab")
        return ""

    def did(self, *names):
        return [c[3] for c in self.calls if c[0] == "virsh" and c[3] in names]

    def install(self, monkeypatch):
        monkeypatch.setattr(lab, "run", self.run)
        monkeypatch.setattr(lab.subprocess, "run", lambda args, **kw: self.run(*args))
        monkeypatch.setattr(lab, "state_dir", lambda path: path)
        return self


def _windows_args(tmp_path):
    (tmp_path / "payload" / "drivers").mkdir(parents=True)
    (tmp_path / "payload" / "wheels").mkdir()
    for name in ("payload/python.exe", "payload/openssh.msi", "payload/x64dbg.zip", "w.iso", "labhand_ed25519",
                 "labhand_ed25519.pub"):
        (tmp_path / name).write_text("x")
    return ["windows", "--iso", str(tmp_path / "w.iso"), "--payload", str(tmp_path / "payload"), "--state", str(tmp_path)]


@pytest.mark.parametrize("there", [{"machines": ["lab-win11"]}, {"volumes": ["lab-win11.qcow2"]},
                                   {"volumes": ["lab-win11-setup.iso"]}])
def test_lab_setup_windows_refuses_existing_machine_before_uploading(tmp_path, monkeypatch, there):
    fake = FakeLibvirt(**there).install(monkeypatch)
    with pytest.raises(SystemExit, match="exists already: .*lab-win11"):
        lab.main(_windows_args(tmp_path))
    assert not fake.did("vol-create-as", "vol-upload", "vol-delete", "define", "undefine", "start")


@pytest.mark.parametrize("there", [{"machines": ["lab-kali", "lab-ubuntu", "lab-win11"]},
                                   {"volumes": ["lab-kali.qcow2", "lab-ubuntu.qcow2", "lab-win11.qcow2"]}])
@pytest.mark.parametrize("exists", [True, False])
@pytest.mark.parametrize("machine", ["kali", "ubuntu", "windows"])
def test_lab_setup_refusal_leaves_the_state_directory_alone(tmp_path, monkeypatch, machine, exists, there):
    FakeLibvirt(**there).install(monkeypatch)
    monkeypatch.setattr(lab, "state_dir", lambda path: os.makedirs(path, exist_ok=True) or path)    # as the real one
    state = tmp_path / "empty-state"
    if exists:
        state.mkdir()
    source = ["--image", str(tmp_path / "i")] if machine != "windows" else ["--iso", str(tmp_path / "i"),
                                                                        "--payload", str(tmp_path)]
    with pytest.raises(SystemExit, match="exists already.*Nothing was changed"):
        lab.main([machine, *source, "--state", str(state)])
    assert state.exists() == exists and not (exists and list(state.iterdir()))


@pytest.mark.parametrize("fail", ["vol-upload", "define", "start"])
def test_lab_setup_windows_takes_back_what_a_failed_run_created(tmp_path, monkeypatch, fail):
    fake = FakeLibvirt(volumes=["other.qcow2"], machines=["other"], fail=fail).install(monkeypatch)
    with pytest.raises(subprocess.CalledProcessError):
        lab.main(_windows_args(tmp_path))
    assert fake.volumes == {"other.qcow2"} and fake.machines == {"other"}


def test_lab_setup_windows_creates_the_machine(tmp_path, monkeypatch):
    fake = FakeLibvirt().install(monkeypatch)
    lab.main(_windows_args(tmp_path))
    assert fake.machines == {"lab-win11"} and fake.did("start") and not fake.did("vol-delete", "undefine")
    assert fake.volumes == {"lab-win11.qcow2", "lab-win11_VARS.fd", "lab-win11-seed.iso", "lab-win11-setup.iso"}


def _linux_args(tmp_path, machine):
    for name in ("i.img", "labhand_ed25519", "labhand_ed25519.pub"):
        (tmp_path / name).write_text("x")
    return [machine, "--image", str(tmp_path / "i.img"), "--state", str(tmp_path)]


@pytest.mark.parametrize("machine, script, size", [("kali", "kali-setup.sh", None), ("ubuntu", "ubuntu-setup.sh", "40G")])
def test_lab_setup_linux_machine_gets_its_script_disk_and_limits(tmp_path, monkeypatch, machine, script, size):
    fake = FakeLibvirt().install(monkeypatch)
    seed, defined = {}, []
    real_seed, real_define = lab.seed_iso, lab.define
    monkeypatch.setattr(lab, "seed_iso", lambda state, name, files: seed.update(files) or real_seed(state, name, files))
    monkeypatch.setattr(lab, "define", lambda xml, *a: defined.append(xml) or real_define(xml, *a))
    lab.main(_linux_args(tmp_path, machine))
    assert fake.volumes == {f"lab-{machine}.qcow2", f"lab-{machine}-seed.iso"} and fake.did("start")
    assert {script, "lab-common.sh", "authorized_keys", "config"} <= set(seed)
    sourced = re.findall(r'\$SEED/([\w.-]+)', _read(script) + _read("lab-common.sh"))
    assert set(sourced) <= set(seed)                    # all that the scripts read is on the ISO
    assert [c[-1] for c in fake.calls if c[3:4] == ("vol-resize",)] == ([size] if size else [])
    root = ET.fromstring(defined[0])
    assert (root.find("./features/vmport") is not None) == (machine == "ubuntu")
    assert (root.findtext("memory"), root.findtext("vcpu")) == ("8", "4")
    assert root.find("./devices/interface/source").get("network") == "default"      # only until `finish`


@pytest.mark.parametrize("fail", ["vol-upload", "vol-resize", "define", "start"])
def test_lab_setup_ubuntu_takes_back_what_a_failed_run_created(tmp_path, monkeypatch, fail):
    fake = FakeLibvirt(volumes=["other.qcow2"], machines=["other"], fail=fail).install(monkeypatch)
    with pytest.raises(subprocess.CalledProcessError):
        lab.main(_linux_args(tmp_path, "ubuntu"))
    assert fake.volumes == {"other.qcow2"} and fake.machines == {"other"}


def test_lab_setup_ubuntu_pins_what_it_fetches():
    text = _read("ubuntu-setup.sh")
    for name in ("DESKWRIGHT", "CUL"):
        assert re.search(rf'^{name}="https://github\.com/\S+ [0-9a-f]{{40}} v\S+ (Apache-2\.0|MIT)"$', text, re.M), name
    assert re.search(r"^ELECTRON_SHA=[0-9a-f]{64}$", text, re.M) and "sha256sum -c" in text
    assert "systemctl disable --now ssh.socket" in text     # isolation_check.py needs port 22 free


def test_lab_setup_network_starts_a_stopped_network(monkeypatch):
    fake = FakeLibvirt(networks=["lab"], net_xml=_read("lab-network.xml")).install(monkeypatch)
    lab.main(["network"])
    assert fake.active == {"lab"} and not fake.did("net-define")
    lab.main(["network"])                               # running already: not started again
    assert fake.did("net-start") == ["net-start"]
    fresh = FakeLibvirt().install(monkeypatch)
    lab.main(["network"])
    assert fresh.did("net-define", "net-autostart", "net-start") == ["net-define", "net-autostart", "net-start"]


@pytest.mark.parametrize("old, new", [("<dns enable='no'/>", "<dns enable='no'/><forward mode='nat'/>"),
                                      ("virbr-lab", "virbr9"), ("10.77.0.1", "10.78.0.1")])
def test_lab_setup_network_refuses_a_different_network(monkeypatch, old, new):
    fake = FakeLibvirt(networks=["lab"], net_xml=_read("lab-network.xml").replace(old, new)).install(monkeypatch)
    with pytest.raises(SystemExit, match="different network"):
        lab.main(["network"])
    assert not fake.did("net-define", "net-start", "net-autostart", "nwfilter-define")


def _isolation_run(monkeypatch, capsys, dead=(), arrives=False):
    """isolation_check.main() with a guest that is closed off; `dead` targets do not answer the host either."""
    import json
    import types
    import labhand
    iso = _load("isolation_check")
    seen = set()

    def run_script(code, host, **kw):
        job = json.loads(eval(re.search(r"^job = json\.loads\((.*)\)$", code, re.M).group(1)))
        peer = {"kali": "10.77.0.11", "windows": "10.77.0.10"}[host]
        res = {f"tcp {a}:{p}" + (f" from port {s}" if s else ""): "open" if a == peer else "blocked"
               for a, p, s in job["tcp"]}
        res.update({f"ping {a}": "open" if a == peer else "blocked" for a in job["ping"]})
        for a, p, text in job["udp"]:
            res[f"udp {a}:{p}"] = "sent"
            if arrives and a == "10.77.0.255":
                seen.add(text)
        return types.SimpleNamespace(ok=True, summary="", detail="PROBE " + json.dumps({"route": 0, "results": res}))
    monkeypatch.setattr(labhand, "shell", types.SimpleNamespace(run_script=run_script), raising=False)
    monkeypatch.setattr(labhand, "hosts", types.SimpleNamespace(get=lambda n: types.SimpleNamespace(
        address={"kali": "10.77.0.10", "windows": "10.77.0.11"}[n])), raising=False)
    monkeypatch.setattr(iso, "listen", lambda address, port: port or 40000)
    monkeypatch.setattr(iso, "listen_udp", lambda: (40001, seen))
    monkeypatch.setattr(iso, "udp_works", lambda port, got: True)
    monkeypatch.setattr(iso, "answers", lambda address, port: address not in dead)
    monkeypatch.setattr(sys, "argv", ["isolation_check.py", "--router", "192.0.2.1", "--host-lan", "192.0.2.99",
                                      "--other-host", "198.51.100.7:3300", "kali", "windows"])
    cwd = os.getcwd()
    try:
        return iso.main(), capsys.readouterr().out
    finally:
        os.chdir(cwd)


def test_isolation_check_fails_when_a_control_does_not_answer(monkeypatch, capsys):
    rc, out = _isolation_run(monkeypatch, capsys)
    assert rc == 0 and out.endswith("PASS\n")
    for dead in ("10.77.0.1", "192.0.2.99", "192.0.2.1", "1.1.1.1", "198.51.100.7"):
        rc, out = _isolation_run(monkeypatch, capsys, dead={dead})
        assert rc == 2 and "PASS" not in out and dead in out, dead


def test_isolation_check_sees_a_broadcast_that_arrives(monkeypatch, capsys):
    rc, out = _isolation_run(monkeypatch, capsys, arrives=True)
    assert rc == 1 and len(re.findall(r"WRONG +udp 10\.77\.0\.255:40001 +open", out)) == 2
