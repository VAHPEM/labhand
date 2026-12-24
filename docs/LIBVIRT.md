# libvirt power & disposable sessions — `labhand.utm` on a Linux host

`vm_status`, `vm_start`, `vm_stop`, `vm_revert` and `vm_snapshot` work for a VM in libvirt with the same
calls, results and refusals as for UTM (`docs/UTM.md`). `labhand/utm.py` keeps the one flow (job checks,
clean stop, sessions, own snapshots only); `labhand/_libvirt.py` runs `virsh` on this machine, arguments
as a list, no shell. Network, clipboard, USB: `docs/LAB-ISOLATION.md`, libvirt part.
To build Kali and Windows 11 machines from nothing: `docs/LAB-SETUP.md`.

## Set up

```bash
sudo apt install libvirt-clients             # virsh
sudo usermod -aG libvirt "$USER"             # then log out and in; restart a running labhand-mcp too
virsh -c qemu:///system list --all           # must list the VMs without asking for a password
```

In `.env`:

```bash
WINDOWS_LIBVIRT_VM=win11                     # the domain name; instead of WINDOWS_UTM_VM
# LABHAND_LIBVIRT_URI=qemu:///system         # the default
```

One host has one backend: both `<NAME>_LIBVIRT_VM` and `<NAME>_UTM_VM` set is an error that names the
host (and, like any inventory error, stops every tool until it is fixed). A domain name made of digits
only is refused, because `virsh` would read it as a domain id.

The VM itself needs:
- every writable disk a **qcow2 file** (`type='file'`, `device='disk'`, not shareable);
- in a Windows guest an SSH server; in a linux guest the sudo rule for poweroff (`docs/LAB-ISOLATION.md`);
- better with **qcow2 UEFI variables**, so that snapshots include them. libvirt 12.0.0 does not make that
  file from Ubuntu's raw template (`conversion of the nvram template to another target format is not
  supported`), so make it once, with the VM off, then name it in `virsh edit`:

```bash
sudo qemu-img convert -f raw -O qcow2 /usr/share/OVMF/OVMF_VARS_4M.ms.fd /var/lib/libvirt/qemu/nvram/win11-q_VARS.fd
# in <os>, beside an explicit <loader>:  <nvram format='qcow2'>/var/lib/libvirt/qemu/nvram/win11-q_VARS.fd</nvram>
```

  For an installed VM convert its own current variable file, not the template: it holds the boot entries.

## What each call does

| call | virsh |
|---|---|
| `vm_status(host)` | `domstate`, in the UTM words: running = `started`, shut off = `stopped`, pmsuspended = `suspended`, in shutdown = `stopping`; others as they are. |
| `vm_start(host)` | `start`, then waits for SSH. |
| `vm_start(host, disposable=True)` | `create` of an edited copy of the saved definition (below), then waits for SSH. |
| `vm_stop(host)` | `request`: the guest is asked over SSH, plus `shutdown`; never forces. `force`: `sync` in a linux guest, then `destroy --graceful` (QEMU writes its caches out). `kill`: `destroy`. |
| `vm_revert(host)` | stop, then a new disposable session. Powers off only a disposable session labhand started in the guest's current boot; any other gets the clean request. |
| `vm_snapshot(action, host, name)` | `list` / `create` / `restore` / `delete` = `snapshot-list` / `-create-as` / `-revert` / `-delete`. |

A RUNNING labhand job blocks stop, revert and restore, as for UTM.

## Disposable session: transient disks

`virsh create` boots a stopped VM from the XML it is given and returns to the saved definition when the
VM stops. labhand passes a copy with two changes:

1. **`<transient/>` on every writable disk.** libvirt puts a qcow2 overlay (`<disk>.TRANSIENT-<vm>`)
   over the disk at boot and deletes it at stop. The saved image is only read. An overlay left by a
   host crash is replaced at the next session.
2. **A session copy of the UEFI variables** (`<vm>.labhand-session_VARS.fd`, beside the saved file),
   written again from the saved ones at every start (`--reset-nvram`). The guest boots with its own boot
   entries; a changed boot order or Secure Boot variable does not survive. The file stays after the
   session; `virsh undefine --nvram` does not know it, so delete it by hand when you remove the VM.

labhand refuses the session, and names the cause, when the definition has something whose writes outlive
it: a block, network or shareable disk, a writable floppy, a UEFI VM that names no variable file, a saved
memory state (managed save), a host device (`<hostdev>`, `<interface type='hostdev'>`), a `<filesystem>`
without `<readonly/>`, a file-backed `<memory>` (nvdimm, virtio-pmem), `<shmem>`, `<pstore>`, or
`<qemu:commandline>` arguments (labhand cannot tell what they add). **Not covered:** the TPM (below), and
a USB device that someone redirects into the running guest (`<redirdev>`: `docs/LAB-ISOLATION.md` removes it).

Why this and not another way, for a UEFI + TPM Windows 11 guest:

| way | why not |
|---|---|
| external snapshot, thrown away after | changes the saved definition to point at the overlay; a crash in between leaves the VM on it |
| labhand's own overlay file with `qemu-img` | needs write access to the image directory (root) and its own cleanup |
| internal snapshot, then revert | the saved disk IS written during the session |
| `<transient/>` in the saved definition | then no session could ever keep an installed tool |

**Limit: the TPM is not reverted.** libvirt keeps the emulated TPM's state per VM and only root can copy
it, so what a session writes into the TPM stays. Turn BitLocker / device encryption **off** in the guest
(`manage-bde -off C:`): otherwise the TPM and the saved disk can disagree, and Windows then asks for the
recovery key.

## Snapshots: internal, VM off

`create` and `delete` need the VM stopped. Internal qcow2 snapshots stay inside the image file: no chain
of overlays, any number of restores, and disposable sessions keep working on top.

- **Only qcow2 disks.** libvirt skips any other disk and still reports success, so labhand checks first
  and refuses a snapshot that would leave a disk out.
- **No name of digits only.** Inside the image a number is matched against the snapshot IDs (1, 2, 3...)
  first, so `1` could restore another snapshot. labhand refuses such a name.
- **Restore needs the same disks.** If the VM's writable disks (target, file, format) are not exactly those
  in the snapshot, restore refuses, names them and changes nothing: an added disk would stay as the sample
  left it. Take a new snapshot after adding or moving a disk.
- **UEFI variables** are included only when their file is qcow2; otherwise `create` and `restore` say in the
  result's `detail` that they are not. The TPM state is never included.
- **Restore keeps today's VM settings.** libvirt's revert also brings back the settings of the snapshot's
  time, which could put a guest back on a network with Internet. labhand reads the current definition
  before and defines it again after. If that fails, the call fails and says to check the network first.
- **An unfinished restore blocks the VM.** Until both steps are done, today's definition is kept in a file
  (mode 0600) under `~/.labhand/libvirt-restore/`. If labhand dies in between, `virsh` hits its time
  limit or the restore fails half way, `vm_start`, `vm_revert` and snapshot `create` / `delete` refuse until
  a `restore` succeeds, which also puts the kept definition back. libvirt restores one image after the
  other, so an error can leave the first restored and the second not. A failed restore therefore blocks the
  VM unless it is known that nothing changed: only one image to restore (one writable disk, UEFI variables
  not qcow2), the VM settings unchanged and the connection to the daemon not lost.
  A VM with a managed save is refused before anything is touched. labhand cannot stop virt-manager or `virsh start` from starting the
  VM in that state: do not start it outside labhand during a restore.
- `restore` powers off a running VM (its disk is replaced anyway), but only one whose jobs it has checked:
  a VM started after that check is refused, and so is one whose state cannot be read or that is paused.
- **Only labhand's own.** `restore` / `delete` need the name in `~/.labhand/utm-snapshots.json` **and** the
  description `created by labhand` on the snapshot.

## When it fails

| message | do |
|---|---|
| `no permission to use libvirt at ...` | join the `libvirt` group, or log out and in if you are in it already (the message says which). |
| `the libvirt daemon does not answer at ...` | `systemctl status libvirtd.socket libvirtd` (or `virtqemud.socket`); check `LABHAND_LIBVIRT_URI`. |
| `virsh ... did not finish in 30s` | the daemon hangs: `journalctl -u libvirtd -n 50`. |
| `a snapshot restore of ... did not finish` | run the restore again. If it can never succeed: check the disks and the network by hand (`virsh edit`), then delete the file the message names. |
| `the disks of ... are not those of snapshot ...` | give the VM the snapshot's disks again (`virsh edit`), or use a newer snapshot. |
| `Failed to open file '..._VARS.fd'` on a disposable start | the VM has never run, so it has no UEFI variables yet: start it once normally. |
| `still 'started' ... after a clean shutdown request` | the guest ignored it; `how="force"` powers it off. |

## What was checked, and what was not

- Read in the libvirt 12.0.0 sources: the overlay's life cycle, `create` over a saved VM, the skipped
  non-qcow2 disk, the settings a revert brings back, the copy of the UEFI variables.
- **Run on real libvirt 12.0.0 / QEMU 10.2.1 with KVM (2026-12-24)**, through the labhand functions, on one
  throwaway VM under `qemu:///session`: q35, Secure Boot UEFI, emulated TPM 2.0, an empty 64 MiB qcow2 disk,
  no network, no OS. SSH and the job check were replaced by stubs; writes were made through the
  emulated disk with QEMU's `qemu-io`. Once with raw and once with qcow2 UEFI variables:

| step | measured |
|---|---|
| normal start, write, `force` stop | the write is in the saved disk; the firmware wrote its variables |
| disposable session, write, revert, write, `force` stop | SHA-256 of the disk and of the UEFI variables unchanged, definition unchanged, no `*.TRANSIENT-*` file left |
| revert | the new session reads the saved data, not the last session's |
| a leftover overlay planted before a session | replaced; `kill` stop; both checksums unchanged |
| `request` stop with no OS to answer | fails after the timeout, VM still running, nothing forced |
| snapshot `create` on a running VM | refused |
| `create` on a stopped VM | in the disk; in the variables too when they are qcow2, else the result says so |
| disposable session on top of a snapshot | both checksums unchanged |
| `restore`, VM stopped and running | the disk content is the snapshot's, today's settings are kept, the VM is off and starts again |
| `restore` / `delete` of a snapshot made with `virsh` | refused |
| `delete` of labhand's own | gone from the list |

  A second VM (BIOS, one or two 8 MiB qcow2 disks), same day, for the restore rules:

| step | measured |
|---|---|
| `restore` with a disk added since, or of a running VM whose jobs were not checked | refused; disks unchanged, the running VM stays up |
| `restore` interrupted before today's definition is back, then start | start refused; the next `restore` puts the definition back |
| `create` with the name `1` | refused |

- `tests/test_libvirt.py`: every rule on this page, with a fake `virsh`.
- **What a real Windows 11 guest still has to show**, on `qemu:///system`:
  - file permissions and AppArmor there (a session daemon runs as you; the system one does not);
  - with the VM off, `sudo sha256sum <disk>`; then `vm_start(host, disposable=True)`, write a file in the
    guest, `vm_stop(host)`: same checksum, no `*.TRANSIENT-*` file beside the disk;
  - Windows boots after a session and after a restore without asking for a recovery key (the TPM is not reverted);
  - the clean `request` stop, the wait for SSH and the job check against the real guest;
  - the time and disk space of a session and a snapshot on a full-size disk.
