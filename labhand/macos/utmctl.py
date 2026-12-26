# -*- coding: utf-8 -*-
"""labhand.macos.utmctl — the UTM backend of labhand.utm.

Runs `utmctl` LOCALLY on the Mac that hosts UTM (utmctl does not work from an SSH
session). A host's UTM VM name comes from the inventory (<NAME>_UTM_VM, labhand.hosts).
labhand.utm imports this module on the first call that needs it and is the one seam: calls
between these functions go through `utm.<name>`, so a test patches labhand.utm only.

Measured 2026-11-14 on this Mac (UTM 4.7.4, macOS 15.5): utmctl has no snapshot
subcommand. UTM 5.0.6 added `utmctl snapshot`; QEMU-backend snapshots also need
macOS 26 (Apple-Virtualization ones macOS 27). snapshot_* below detect the subcommand
from `utmctl --help` and return a clear refusal until it exists; afterwards they call
it, and restore/delete only touch snapshots labhand itself created.
"""
import os
import platform
import shutil
import subprocess

from .. import utm
from . import _utm_launchd

UTMCTL_DEFAULT = "/Applications/UTM.app/Contents/MacOS/utmctl"
SNAPSHOT_NEEDS = ("utmctl snapshot needs UTM >= 5.0.6 and, for a QEMU VM, macOS 26 "
                  "(Apple-Virtualization VMs: macOS 27)")


def utmctl_path():
    """$LABHAND_UTMCTL, else utmctl inside UTM.app, else utmctl on PATH, else None."""
    for p in (os.environ.get("LABHAND_UTMCTL"), UTMCTL_DEFAULT, shutil.which("utmctl")):
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


AUTOMATION_DENIED = ("macOS refused utmctl's Apple Events to UTM (OSStatus -1743), so utmctl sees no VM at all. "
                     "macOS charges them to the RESPONSIBLE process of the caller's tree (e.g. /usr/local/bin/node "
                     "under Desktop Commander / ccbridge), not to Terminal or Claude; a hardened app without the "
                     "apple-events entitlement is denied with no prompt, so no Automation grant helps. labhand runs "
                     "utmctl as a launchd job (launchctl bootstrap gui/<uid>) to avoid this; that route was "
                     "unavailable (no GUI session such as SSH, LABHAND_UTM_LAUNCHD=0, launchctl failed) or refused too. "
                     "Fix: call labhand from the logged-in GUI session, or from Terminal.app; if tccd names "
                     "responsible=com.utmapp.utmctl, allow utmctl > UTM in System Settings > Privacy & Security > "
                     "Automation. Diagnose: `/usr/bin/log show --last 30s --style compact --predicate 'process == \"tccd\"' "
                     "| grep -i appleevents` right after utmctl (macos/docs/UTM.md). utmctl said: ")


def _run_utmctl(exe, args, timeout):
    """(rc, output) of utmctl: as a launchd job first (see labhand.macos._utm_launchd), else a direct call."""
    via_launchd = _utm_launchd.run(exe, args, timeout)
    if via_launchd is not None and "-1743" not in (via_launchd[1] or ""):
        return via_launchd
    direct = utm._run_direct(exe, args, timeout)     # route unavailable, or refused (-1743): try a direct call
    if via_launchd is not None and (direct[0] is None or "-1743" in direct[1]):
        return via_launchd
    return direct


def _run_direct(exe, args, timeout):
    try:
        p = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"utmctl {' '.join(args)} did not finish in {timeout}s"
    except OSError as e:
        return None, f"utmctl could not run: {e}"
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def _utmctl(args, timeout=60):
    """(rc, combined output) of `utmctl <args>`; rc None = could not run / timed out."""
    exe = utm.utmctl_path()
    if exe is None:
        return None, ("utmctl not found (UTM.app not installed, or set LABHAND_UTMCTL); "
                      f"labhand runs it locally on the UTM host, this is {platform.system()}")
    rc, out = utm._run_utmctl(exe, args, timeout)
    # Measured 2026-11-15 from a process without Automation permission (Desktop Commander under the Claude
    # app): `utmctl status <vm>` says only "Virtual machine not found"; `utmctl list` shows the cause,
    # "OSStatus error -1743", and an empty list. Name the cause instead of a missing VM.
    if rc is not None and "-1743" not in out and "not found" in out.lower() and args[:1] != ["list"]:
        _, listed = utm._run_utmctl(exe, ["list"], 30)
        if listed and "-1743" in listed:
            return (rc or 1), AUTOMATION_DENIED + out
    if rc is not None and "-1743" in out:
        return (rc or 1), AUTOMATION_DENIED + out
    return rc, out


def snapshots_supported():
    """(True, "") if this utmctl has a snapshot subcommand, else (False, why)."""
    rc, out = utm._utmctl(["--help"], timeout=30)
    if rc is None:
        return False, out
    if any(line.strip().startswith("snapshot") for line in out.splitlines()):
        return True, ""
    ver = utm._utmctl(["version"], timeout=30)[1].strip() or "?"
    mac = platform.mac_ver()[0] or platform.system()
    return False, f"{SNAPSHOT_NEEDS}; this Mac has UTM {ver} on macOS {mac} (no snapshot subcommand)"
