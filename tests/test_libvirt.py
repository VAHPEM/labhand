# -*- coding: utf-8 -*-
"""labhand.utm on a libvirt host: the real code down to a fake `virsh` (tests/fake_virsh.py)."""
import json
import os
import pathlib
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from labhand import _libvirt, hosts, remote, utm

FAKE = pathlib.Path(__file__).with_name("fake_virsh.py")
DISK, NVRAM = "/vm/win.qcow2", "/vm/nvram/win_VARS.fd"
SESSION_NVRAM = "/vm/nvram/win.labhand-session_VARS.fd"
ENV = {"LABHAND_HOSTS": "win,kali", "WIN_HOST": "w", "WIN_USER": "u", "WIN_OS": "windows",
       "WIN_LIBVIRT_VM": "win11", "KALI_HOST": "k", "KALI_USER": "u", "KALI_OS": "linux"}
XML = f"""<domain type='kvm'><name>win11</name><uuid>1b4e28ba-2fa1-11d2-883f-0016d3cca427</uuid>
<os firmware='efi'><type arch='x86_64' machine='pc-q35-10.2'>hvm</type>
<firmware><feature enabled='yes' name='secure-boot'/></firmware>
<loader readonly='yes' secure='yes' type='pflash' format='raw'>/fw/CODE.fd</loader>
<nvram template='/fw/VARS.fd' templateFormat='raw' format='raw'>{NVRAM}</nvram></os>
<devices><disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='{DISK}'/>
<target dev='sda' bus='sata'/></disk>
<disk type='file' device='cdrom'><target dev='sdb' bus='sata'/><readonly/></disk>
<interface type='network'><source network='lab'/></interface>
<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm></devices></domain>"""


class Virsh:
    """The state file of the fake virsh."""

    def __init__(self, path):
        self.path = path
        self.set(name="win11", state="shut off", xml=XML, live=None, overlay={}, snaps={}, calls=[],
                 disk={DISK: "saved"}, nvram={NVRAM: "saved", "/fw/VARS.fd": "blank"})

    def get(self):
        return json.loads(self.path.read_text())

    def set(self, **kw):
        s = self.get() if self.path.exists() else {}
        s.update(kw)
        self.path.write_text(json.dumps(s))

    def guest_writes(self, value):
        sys.path.insert(0, str(FAKE.parent))
        try:
            import fake_virsh
        finally:
            sys.path.pop(0)
        s = self.get()
        fake_virsh.guest_writes(s, value)
        self.path.write_text(json.dumps(s))

    def did(self, *cmds):
        """The calls of these virsh commands, in order."""
        return [c for c in self.get()["calls"] if c[0] in cmds]


CHANGING = ("start", "create", "define", "shutdown", "destroy", "snapshot-create-as", "snapshot-revert",
            "snapshot-delete")


@pytest.fixture
def lab(monkeypatch, tmp_path):
    hosts.reload(ENV)
    v = Virsh(tmp_path / "state.json")
    exe = tmp_path / "bin" / "virsh"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' -I -S '{FAKE}' '{v.path}' \"$@\"\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{exe.parent}:/usr/bin:/bin")
    monkeypatch.delenv("LABHAND_LIBVIRT_URI", raising=False)
    monkeypatch.setattr(utm, "_utmctl", lambda *a, **k: pytest.fail("utmctl called for a libvirt host"))
    monkeypatch.setattr(_libvirt, "_PENDING", str(tmp_path / "restore"))
    monkeypatch.setattr(utm, "_SESSIONS", str(tmp_path / "sessions.json"))
    monkeypatch.setattr(utm, "_REGISTRY", str(tmp_path / "reg.json"))
    monkeypatch.setattr(utm, "_wait_ssh", lambda host, timeout: (True, ""))
    monkeypatch.setattr(utm, "_guest_shutdown", lambda host: "")
    monkeypatch.setattr(utm, "_sync", lambda host: None)
    monkeypatch.setattr(utm, "_running_jobs", lambda host: [])
    monkeypatch.setattr(utm, "_boot_id", lambda host: f"boot-{len(v.did('start', 'create'))}")
    monkeypatch.setattr(remote, "_drop", lambda host: None)
    yield v
    hosts.reload()


def test_libvirt_power_never_loads_the_macos_backend(lab, monkeypatch):
    import labhand
    for name in [n for n in sys.modules if n.startswith("labhand.macos")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.delattr(labhand, "macos", raising=False)
    # a finder that refuses the import, so that a swallowed one cannot pass either
    tried = []

    class Refuse:
        @staticmethod
        def find_spec(name, path=None, target=None):
            if name.startswith("labhand.macos"):
                tried.append(name)
                raise ImportError(name)
    monkeypatch.setattr(sys, "meta_path", [Refuse, *sys.meta_path])
    for r in (utm.vm_status("win"), utm.vm_snapshot("create", "win", name="s1"), utm.vm_snapshot("list", "win"),
              utm.vm_start("win"), utm.vm_stop("win"), utm.vm_revert("win"), utm.vm_stop("win", how="force"),
              utm.vm_snapshot("restore", "win", name="s1"), utm.vm_snapshot("delete", "win", name="s1")):
        assert r.ok, r.summary
    assert tried == [] and not [n for n in sys.modules if n.startswith("labhand.macos")]


# --- inventory, status, start, stop ------------------------------------------------------
def test_libvirt_power_both_backends_for_one_host_is_an_error_naming_it():
    with pytest.raises(hosts.HostError, match="'win'.*set only one"):
        hosts.load({**ENV, "WIN_UTM_VM": "Windows"})
    legacy = {"WIN_HOST": "w", "WIN_USER": "u", "WIN_UTM_VM": "a", "WIN_LIBVIRT_VM": "b"}
    with pytest.raises(hosts.HostError, match="'windows'"):
        hosts.load(legacy)
    with pytest.raises(hosts.HostError, match="'kali'"):
        hosts.load({"KALI_HOST": "k", "KALI_USER": "u", "KALI_UTM_VM": "a", "KALI_LIBVIRT_VM": "b"})
    mixed = hosts.load({**ENV, "KALI_UTM_VM": "Kali Linux"})             # one of each is fine
    assert (mixed["win"].libvirt_vm, mixed["win"].utm_vm) == ("win11", "")
    assert (mixed["kali"].libvirt_vm, mixed["kali"].utm_vm) == ("", "Kali Linux")


@pytest.mark.parametrize("virsh_word, word", [("running", "started"), ("shut off", "stopped"),
                                              ("paused", "paused"), ("in shutdown", "stopping"),
                                              ("pmsuspended", "suspended"), ("crashed", "crashed")])
def test_libvirt_power_status_uses_the_utm_words(lab, virsh_word, word):
    lab.set(state=virsh_word)
    r = utm.vm_status("win")
    assert r.ok and r.summary == f"win (win11): {word}"
    assert r.known == [f"libvirt domain 'win11' is {word}"]


def test_libvirt_power_uri_default_and_override(lab, monkeypatch):
    utm.vm_status("win")
    assert lab.get()["uri"] == "qemu:///system"
    monkeypatch.setenv("LABHAND_LIBVIRT_URI", "qemu:///session")
    utm.vm_status("win")
    assert lab.get()["uri"] == "qemu:///session"


def test_libvirt_power_names_are_arguments_not_shell_or_options(lab, tmp_path):
    for bad in (f"x; touch {tmp_path}/pwned", f"$(touch {tmp_path}/pwned)", "--all"):
        assert not utm.vm_status("win", vm=bad).ok
        assert lab.get()["calls"][-1] == ["domstate", "--domain", bad]
    assert not (tmp_path / "pwned").exists()


def test_libvirt_power_a_numeric_name_is_refused_as_virsh_reads_it_as_an_id(lab):
    r = utm.vm_status("win", vm="7")
    assert not r.ok and "domain id" in r.summary and lab.get()["calls"] == []


def test_libvirt_power_start_and_stop(lab):
    r = utm.vm_start("win")
    assert r.ok and "normal session" in r.summary
    assert lab.did(*CHANGING) == [["start", "--domain", "win11"]]
    r = utm.vm_start("win")
    assert not r.ok and "already started" in r.summary
    r = utm.vm_stop("win")
    assert r.ok and r.summary == "stopped win (win11) with --request"
    assert lab.did(*CHANGING)[-1] == ["shutdown", "--domain", "win11"]
    assert utm.vm_stop("win").summary == "win (win11) is already stopped"


def test_libvirt_power_request_never_forces(lab):
    utm.vm_start("win")
    lab.set(ignores_shutdown=True)
    r = utm.vm_stop("win", timeout=0.3)
    assert not r.ok and "Use how='force'" in r.summary and "virsh:" in r.summary
    assert not utm.vm_revert("win", timeout=0.3).ok
    assert not lab.did("destroy", "create")


def test_libvirt_power_force_and_kill(lab):
    for how, extra in (("force", ["--graceful"]), ("kill", [])):
        utm.vm_start("win")
        assert utm.vm_stop("win", how=how).ok
        assert lab.did("destroy")[-1] == ["destroy", "--domain", "win11", *extra]
    assert not utm.vm_stop("win", how="yank").ok


def test_libvirt_power_force_when_the_guest_goes_down_first_or_qemu_stays(lab):
    utm.vm_start("win")
    lab.set(fail="destroy")
    r = utm.vm_stop("win", how="force")
    assert not r.ok and "SIGTERM" in r.summary and lab.get()["state"] == "running"
    lab.set(fail=None, goes_down_first=True)
    assert utm.vm_stop("win", how="force").ok


def test_libvirt_power_running_jobs_block_stop_revert_and_restore(lab, monkeypatch):
    assert utm.vm_snapshot("create", "win", name="clean").ok
    utm.vm_start("win")
    before = lab.did(*CHANGING)
    monkeypatch.setattr(utm, "_running_jobs", lambda host: ["fuzz (RUNNING)"])
    for r in (utm.vm_stop("win"), utm.vm_stop("win", how="force"), utm.vm_stop("win", how="kill"),
              utm.vm_revert("win"), utm.vm_snapshot("restore", "win", name="clean")):
        assert not r.ok and "fuzz (RUNNING)" in r.summary
    assert lab.did(*CHANGING) == before


def test_libvirt_power_no_group_is_explained(lab, monkeypatch):
    lab.set(connect_error="Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied")
    grp = pytest.importorskip("grp")
    group = grp.struct_group(("libvirt", "x", 987654, ["ana"]))
    monkeypatch.setattr(grp, "getgrnam", lambda n: group)
    monkeypatch.setattr(os, "getgroups", lambda: [1])
    monkeypatch.setenv("USER", "eve")
    r = utm.vm_status("win")
    assert not r.ok and "usermod -aG libvirt" in r.summary
    monkeypatch.setenv("USER", "ana")                                    # added, but not logged in again
    r = utm.vm_start("win")
    assert not r.ok and "log out and in again" in r.summary and "usermod" not in r.summary


def test_libvirt_power_no_daemon_no_virsh_and_a_hang_are_explained(lab, monkeypatch):
    lab.set(connect_error="Failed to connect socket to '/var/run/libvirt/libvirt-sock': Connection refused")
    r = utm.vm_status("win")
    assert not r.ok and "daemon does not answer at qemu:///system" in r.summary and "systemctl" in r.summary

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    with monkeypatch.context() as m:
        m.setattr(_libvirt.subprocess, "run", hang)
        r = utm.vm_status("win")
        assert not r.ok and "did not finish in 30s" in r.summary
    monkeypatch.setenv("PATH", "/nonexistent")
    r = utm.vm_status("win")
    assert not r.ok and "virsh not found" in r.summary


def test_libvirt_power_a_host_without_a_vm_name_hears_of_both_keys(lab, monkeypatch):
    monkeypatch.setattr(utm.platform, "system", lambda: "Linux")
    assert "KALI_UTM_VM" in utm.vm_status("kali").summary and "KALI_LIBVIRT_VM" in utm.vm_status("kali").summary
    monkeypatch.setattr(utm.platform, "system", lambda: "Darwin")
    assert "LIBVIRT" not in utm.vm_status("kali").summary                # the Mac's text is unchanged


# --- disposable sessions, revert ---------------------------------------------------------
def test_libvirt_session_leaves_disk_uefi_variables_and_definition_unchanged(lab):
    r = utm.vm_start("win", disposable=True)
    assert r.ok and "disposable session" in r.summary
    assert lab.did(*CHANGING)[0][0] == "create" and "--reset-nvram" in lab.did("create")[0]
    s = lab.get()
    assert s["nvram"][SESSION_NVRAM] == "saved"                          # the guest sees its own boot entries
    lab.guest_writes("infected")
    s = lab.get()
    assert s["overlay"] == {DISK: "infected"} and s["nvram"][SESSION_NVRAM] == "infected"
    assert utm.vm_revert("win").ok
    s = lab.get()
    assert s["overlay"] == {} and s["nvram"][SESSION_NVRAM] == "saved"   # a fresh session
    assert utm.vm_stop("win").ok
    s = lab.get()
    assert s["disk"] == {DISK: "saved"} and s["nvram"][NVRAM] == "saved" and s["xml"] == XML
    utm.vm_start("win")                                                  # the control: a normal session does write
    lab.guest_writes("installed")
    assert lab.get()["disk"] == {DISK: "installed"} and lab.get()["nvram"][NVRAM] == "installed"


def test_libvirt_session_xml_changes_only_disks_and_firmware():
    root, saved = ET.fromstring(_libvirt.session_xml(XML)), ET.fromstring(XML)
    disk, cdrom = root.findall("./devices/disk")
    assert disk.find("transient") is not None and cdrom.find("transient") is None
    nv = root.find("./os/nvram")
    assert nv.text == SESSION_NVRAM and nv.get("template") == NVRAM
    assert nv.get("format") == nv.get("templateFormat") == "raw"
    assert root.find("os").get("firmware") is None and root.find("./os/firmware") is None
    assert root.findtext("./os/loader") == "/fw/CODE.fd"
    for path in ("name", "uuid", "./devices/interface", "./devices/tpm"):
        assert ET.tostring(root.find(path)) == ET.tostring(saved.find(path))


@pytest.mark.parametrize("old, new, why", [
    ("type='file' device='disk'", "type='block' device='disk'", "disk sda cannot be made disposable"),
    ("type='file' device='disk'", "type='file' device='floppy'", "disk sda cannot be made disposable"),
    ("<target dev='sda' bus='sata'/>", "<target dev='sda' bus='sata'/><shareable/>", "disk sda"),
    (f">{NVRAM}</nvram>", "/>", "no UEFI variable file"),
])
def test_libvirt_session_refused_when_a_write_could_reach_the_saved_vm(lab, old, new, why):
    assert old in XML
    lab.set(xml=XML.replace(old, new))
    r = utm.vm_start("win", disposable=True)
    assert not r.ok and why in r.summary and not lab.did(*CHANGING)


def test_libvirt_session_bios_vm_and_managed_save(lab):
    root = ET.fromstring(XML)
    for tag in ("firmware", "loader", "nvram"):
        root.find("os").remove(root.find(f"./os/{tag}"))
    root.find("os").attrib.clear()
    lab.set(xml=ET.tostring(root, encoding="unicode"), managed_save=True)
    r = utm.vm_start("win", disposable=True)
    assert not r.ok and "managed save" in r.summary and not lab.did(*CHANGING)
    lab.set(managed_save=False)
    assert utm.vm_start("win", disposable=True).ok


def test_libvirt_session_a_failed_create_is_reported_and_leaves_no_xml_file(lab, monkeypatch, tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(_libvirt.tempfile, "tempdir", str(tmp))
    lab.set(fail="create")
    r = utm.vm_start("win", disposable=True)
    assert not r.ok and "create went wrong" in r.summary and "disposable" in r.summary
    assert list(tmp.iterdir()) == []


def test_libvirt_session_revert_powers_off_only_labhands_own_disposable_session(lab):
    assert utm.vm_start("win").ok
    assert utm.vm_revert("win").ok                                       # a normal session: a clean shutdown
    assert [c[0] for c in lab.did(*CHANGING)] == ["start", "shutdown", "create"]
    assert utm.vm_revert("win").ok                                       # now its own disposable one
    assert [c[0] for c in lab.did(*CHANGING)][3:] == ["destroy", "create"]
    utm._save_sessions({"win11": {"kind": "disposable", "boot": "boot-3"}})
    assert utm._session_kind(_libvirt.Domain("win11"), "win") is None    # a UTM VM of that name is another VM


# --- snapshots ---------------------------------------------------------------------------
def test_libvirt_session_snapshot_round_trip_keeps_the_current_network(lab):
    open_net = XML.replace("network='lab'", "network='internet'")
    lab.set(xml=open_net)
    r = utm.vm_snapshot("create", "win", name="clean")
    assert r.ok and "UEFI variables are not in this snapshot" in r.detail
    lab.set(xml=XML, disk={DISK: "infected"})                            # the network was closed since
    assert "clean" in utm.vm_snapshot("list", "win").detail
    assert utm.vm_snapshot("restore", "win", name="clean").ok
    s = lab.get()
    assert s["disk"] == {DISK: "saved"} and "network='lab'" in s["xml"] and "internet" not in s["xml"]
    assert utm.vm_snapshot("delete", "win", name="clean").ok and lab.get()["snaps"] == {}
    assert not utm.vm_snapshot("delete", "win", name="clean").ok


def test_libvirt_session_restore_says_when_the_settings_could_not_be_put_back(lab):
    utm.vm_snapshot("create", "win", name="clean")
    lab.set(xml=XML.replace("network='lab'", "network='other'"), fail="define")
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "check its network" in r.summary


def test_libvirt_session_restore_powers_off_a_running_vm_but_not_a_paused_one(lab):
    utm.vm_snapshot("create", "win", name="clean")
    utm.vm_start("win")
    lab.set(state="paused")
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "is paused" in r.summary and not lab.did("destroy", "snapshot-revert")
    lab.set(state="running")
    assert utm.vm_snapshot("restore", "win", name="clean").ok
    assert [c[0] for c in lab.did("destroy", "snapshot-revert")] == ["destroy", "snapshot-revert"]


def test_libvirt_session_only_labhands_own_snapshots_are_touched(lab):
    foreign = {"description": "by hand", "xml": XML, "disk": {DISK: "theirs"}}
    lab.set(snaps={"theirs": foreign})
    for action in ("restore", "delete"):
        r = utm.vm_snapshot(action, "win", name="theirs")
        assert not r.ok and "not created by labhand" in r.summary
    assert not utm.vm_snapshot("create", "win", name="theirs").ok        # taken: not adopted either
    assert not utm.vm_snapshot("delete", "win", name="theirs").ok
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(snaps={"clean": foreign})                                    # replaced by hand under the same name
    for action in ("restore", "delete"):
        r = utm.vm_snapshot(action, "win", name="clean")
        assert not r.ok and "not created by labhand" in r.summary
    assert not lab.did("snapshot-revert", "snapshot-delete", "destroy")


@pytest.mark.parametrize("old, new", [("type='qcow2'", "type='raw'"),
                                      ("<disk type='file' device='disk'>",
                                       "<disk type='file' device='disk' snapshot='no'>")])
def test_libvirt_session_snapshot_refused_when_a_disk_would_be_left_out(lab, old, new):
    assert old in XML
    lab.set(xml=XML.replace(old, new))
    r = utm.vm_snapshot("create", "win", name="clean")
    assert not r.ok and "sda would be left out" in r.summary and not lab.did(*CHANGING)


def test_libvirt_session_snapshot_create_and_delete_need_a_stopped_vm(lab):
    utm.vm_snapshot("create", "win", name="clean")
    utm.vm_start("win")
    for action, name in (("create", "b"), ("delete", "clean")):
        r = utm.vm_snapshot(action, "win", name=name)
        assert not r.ok and "stop it first" in r.summary
    assert list(lab.get()["snaps"]) == ["clean"]


def test_libvirt_session_numeric_snapshot_name_is_refused(lab):
    assert utm.vm_snapshot("create", "win", name="clean").ok
    r = utm.vm_snapshot("create", "win", name="1")
    assert not r.ok and "snapshot ID" in r.summary and list(lab.get()["snaps"]) == ["clean"]
    s = lab.get()                                                        # one made before this rule
    lab.set(snaps={**s["snaps"], "1": s["snaps"]["clean"]})
    utm._remember(_libvirt.Domain("win11"), "1", True)
    for action in ("restore", "delete"):
        r = utm.vm_snapshot(action, "win", name="1")
        assert not r.ok and "snapshot ID" in r.summary
    assert not lab.did("snapshot-revert", "snapshot-delete")
    assert utm.vm_snapshot("create", "win", name="v1").ok


DATA = "/vm/data.qcow2"
TWO_DISKS = XML.replace("<interface", "<disk type='file' device='disk'><driver name='qemu' type='qcow2'/>"
                        f"<source file='{DATA}'/><target dev='sdc' bus='sata'/></disk><interface", 1)


@pytest.mark.parametrize("then, now, named", [
    (XML, TWO_DISKS, f"Not in the snapshot: sdc ({DATA}, qcow2)"),
    (TWO_DISKS, XML, f"Only in the snapshot: sdc ({DATA}, qcow2)"),
    (XML, XML.replace(DISK, DATA), f"Not in the snapshot: sda ({DATA}, qcow2)"),
])
def test_libvirt_session_restore_refused_when_a_disk_is_not_in_the_snapshot(lab, then, now, named):
    lab.set(xml=then, disk={DISK: "saved", DATA: "saved"})
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(xml=now)
    utm.vm_start("win")
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and named in r.summary
    assert not lab.did("destroy", "snapshot-revert") and lab.get()["state"] == "running"
    lab.set(xml=then)
    assert utm.vm_snapshot("restore", "win", name="clean").ok


def test_libvirt_session_restore_says_when_the_uefi_variables_are_not_restored(lab):
    qcow2 = XML.replace(f"format='raw'>{NVRAM}", f"format='qcow2'>{NVRAM}")
    assert qcow2 != XML
    for then, now, noted in ((XML, XML, True), (XML, qcow2, True), (qcow2, qcow2, False)):
        lab.set(xml=then, snaps={})
        assert utm.vm_snapshot("create", "win", name="clean").ok
        lab.set(xml=now)
        r = utm.vm_snapshot("restore", "win", name="clean")
        assert r.ok and ("UEFI variables were not restored" in r.detail) is noted


def test_libvirt_session_restore_refused_when_the_vm_started_after_the_job_check(lab, monkeypatch):
    assert utm.vm_snapshot("create", "win", name="clean").ok
    real, looks = _libvirt.status, []

    def status(dom):                                                     # started right after the first look
        out = real(dom)
        looks.append(out)
        if len(looks) == 1:
            lab.set(state="running", live=XML)
        return out
    monkeypatch.setattr(_libvirt, "status", status)
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "started meanwhile" in r.summary
    seen = []

    def fails_once(dom):                                                 # an unknown state is not "no jobs"
        seen.append(dom)
        return (None, "virsh domstate did not finish") if len(seen) == 1 else real(dom)
    monkeypatch.setattr(_libvirt, "status", fails_once)
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "did not finish" in r.summary
    assert not lab.did("destroy", "snapshot-revert") and lab.get()["state"] == "running"


@pytest.mark.parametrize("device, named", [
    ("<hostdev mode='subsystem' type='usb'><source/></hostdev>", "<hostdev>"),
    ("<interface type='hostdev'><source/></interface>", "<interface type='hostdev'>"),
    ("<filesystem type='mount'><source dir='/srv/x'/><target dir='x'/></filesystem>", "<filesystem>"),
    ("<memory model='nvdimm'><source><path>/vm/nv.img</path></source></memory>", "<memory>"),
    ("<memory model='virtio-pmem'><source><path>/vm/nv.img</path></source></memory>", "<memory>"),
    ("<shmem name='x'/>", "<shmem>"),
    ("<pstore backend='acpi-erst'><path>/vm/erst</path></pstore>", "<pstore>"),
    ("</devices><q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-drive'/>"
     "</q:commandline><devices>", "<qemu:commandline>"),
])
def test_libvirt_session_refused_for_devices_that_keep_writes(lab, device, named):
    lab.set(xml=XML.replace("<interface", device + "<interface", 1))
    r = utm.vm_start("win", disposable=True)
    assert not r.ok and named in r.summary and not lab.did(*CHANGING)
    assert utm.vm_start("win").ok                                        # a normal session keeps writes anyway


def test_libvirt_session_allows_devices_that_keep_nothing(lab):
    lab.set(xml=XML.replace("<interface", "<filesystem type='mount'><source dir='/srv/x'/><target dir='x'/><readonly/>"
                            "</filesystem><memory model='dimm'><target/></memory><interface", 1))
    assert utm.vm_start("win", disposable=True).ok


@pytest.mark.parametrize("command", ["snapshot-revert", "define"])
def test_libvirt_session_interrupted_restore_is_noticed_before_the_next_start(lab, monkeypatch, command):
    lab.set(xml=XML.replace("network='lab'", "network='internet'"))
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(xml=XML, disk={DISK: "infected"})
    real = _libvirt._exec

    def dies(args, timeout):
        if args[0] == command:
            raise KeyboardInterrupt
        return real(args, timeout)
    with monkeypatch.context() as m:
        m.setattr(_libvirt, "_exec", dies)
        with pytest.raises(KeyboardInterrupt):
            utm.vm_snapshot("restore", "win", name="clean")
    kept, = os.scandir(_libvirt._PENDING)
    assert kept.stat().st_mode & 0o777 == 0o600
    before = lab.did(*CHANGING)
    for r in (utm.vm_start("win"), utm.vm_start("win", disposable=True), utm.vm_revert("win"),
              utm.vm_snapshot("create", "win", name="b"), utm.vm_snapshot("delete", "win", name="clean")):
        assert not r.ok and "restore of win11 did not finish" in r.summary and kept.path in r.summary
    assert lab.did(*CHANGING) == before
    lab.set(fail="snapshot-revert")                                      # a failed retry does not clear it
    assert not utm.vm_snapshot("restore", "win", name="clean").ok
    assert not utm.vm_start("win").ok
    lab.set(fail=None)
    assert utm.vm_snapshot("restore", "win", name="clean").ok            # the way out: restore again
    s = lab.get()
    assert s["disk"] == {DISK: "saved"} and "network='lab'" in s["xml"] and "internet" not in s["xml"]
    assert not os.listdir(_libvirt._PENDING) and utm.vm_start("win").ok


def test_libvirt_session_a_restore_that_timed_out_blocks_the_next_start(lab, monkeypatch):
    assert utm.vm_snapshot("create", "win", name="clean").ok
    real = _libvirt._exec
    with monkeypatch.context() as m:
        m.setattr(_libvirt, "_exec", lambda args, timeout: (None, "", "virsh did not finish in 600s")
                  if args[0] == "snapshot-revert" else real(args, timeout))
        r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "600s" in r.summary and "restore of win11 did not finish" in r.summary
    assert not utm.vm_start("win").ok


def test_libvirt_session_a_restore_that_failed_cleanly_does_not_block_a_start(lab):
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(fail="snapshot-revert")
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "went wrong" in r.summary
    assert utm.vm_start("win").ok


DISK2 = "/vm/data.qcow2"
TWO_DISKS = XML.replace("<interface", f"<disk type='file' device='disk'><driver name='qemu' type='qcow2'/>"
                        f"<source file='{DISK2}'/><target dev='sdc' bus='sata'/></disk><interface", 1)


def test_libvirt_session_a_restore_that_failed_half_way_blocks_the_next_start(lab, monkeypatch):
    lab.set(xml=TWO_DISKS, disk={DISK: "saved", DISK2: "saved"})
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(disk={DISK: "infected", DISK2: "infected"})
    real = _libvirt._exec

    def half(args, timeout):                                             # measured on libvirt 12.0.0
        if args[0] == "snapshot-revert":
            lab.set(disk={DISK: "saved", DISK2: "infected"})
            return 1, "", "error: Failed to revert snapshot clean"
        return real(args, timeout)
    with monkeypatch.context() as m:
        m.setattr(_libvirt, "_exec", half)
        r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "Failed to revert" in r.summary and "half restored" in r.summary
    for r in (utm.vm_start("win"), utm.vm_start("win", disposable=True), utm.vm_revert("win")):
        assert not r.ok and "restore of win11 did not finish" in r.summary
    assert not lab.did("start", "create")
    assert utm.vm_snapshot("restore", "win", name="clean").ok
    assert lab.get()["disk"] == {DISK: "saved", DISK2: "saved"} and utm.vm_start("win").ok


@pytest.mark.parametrize("xml, rc, error", [
    (XML.replace("format='raw'>" + NVRAM, "format='qcow2'>" + NVRAM), 1, "error: Failed to revert"),
    (XML, 1, "error: Disconnected from qemu:///system due to end of file"),
    (XML, -9, "")])
def test_libvirt_session_a_restore_whose_error_leaves_doubt_blocks_the_next_start(lab, monkeypatch, xml, rc, error):
    lab.set(xml=xml)
    assert utm.vm_snapshot("create", "win", name="clean").ok
    real = _libvirt._exec
    with monkeypatch.context() as m:
        m.setattr(_libvirt, "_exec", lambda args, timeout: (rc, "", error)
                  if args[0] == "snapshot-revert" else real(args, timeout))
        assert not utm.vm_snapshot("restore", "win", name="clean").ok
    assert not utm.vm_start("win").ok


def test_libvirt_session_restore_over_a_managed_save_is_refused_and_does_not_block_the_vm(lab):
    lab.set(xml=TWO_DISKS, disk={DISK: "saved", DISK2: "saved"})
    assert utm.vm_snapshot("create", "win", name="clean").ok
    lab.set(managed_save=True)
    r = utm.vm_snapshot("restore", "win", name="clean")
    assert not r.ok and "managed save" in r.summary and not lab.did("snapshot-revert")
    lab.set(managed_save=False)
    assert utm.vm_start("win").ok
