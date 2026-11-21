# -*- coding: utf-8 -*-
"""labhand.windows_desktop — read / see / run on the Windows desktop:
win_windows, win_screenshot, win_gui_run. Re-exported by labhand.windows."""
import re
from . import remote, hosts
from ._result import VMResult, _spill, _find_match, public_tool
from . import _windows_common as _wc
from ._windows_common import _PS_LIST_WINDOWS


_PS_DEEP_TEXT = r"""
try {
  Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes -ErrorAction Stop
  $root = [System.Windows.Automation.AutomationElement]::RootElement
  $kids = $root.FindAll([System.Windows.Automation.TreeScope]::Children,
                        [System.Windows.Automation.Condition]::TrueCondition)
  $n = 0
  foreach ($k in $kids) {
    if ($k.Current.Name -like "*__MATCH__*" -or $k.Current.ClassName -like "*__MATCH__*") {
      Write-Output ("=== " + $k.Current.Name + " (" + $k.Current.ClassName + ") ===")
      $all = $k.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                        [System.Windows.Automation.Condition]::TrueCondition)
      foreach ($d in $all) {
        $t = $d.Current.ControlType.ProgrammaticName -replace "ControlType\.",""
        $nm = $d.Current.Name
        if ($nm) { Write-Output ("  [" + $t + "] " + $nm); $n++ }
        if ($n -gt 250) { Write-Output "  ...(cut at 250 elements)"; break }
      }
    }
  }
  if ($n -eq 0) { Write-Output "no window matched, or it exposes no accessible text" }
} catch { Write-Output ("UIA_UNAVAILABLE=" + $_.Exception.Message) }
"""


@public_tool
def win_windows(match=None, timeout=40, host=None):
    _h, _err = hosts.check(host, "win_windows", "windows")
    if _err:
        return _err
    host = _h.name
    body = _PS_LIST_WINDOWS
    if match:
        body = body + "\n" + _PS_DEEP_TEXT.replace("__MATCH__", str(match).replace('"', ""))
    text, timed_out = _wc._session1(host, body, timeout=int(timeout))
    if timed_out:
        return VMResult(False, "win_windows: the interactive task did not finish in "
                                 f"{int(timeout)}s (is anyone logged on at the console?)")
    if not text.strip():
        return VMResult(True, "no windows with a title are open on the Windows desktop",
                          detail="(empty desktop)", known=["Windows desktop: no titled windows open"])
    n = len(text.splitlines())
    detail, _ = _spill(host, text, "windows")
    return VMResult(True, f"Windows desktop: {n} window line(s)", detail=detail,
                      known=[f"Windows desktop windows: {text[:400]}"], info=detail,
                      match=_find_match(text))


@public_tool
def win_screenshot(timeout=40, host=None):
    _h, _err = hosts.check(host, "win_screenshot", "windows")
    if _err:
        return _err
    host = _h.name
    shot = remote.scratch_name("screen", "png")
    try:
        text, timed_out = _wc._session1(host, _wc._ps_screenshot(shot), timeout=int(timeout))
        if timed_out or "SCREEN " not in text:
            return VMResult(False, f"win_screenshot: capture did not report success - {text[:300]}")
        img, note = _wc._win_shot_image("the Windows desktop", host, shot)
    finally:
        remote.remove_quiet([shot], host=host)
    if not img:
        return VMResult(False, f"win_screenshot: {note}")
    return VMResult(True, note + " - it appears on your NEXT turn", detail=text[:400],
                      known=[note], image=img)


@public_tool
def win_gui_run(program, args="", wait=6, kill=True, screenshot=True, timeout=60, host=None):
    _h, _err = hosts.check(host, "win_gui_run", "windows")
    if _err:
        return _err
    host = _h.name
    prog = str(program).replace('"', "")
    if not re.match(r"^([A-Za-z]:|[\\/])", prog):
        prog = "$S\\" + prog
    gui_sync_note = ""
    try:
        _absprog = (remote.win_samples(host) + prog[2:]) if prog.startswith("$S\\") else prog
        _ok, gui_sync_note = _wc._sync_to_windows(_absprog, host)
        if not _ok:
            return VMResult(False, gui_sync_note)
    except Exception:  # noqa: BLE001 - never let the sync check itself break the tool
        gui_sync_note = ""
    argl = str(args or "").replace('"', "'")
    shot = remote.scratch_name("screen", "png") if screenshot else None
    body = (
        'if (-not (Test-Path "' + prog + '")) { Write-Output "NOT_FOUND=' + prog + '"; return }\n'
        '$sp = @{ FilePath = "' + prog + '"; PassThru = $true; WorkingDirectory = $S }\n'
        + ('$sp["ArgumentList"] = "' + argl + '"\n' if argl else '')
        + '$p = Start-Process @sp\n'
        'Start-Sleep -Seconds ' + str(int(wait)) + '\n'
        '$p.Refresh()\n'
        'Write-Output ("PID=" + $p.Id + " EXITED=" + $p.HasExited)\n'
        'if ($p.HasExited) { Write-Output ("EXITCODE=" + $p.ExitCode) } '
        'else { Write-Output ("MAINWINDOW=" + $p.MainWindowTitle) }\n'
        + _PS_LIST_WINDOWS
        + (_wc._ps_screenshot(shot) if screenshot else "")
        + ('\nif (-not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; '
           'Write-Output "KILLED" }\n' if kill else '\n')
    )
    try:
        return _win_gui_run_rest(host, body, program, prog, timeout, screenshot, shot,
                                 gui_sync_note)
    finally:
        if shot:
            remote.remove_quiet([shot], host=host)


def _win_gui_run_rest(host, body, program, prog, timeout, screenshot, shot, gui_sync_note):
    text, timed_out = _wc._session1(host, body, timeout=int(timeout))
    if "NOT_FOUND=" in text:
        return VMResult(False, f"win_gui_run: {prog} is not on the Windows VM - "
                                 "upload_file copies a local file there, or copy it first")
    if timed_out:
        return VMResult(False, f"win_gui_run: no result within {int(timeout)}s. The "
                                 "program may be waiting on something; raise `timeout`, "
                                 "or use kill=false and look with win_windows.")
    if gui_sync_note:
        text = gui_sync_note + "\n" + text
    img = None
    note = ""
    if screenshot and "SCREEN " in text:
        img, note = _wc._win_shot_image(f"the desktop after running {program}", host, shot)
    summ = f"ran {program} on the Windows desktop" + ("; picture on your next turn" if img else "")
    detail, _ = _spill(host, text, "gui_run")
    return VMResult(True, summ, detail=detail,
                      known=[f"win_gui_run({program}) -> {text[:400]}"], info=detail,
                      match=_find_match(text), image=img)
