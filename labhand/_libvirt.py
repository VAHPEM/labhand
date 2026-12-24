# -*- coding: utf-8 -*-
"""labhand._libvirt — the libvirt backend of labhand.utm: one `virsh` call per action.

labhand.utm keeps the flow (job checks, clean-shutdown rules, sessions, snapshot registry)
and calls this module for a host whose VM name is a `Domain`. `virsh` gets its arguments as
a list, never through a shell. The connection is $LABHAND_LIBVIRT_URI, default qemu:///system.

Disposable session. `virsh create` boots an EDITED COPY of the saved definition: libvirt
starts a stopped persistent domain from the given XML and goes back to the saved definition
when it stops, so nothing is redefined. In the copy
  * every writable disk is `<transient/>`: libvirt puts a qcow2 overlay over it at boot and
    deletes the overlay at stop; the saved image is only read;
  * the UEFI variables go to a session file that `--reset-nvram` rewrites from the saved ones
    at each start: the guest keeps its boot entries, and what it changes is dropped.
The TPM state is NOT covered: libvirt keeps it per domain UUID, and copying it needs root.

Snapshots are internal qcow2 snapshots of a stopped VM: no overlay chain to manage, and they
can be restored any number of times. libvirt SKIPS a disk that is not qcow2 and still reports
success, so the disks are checked here first. Its revert also brings back the VM settings of
the snapshot's time (an old network included); restore puts the current settings back, and
keeps them in a file meanwhile: while that file exists, labhand does not start the VM (`pending`).

Read in the libvirt 12.0.0 sources (qemu_snapshot.c, qemu_process.c, virdomainobjlist.c);
measured on a real UEFI + TPM VM without an OS. docs/LIBVIRT.md has the details and the limits.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

DEFAULT_URI = "qemu:///system"
SNAPSHOT_MARK = "created by labhand"        # the snapshot's description; checked before restore / delete
_PENDING = os.path.join(os.path.expanduser("~"), ".labhand", "libvirt-restore")    # a file per unfinished restore
_QEMU_NS = "http://libvirt.org/schemas/domain/qemu/1.0"
ET.register_namespace("qemu", _QEMU_NS)

# `virsh domstate` -> the words labhand.utm uses for a UTM VM; anything else is passed on as is.
_STATES = {"running": "started", "idle": "started", "blocked": "started", "shut off": "stopped",
           "in shutdown": "stopping", "pmsuspended": "suspended"}
# virsh's words for a connection that broke during a call (not one that was never made).
_LOST = re.compile(r"end of file|disconnected from|connection reset|broken pipe|socket is closed|"
                   r"cannot (recv|write) data|keepalive", re.I)


class Domain(str):
    """The name of a VM that runs in libvirt (a plain str is a UTM VM name)."""


class Refused(Exception):
    """labhand will not do this; the message says why."""


def uri():
    return os.environ.get("LABHAND_LIBVIRT_URI", "").strip() or DEFAULT_URI


def key(dom):
    """The name of `dom` in labhand's state files (never equal to a UTM VM's)."""
    return f"libvirt {uri()} {dom}"


def _group_hint():
    """What to do about a refused connection, from the user's groups."""
    import grp                              # Unix only, like virsh
    try:
        g = grp.getgrnam("libvirt")
    except KeyError:
        return "there is no `libvirt` group here: is the libvirt daemon installed?"
    user = os.environ.get("USER", "")
    if g.gr_gid in os.getgroups():
        return "this process is in the `libvirt` group, so check the daemon's socket and polkit rules"
    if user in g.gr_mem:
        return ("this user is in the `libvirt` group, but this session started before that: log out and in "
                "again (and restart the labhand MCP server)")
    return "add the user to the `libvirt` group (sudo usermod -aG libvirt \"$USER\"), then log out and in again"


def _explain(out):
    """virsh's connection errors with the cause and the fix in front; other output unchanged."""
    low = out.lower()
    if "failed to connect to the hypervisor" not in low:
        return out
    if any(s in low for s in ("permission denied", "authentication", "polkit", "access denied")):
        return f"no permission to use libvirt at {uri()}: {_group_hint()}. virsh said: {out}"
    return (f"the libvirt daemon does not answer at {uri()}: check `systemctl status libvirtd.socket "
            f"libvirtd` (or virtqemud.socket) and LABHAND_LIBVIRT_URI. virsh said: {out}")


def _exec(args, timeout):
    """(rc, stdout, error text); rc None = could not run / timed out."""
    exe = shutil.which("virsh")
    if exe is None:
        return None, "", "virsh not found on PATH (Debian/Ubuntu: apt install libvirt-clients)"
    try:
        # A session of its own: with no terminal, polkit cannot stop to ask for a password.
        p = subprocess.run([exe, "-c", uri(), *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, start_new_session=True,
                           env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired:
        return None, "", (f"virsh {args[0]} did not finish in {timeout}s: the libvirt daemon at {uri()} "
                          "may hang (systemctl status libvirtd)")
    except OSError as e:
        return None, "", f"virsh could not run: {e}"
    return p.returncode, p.stdout or "", _explain((p.stderr or "").strip())


def virsh(args, timeout=60):
    """(rc, combined output) of `virsh <args>`."""
    rc, out, err = _exec(args, timeout)
    return rc, "\n".join(s for s in (out.strip(), err) if s)


def _read(args):
    """stdout of a virsh query; Refused with virsh's error when it fails."""
    rc, out, err = _exec(args, 30)
    if rc != 0:
        raise Refused(f"virsh {args[0]} failed: {err or out.strip()}")
    return out


def _with_file(command, text, extra=(), timeout=90):
    """Run `virsh <command> --file <temp file holding text>` (mode 0600: the XML can hold a password)."""
    fd, path = tempfile.mkstemp(prefix="labhand-", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        return virsh([command, "--file", path, *extra], timeout)
    finally:
        os.unlink(path)


def status(dom):
    """(state, output) in labhand.utm's words; (None, error) when virsh fails."""
    rc, out, err = _exec(["domstate", "--domain", dom], 30)
    if rc != 0:
        return None, err or out.strip()
    word = out.strip().lower()
    return _STATES.get(word, word), out.strip()


def _saved_xml(dom):
    return _read(["dumpxml", "--domain", dom, "--inactive", "--security-info"])


def _refuse_managed_save(dom):
    if re.search(r"^Managed save:\s+yes", _read(["dominfo", "--domain", dom]), re.M):
        raise Refused(f"{dom} has a saved memory state (managed save) that belongs to its disk as it is now; "
                      "start it and shut it down cleanly first, or drop that state (virsh managedsave-remove)")


def _writable_disks(root):
    """The <disk> elements a guest can write to."""
    return [d for d in root.findall("./devices/disk")
            if d.get("device", "disk") != "cdrom" and d.find("readonly") is None]


def _disk_name(disk):
    target = disk.find("target")
    return target.get("dev", "?") if target is not None else "?"


def _refuse_kept_writes(root):
    """Refuse a definition with a device, other than a disk, whose writes outlive the session."""
    found = [f"<{tag}>" for tag in ("hostdev", "shmem", "pstore") if root.find(f"./devices/{tag}") is not None]
    if any(i.get("type") == "hostdev" for i in root.findall("./devices/interface")):
        found.append("<interface type='hostdev'>")
    if any(f.find("readonly") is None for f in root.findall("./devices/filesystem")):
        found.append("writable <filesystem>")
    if any(m.get("model") in ("nvdimm", "virtio-pmem") or m.find("./source/path") is not None
           for m in root.findall("./devices/memory")):
        found.append("file-backed <memory>")
    if root.find(f"{{{_QEMU_NS}}}commandline/{{{_QEMU_NS}}}arg") is not None:
        found.append("<qemu:commandline>")
    if found:
        raise Refused(f"the VM has {', '.join(found)}: what the guest writes there can outlive a disposable session; "
                      "remove it from the definition first (virsh edit)")


def _nvram_file(nvram):
    """The local file an <nvram> element names, or None."""
    if nvram.get("type", "file") != "file":
        return None
    source = nvram.find("source")
    return source.get("file") if source is not None else (nvram.text or "").strip()


def _session_nvram(path):
    """The session's UEFI variable file, beside the saved one. It keeps the `_VARS.fd` ending:
    Ubuntu's AppArmor rules for QEMU allow that pattern."""
    head, base = os.path.split(path)
    new = re.sub(r"(_VARS[^/]*)$", r".labhand-session\1", base)
    return os.path.join(head, new if new != base else base + ".labhand-session")


def session_xml(xml):
    """The definition of a disposable session, made from the saved one."""
    root = ET.fromstring(xml)
    _refuse_kept_writes(root)
    for d in _writable_disks(root):
        source = d.find("source")
        if (d.get("type") != "file" or d.get("device", "disk") != "disk" or d.find("shareable") is not None
                or source is None or not source.get("file")):
            raise Refused(f"disk {_disk_name(d)} cannot be made disposable: libvirt discards writes only for a "
                          "disk with type='file', device='disk' that is not shareable; detach it or change it")
        if d.find("transient") is None:
            ET.SubElement(d, "transient")
    osel = root.find("os")
    loader, nvram = osel.find("loader"), osel.find("nvram")
    uefi = osel.get("firmware") == "efi" or (loader is not None and loader.get("type") == "pflash")
    if uefi and not (loader is not None and loader.get("stateless") == "yes"):
        saved = _nvram_file(nvram) if nvram is not None else None
        if not saved or loader is None or not (loader.text or "").strip():
            raise Refused("this UEFI VM names no loader and no UEFI variable file in its definition, so a session "
                          "could change the saved variables; start it once normally, or set <loader> and <nvram>")
        fmt = nvram.get("format", "raw")
        osel.remove(nvram)
        new = ET.Element("nvram", template=saved, templateFormat=fmt, format=fmt)
        new.text = _session_nvram(saved)
        osel.insert(list(osel).index(loader) + 1, new)
        # The saved definition already names the chosen loader. With automatic selection left on,
        # libvirt would refuse a template its firmware list does not know.
        osel.attrib.pop("firmware", None)
        for fw in osel.findall("firmware"):
            osel.remove(fw)
    return ET.tostring(root, encoding="unicode")


def _pending_path(dom):
    return os.path.join(_PENDING, hashlib.sha256(key(dom).encode()).hexdigest()[:16] + ".json")


def _pending_settings(dom):
    """The VM settings an unfinished restore still has to put back, or None."""
    path = _pending_path(dom)
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)["xml"]
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refused(f"cannot read the record of an unfinished restore of {dom}, {path}: {e}") from e


def _write_pending(dom, name, xml):
    """Keep `xml` until the restore is finished (mode 0600: it can hold a password)."""
    os.makedirs(_PENDING, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=_PENDING)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"vm": key(dom), "snapshot": name, "xml": xml}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, _pending_path(dom))
    except BaseException:
        os.unlink(tmp)
        raise


def pending(dom):
    """Why `dom` must not start now: a restore of it did not finish. "" = it may."""
    path = _pending_path(dom)
    if not os.path.exists(path):
        return ""
    return (f"a snapshot restore of {dom} did not finish: its disks may be half restored and its network the old one. "
            "Run vm_snapshot('restore') again, which also puts the VM settings back. They are kept in "
            f"{path}; delete it only after checking the VM by hand (docs/LIBVIRT.md)")


def start(dom, disposable):
    """(rc, output): boot the VM normally, or as a disposable session."""
    why = pending(dom)
    if why:
        return 1, why
    if not disposable:
        return virsh(["start", "--domain", dom], 90)
    try:
        _refuse_managed_save(dom)
        xml = session_xml(_saved_xml(dom))
    except Refused as e:
        return 1, str(e)
    return _with_file("create", xml, ["--reset-nvram"])


def stop(dom, how):
    """(rc, output). request: ACPI / guest agent shutdown; force: end QEMU with SIGTERM only, so it
    writes its caches out; kill: SIGKILL if it does not end."""
    if how == "request":
        return virsh(["shutdown", "--domain", dom])
    rc, out = virsh(["destroy", "--domain", dom] + (["--graceful"] if how == "force" else []))
    if rc != 0 and status(dom)[0] == "stopped":     # the guest went down by itself just before
        rc = 0
    return rc, out


def _refuse_unless_stopped(dom, action):
    st, out = status(dom)
    if st is None:
        raise Refused(out)
    if st != "stopped":
        raise Refused(f"{dom} is {st}; stop it first (vm_stop) - labhand can {action} a libvirt snapshot only "
                      "of a stopped VM")


def _own_snapshot(dom, name):
    """The parsed snapshot; Refused unless labhand made it."""
    root = ET.fromstring(_read(["snapshot-dumpxml", "--domain", dom, "--snapshotname", name]))
    if (root.findtext("description") or "").strip() != SNAPSHOT_MARK:
        raise Refused(f"snapshot {name!r} of {dom} was not created by labhand; labhand only restores or deletes "
                      "its own snapshots")
    return root


def _refuse_other_disks(dom, name, snap, now):
    """Refuse unless the snapshot covers exactly the writable disks the VM has now: a disk it does not
    know would come back unrestored, and one the VM no longer has would be overwritten. Returns the
    definition of the snapshot's time."""
    then = snap.find("inactiveDomain")
    if then is None:
        then = snap.find("domain")
    if then is None:
        raise Refused(f"snapshot {name!r} of {dom} does not say which disks it covers")
    covered = {d.get("name") for d in snap.findall("./disks/disk") if d.get("snapshot") == "internal"}

    def disks(root):
        out = set()
        for d in _writable_disks(root):
            source, driver = d.find("source"), d.find("driver")
            out.add((_disk_name(d), source.get("file", "?") if source is not None else "?",
                     driver.get("type", "?") if driver is not None else "?"))
        return out

    def show(some):
        return ", ".join(f"{target} ({path}, {fmt})" for target, path, fmt in sorted(some))

    old, new = {d for d in disks(then) if d[0] in covered}, disks(now)
    if old != new:
        raise Refused(f"nothing restored: the disks of {dom} are not those of snapshot {name!r}."
                      + (f" Not in the snapshot: {show(new - old)}." if new - old else "")
                      + (f" Only in the snapshot: {show(old - new)}." if old - new else "")
                      + " Give the VM the snapshot's disks again (virsh edit), then restore")
    return then


def _create(dom, name):
    _refuse_unless_stopped(dom, "create")
    _refuse_managed_save(dom)
    root = ET.fromstring(_saved_xml(dom))
    disks = _writable_disks(root)
    if not disks:
        raise Refused(f"{dom} has no writable disk")
    for d in disks:
        driver = d.find("driver")
        if (d.get("type") != "file" or d.get("device", "disk") != "disk" or driver is None
                or driver.get("type") != "qcow2" or d.get("snapshot", "internal") != "internal"):
            raise Refused(f"disk {_disk_name(d)} would be left out of the snapshot: every writable disk must be a "
                          "qcow2 file without snapshot='no' / 'external'")
    rc, out = virsh(["snapshot-create-as", "--domain", dom, "--name", name, "--description", SNAPSHOT_MARK], 600)
    nvram = root.find("./os/nvram")
    if rc == 0 and nvram is not None and nvram.get("format", "raw") != "qcow2":
        out += "\nnote: the UEFI variables are not in this snapshot (their file is raw, not qcow2)"
    return rc, out


def _power_off_for_restore(dom, jobs_checked):
    st, out = status(dom)
    if st is None:
        raise Refused(out)
    if st not in ("stopped", "started"):    # labhand.utm looks for running jobs only in a started VM
        raise Refused(f"{dom} is {st}; resume it or stop it first")
    if st == "started":                     # its disk is about to be replaced: nothing to save
        if not jobs_checked:
            raise Refused(f"{dom} was started meanwhile and its jobs were not checked; nothing restored, try again")
        rc, out = virsh(["destroy", "--domain", dom])
        deadline = time.monotonic() + 30
        while status(dom)[0] != "stopped":
            if time.monotonic() >= deadline:
                raise Refused(f"{dom} did not power off, nothing restored: {out}")
            time.sleep(1)


def _nothing_changed(rc, out, now):
    """Whether a failed snapshot-revert surely left every image as it was. libvirt restores one image
    after the other, so an error with several can come after the first; and a lost connection or a
    killed virsh says nothing about what the daemon did."""
    nvram = now.find("./os/nvram")
    images = len(_writable_disks(now)) + (nvram is not None and nvram.get("format", "raw") == "qcow2")
    return images == 1 and rc > 0 and not _LOST.search(out)


def _restore(dom, name, jobs_checked):
    snap = _own_snapshot(dom, name)
    unfinished = _pending_settings(dom)     # then the current definition may be the snapshot's, not today's
    settings = unfinished or _saved_xml(dom)
    now = ET.fromstring(settings)
    then = _refuse_other_disks(dom, name, snap, now)
    _refuse_managed_save(dom)               # libvirt refuses it too, but after the record is written
    _power_off_for_restore(dom, jobs_checked)
    if not unfinished:
        _write_pending(dom, name, settings)
    rc, out = virsh(["snapshot-revert", "--domain", dom, "--snapshotname", name], 600)
    if rc is None:                          # only virsh was stopped: the daemon may still be at it
        return 1, f"{out}. {pending(dom)}"
    try:
        changed = _saved_xml(dom) != settings
    except Refused:
        changed = True
    if changed:
        drc, dout = _with_file("define", settings)
        if drc != 0:
            return 1, (f"the VM settings of {dom} are now those of the snapshot's time and could not be put back: "
                       f"check its network before any start (docs/LIBVIRT.md). Restore again to retry; the settings "
                       f"are kept in {_pending_path(dom)}. virsh define said: {dout}; snapshot-revert said: {out}")
    # A failed retry does not finish the earlier restore, whatever its own error.
    if rc == 0 or (not unfinished and not changed and _nothing_changed(rc, out, now)):
        os.unlink(_pending_path(dom))
    else:
        out += f". {pending(dom)}"
    new, old = now.find("./os/nvram"), then.find("./os/nvram")
    if rc == 0 and new is not None and (old is None or _nvram_file(old) != _nvram_file(new)
                                        or {old.get("format", "raw"), new.get("format", "raw")} != {"qcow2"}):
        out += "\nnote: the UEFI variables were not restored (they are not in this snapshot)"
    return rc, out


def snapshot(dom, action, name=None, jobs_checked=False):
    """(rc, output) of list | create | restore | delete. jobs_checked: the caller saw the VM running
    and found no labhand job in it; without that, restore does not power the VM off."""
    try:
        if action == "list":
            return virsh(["snapshot-list", "--domain", dom])
        if name.isdigit():
            raise Refused(f"snapshot name {name!r}: a name of digits only is read as a snapshot ID inside the disk "
                          "image and could pick another snapshot; use a name with a letter")
        if action == "restore":
            return _restore(dom, name, jobs_checked)
        why = pending(dom)
        if why:
            raise Refused(why)
        if action == "create":
            return _create(dom, name)
        _refuse_unless_stopped(dom, "delete")
        _own_snapshot(dom, name)
        return virsh(["snapshot-delete", "--domain", dom, "--snapshotname", name], 600)
    except Refused as e:
        return 1, str(e)
