# UTM power & disposable sessions — `labhand.utm`

Runs `utmctl` on the Mac, not over SSH. Moved here from `CLAUDE.md` (2026-11-23) with the same facts.

Needs `<NAME>_UTM_VM` in the inventory. Refuses to stop a host with a RUNNING job.
| call | does |
|---|---|
| `vm_status(host)` | `started` / `stopped` / ... of the host's UTM VM. |
| `vm_start(host, disposable=False, timeout=300)` | start; `disposable=True` = every disk write of the session is discarded at stop. Waits for SSH. |
| `vm_stop(host, how="request", timeout=180)` | `request`: clean shutdown (guest asked over SSH + ACPI), fails rather than forcing; `force` (after `sync`), `kill`. |
| `vm_revert(host)` | stop + start a fresh disposable session on the saved disk. |
| `vm_snapshot(action, host, name)` | `list/create/restore/delete` over `utmctl snapshot` once UTM >= 5.0.6 (+ macOS 26 for QEMU); refused with that reason before; restore/delete only labhand's own snapshots. |
A clean stop needs the guest: Windows `shutdown /s`; Kali ignores the ACPI button
(xfce) and shuts down through its passwordless `sudo -n /usr/bin/systemctl poweroff`
rule (`/etc/sudoers.d/labhand-power`, exact line and install steps in
`docs/LAB-ISOLATION.md`). `vm_revert` powers off only a disposable session labhand started in
the guest's current boot; a successful stop forgets the session, so any session labhand
did not start counts as unknown and gets the clean request. Windows after a restart sits at the logon screen until someone logs on,
and the `win_*` GUI tools need that logon.
