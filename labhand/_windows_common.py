# -*- coding: utf-8 -*-
"""labhand._windows_common — helpers shared by the Windows tool modules
(session-1 runner, screenshot snippet, sync to Windows). Callers in the other
windows_* modules look these up as `_wc.<name>` at call time, so patching
`labhand._windows_common.<name>` reaches every caller."""
from . import remote, hosts
from .hosts import workdir as _wd
from .images import _prepare_image


# --- Windows GUI: the interactive desktop (session 1) ------------------------------
# See remote.run_in_session1 for WHY none of this can go through a plain SSH command.

_PS_LIST_WINDOWS = r"""
Get-Process | Where-Object { $_.MainWindowTitle } | Sort-Object ProcessName | ForEach-Object {
  Write-Output ("PROC pid=" + $_.Id + " " + $_.ProcessName + " | " + $_.MainWindowTitle)
}
try {
  Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes -ErrorAction Stop
  $root = [System.Windows.Automation.AutomationElement]::RootElement
  $kids = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
                        [System.Windows.Automation.Condition]::TrueCondition)
  foreach ($k in $kids) {
    $n = $k.Current.Name; $cls = $k.Current.ClassName
    $ct = $k.Current.ControlType.ProgrammaticName -replace "ControlType\.",""
    if ($n -or $cls) { Write-Output ("WIN [" + $ct + "] class=" + $cls + " name=" + $n) }
  }
} catch { Write-Output ("UIA_UNAVAILABLE=" + $_.Exception.Message) }
"""



# SetProcessDPIAware FIRST: a DPI-unaware PowerShell gets VirtualScreen in logical pixels,
# and CopyFromScreen copies only that corner of the physical screen. MEASURED 2026-11-21
# (Windows 11 ARM64 at 200 % scaling, 2640x1650): win_screenshot returned 1320x825 = the
# top-left quarter of the desktop, while win_gui_run (whose body loads UI Automation,
# which made the process DPI-aware, before this snippet) returned the full 2640x1650.
# Guarded so a body that includes the snippet twice does not redefine the type.
_PS_SCREENSHOT = r"""
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
if (-not ("LhDpi.User32" -as [type])) {
  Add-Type -Namespace LhDpi -Name User32 -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'
}
[void][LhDpi.User32]::SetProcessDPIAware()
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.X, $b.Y, 0, 0, $bmp.Size)
$bmp.Save("$S\__SHOT__", [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output ("SCREEN " + $b.Width + "x" + $b.Height + " -> __SHOT__")
"""


def _ps_screenshot(shot):
    """The screenshot body saving to the per-call file `shot` (from remote.scratch_name:
    letters, digits, `._-` only, so it is safe inside the double-quoted PowerShell
    string). A fixed `_screen.png` let two labhand processes read each other's picture
    (found 2026-11-20); the caller removes the file after the call."""
    return _PS_SCREENSHOT.replace("__SHOT__", shot)


def _session1(host, ps_body, **kw):
    """remote.run_in_session1 on this tool's windows host."""
    return remote.run_in_session1(ps_body, host=host, **kw)


def _win_shot_image(label, host, shot):
    """Pull samples/<shot> off the Windows VM and turn it into an image block."""
    try:
        raw = remote.read_bytes(f"{_wd()}/{shot}", host=host)
    except Exception as e:  # noqa: BLE001
        return None, f"(screenshot file could not be read back: {e})"
    media, b64, note = _prepare_image(raw, "png")
    if not media:
        return None, f"(screenshot unusable: {note})"
    return {"media_type": media, "data": b64}, f"screenshot of {label}{note}"


def _win_exists(win_path, host):
    try:
        o, _ = remote.ssh_exec(f'if exist "{win_path}" (echo __YES__) else (echo __NO__)',
                               host=host, read_timeout=20)
    except Exception:  # noqa: BLE001 - VM down: let the caller's real call surface it
        return None
    return "__YES__" in (o or "")


def _sync_to_windows(win_path, host):
    """A file the Brain wants to run on Windows is often only on KALI: it was produced
    there (7z x of a WIM into a subdir, a header-fixed .exe written with run_script).
    Spawning it then fails with ExecutableNotFoundError and the Brain wastes stalls on
    a path/slash theory (MEASURED ch2 GhostStream: 5 frida calls, then STOP). If the
    file exists on Kali under samples/, copy the whole containing directory across -
    INCLUDING NTFS alternate data streams, which 7z leaves on Kali as separate
    'name:stream' files and which we recreate as real ADS on Windows (verified: an
    SFTP write to 'dir/base:stream' lands as base:stream:$DATA on NTFS). Returns
    (ok, note): ok=False means neither VM has it (note explains); ok=True with a
    non-empty note means we copied and the Brain should know what/where.
    """
    try:
        win_samples = remote.win_samples(host)
    except Exception as e:  # noqa: BLE001
        return True, ""      # can't reach Windows to check - don't block; real call errors
    prefix = win_samples + "\\"
    if not win_path.startswith(prefix):
        # Not under samples/ - we have no Kali mapping. Only report existence.
        ex = _win_exists(win_path, host)
        if ex is False:
            return False, (f"win_frida/win_gui_run: '{win_path}' is not on the Windows "
                           f"VM and is outside {_wd()}/, so it can't be auto-copied from "
                           f"Kali. Put it under {_wd()}/ first (upload_file copies a "
                           "local file there).")
        return True, ""
    rel = win_path[len(prefix):].replace("\\", "/")
    if _win_exists(win_path, host):
        return True, ""      # already there, nothing to do
    # Missing on Windows. Is it on the linux host (Kali) where it was produced?
    src = next((x.name for x in hosts.inventory().values() if x.os == "linux"), None)
    if src is None:
        return False, (f"win_frida/win_gui_run: '{rel}' is not on {host} and the inventory "
                       "has no linux host to copy it from.")
    kali_rel = f"{_wd()}/" + rel
    try:
        o, _ = remote.ssh_exec(f'test -f "{kali_rel}" && echo __Y__ || echo __N__',
                               host=src, read_timeout=20)
    except Exception as e:  # noqa: BLE001
        return False, (f"win_frida/win_gui_run: '{rel}' is not on the Windows VM and "
                       f"Kali could not be checked ({e.__class__.__name__}).")
    if "__Y__" not in o:
        return False, (f"win_frida/win_gui_run: '{rel}' is on NEITHER VM. It was never "
                       "uploaded or unpacked there. upload_file it first, or, if it lives "
                       f"inside an archive (WIM/zip/7z), unpack that into {_wd()}/ with "
                       "run_cmd / run_script (for WIM: on Windows, so ADS are preserved).")
    # Copy the whole containing dir (root file -> just the file + its ADS companions).
    parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
    base = rel.rsplit("/", 1)[-1]
    if parent:
        listing = f'find "{_wd()}/{parent}" -maxdepth 1 -type f'
    else:
        # samples root: only the file itself and any 'base:stream' companions of it,
        # NOT the entire samples/ tree.
        listing = (f'find {_wd()} -maxdepth 1 -type f \\( -name "{base}" -o '
                   f'-name "{base}:*" \\)')
    try:
        lo, _ = remote.ssh_exec(listing, host=src, read_timeout=25)
    except Exception as e:  # noqa: BLE001
        return False, f"win sync: could not list Kali source dir ({e.__class__.__name__})"
    kfiles = [l.strip() for l in (lo or "").splitlines() if l.strip().startswith(f"{_wd()}/")]
    if not kfiles:
        kfiles = [kali_rel]
    if len(kfiles) > 300:
        return False, (f"win sync: {len(kfiles)} files under samples/{parent} - too many "
                       "to auto-copy; copy the specific file on Windows yourself.")
    # Make the Windows parent dir once.
    win_parent = win_samples + (("\\" + parent.replace("/", "\\")) if parent else "")
    try:
        remote.ssh_exec(f'if not exist "{win_parent}" mkdir "{win_parent}"',
                        host=host, read_timeout=20)
    except Exception:  # noqa: BLE001
        pass
    copied, ads, skipped = 0, 0, 0
    for kf in kfiles:
        krel = kf[len(f"{_wd()}/"):]                 # e.g. GhostStream_ex/.../x.exe or ...txt:LordVoldemort
        try:
            data = remote.read_bytes(kf, host=src)
        except Exception:  # noqa: BLE001
            skipped += 1
            continue
        if len(data) > 100 * (1 << 20):
            skipped += 1
            continue
        # write_remote takes a remote path relative to the Windows home; keep the same
        # samples-relative layout. A ':' in krel makes it an ADS on NTFS (that is the point).
        try:
            remote.write_remote(f"{_wd()}/" + krel, data, host=host)
            if ":" in krel.rsplit("/", 1)[-1]:
                ads += 1
            else:
                copied += 1
        except Exception:  # noqa: BLE001
            skipped += 1
    if copied == 0 and ads == 0:
        return False, (f"win sync: found '{rel}' on Kali but every copy to Windows "
                       f"failed ({skipped} file(s)).")
    note = (f"[sync] '{rel}' was only on Kali; copied {copied} file(s)"
            + (f" + {ads} ADS stream(s)" if ads else "")
            + (f" ({skipped} skipped)" if skipped else "")
            + f" to {_wd()}/ on Windows so it can run.")
    return True, note
