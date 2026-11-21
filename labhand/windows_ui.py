# -*- coding: utf-8 -*-
"""labhand.windows_ui — Windows GUI automation: win_ui_tree, win_ui_click,
win_ui_type, win_key, win_ui_seq. Re-exported by labhand.windows."""
import re
from . import hosts
from ._result import VMResult, _spill, _find_match, public_tool
from . import _windows_common as _wc
from ._windows_common import _PS_LIST_WINDOWS


# --- Windows: ACTING on the GUI, not just looking at it -----------------------------
# win_windows/win_screenshot can only READ the desktop. A challenge that wants a button
# pressed or a password typed needs these. Everything runs through run_in_session1 -
# session 0 has no desktop to click on.
#
# MEASURED 2026-09-23, and it changed the design: on this VM UI Automation sees only as
# far as the WINDOW. A plain WinForms dialog's own controls come back as
#     [Pane] id='459772' name='' class=WindowsForms10.EDIT... pat=
# - generic Panes, no AutomationId, and an EMPTY pattern list, so there is no Invoke to
# press and no Value to set. Loading UIAutomationClientsideProviders as well (the usual
# fix) changed nothing: measured identical output with all three assemblies loaded.
# So UIA alone would have given the Brain a tool that always answers "not found".
# The Win32 layer below does not depend on UIA at all: EnumChildWindows walks the real
# control tree, WM_SETTEXT writes into an edit box, BM_CLICK presses a button, and a
# synthetic mouse click at the control's rectangle is the last resort. Both layers are
# reported and both are accepted as targets, because UIA IS the better answer for WPF
# and modern apps - it just cannot be the only one.

_PS_UI_PRELUDE = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Windows.Forms -ErrorAction SilentlyContinue
try { Add-Type -AssemblyName UIAutomationClientsideProviders -ErrorAction SilentlyContinue } catch { }
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$CT = [System.Windows.Automation.Condition]::TrueCondition
function Get-Tops($match) {
  $out = @()
  try {
    foreach ($k in $AE::RootElement.FindAll($TS::Children, $CT)) {
      if ($match -eq "" -or $k.Current.Name -like "*$match*" -or $k.Current.ClassName -like "*$match*") { $out += $k }
    }
  } catch { }
  return $out
}
function Describe($e, $i) {
  $c = $e.Current
  $t = $c.ControlType.ProgrammaticName -replace "ControlType\.",""
  $r = $c.BoundingRectangle
  $p = ""
  try { $p = (($e.GetSupportedPatterns() | ForEach-Object { $_.ProgrammaticName -replace "PatternIdentifiers\.Pattern","" }) -join ",") } catch { }
  $rect = "off-screen"
  if (-not [double]::IsInfinity($r.X)) { $rect = ("{0},{1} {2}x{3}" -f [int]$r.X,[int]$r.Y,[int]$r.Width,[int]$r.Height) }
  # MEASURED 2026-09-23 (ch8 FlareAuthenticator, Qt): a Qt app exposes its widgets
  # through UIA with EMPTY Name and EMPTY AutomationId - a 5x5 grid of entry boxes came
  # back as 25 identical "[Edit] name='' id=''" lines. Without the value there is no way
  # to tell them apart or to see what a click did, so the only alternative was a
  # screenshot every step (expensive, and vision is Anthropic-path only). The value is
  # free here: these controls support ValuePattern and reading it costs one call.
  $v = ""
  if ($p -match "Value") {
    try {
      $vp = $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
      if ($vp -ne $null) {
        $raw = [string]$vp.Current.Value
        if ($raw.Length -gt 120) { $raw = $raw.Substring(0,120) + "...(cut)" }
        $v = " val='" + ($raw -replace "`r"," " -replace "`n"," ") + "'"
      }
    } catch { }
  }
  return ("  UIA #" + $i + " [" + $t + "] id='" + $c.AutomationId + "' name='" + $c.Name +
          "'" + $v + " class=" + $c.ClassName + " enabled=" + $c.IsEnabled +
          " rect=" + $rect + " pat=" + $p)
}
function Find-One($match, $target) {
  foreach ($w in (Get-Tops $match)) {
    $all = @($w)
    try { $all += @($w.FindAll($TS::Descendants, $CT)) } catch { }
    foreach ($pass in 1,2,3) {
      foreach ($e in $all) {
        $c = $e.Current
        if ($pass -eq 1 -and $c.AutomationId -eq $target) { return $e }
        if ($pass -eq 2 -and $c.Name -eq $target) { return $e }
        if ($pass -eq 3 -and ($c.Name -like "*$target*" -or $c.AutomationId -like "*$target*")) { return $e }
      }
    }
  }
  return $null
}
"""


# The Win32 layer. One C# class so the PowerShell above it stays readable.
_PS_WIN32 = r"""
if (-not ("VmWin32" -as [type])) {
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class VmWin32 {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, EnumProc cb, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern int GetDlgCtrlID(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="SendMessageW")] public static extern IntPtr SendMessageStr(IntPtr h, uint m, IntPtr w, string l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="SendMessageW")] public static extern IntPtr SendMessageBuf(IntPtr h, uint m, IntPtr w, StringBuilder l);
  [DllImport("user32.dll", EntryPoint="SendMessageW")] public static extern IntPtr SendMessageNum(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, IntPtr e);
  public static string Cls(IntPtr h) { var s = new StringBuilder(256); GetClassName(h, s, 256); return s.ToString(); }
  public static string Txt(IntPtr h) {
    var s = new StringBuilder(1024);
    if (GetWindowText(h, s, 1024) > 0) return s.ToString();
    var b = new StringBuilder(1024);
    SendMessageBuf(h, 0x000D, (IntPtr)1024, b);   // WM_GETTEXT
    return b.ToString();
  }
  public static string Line(IntPtr h, string tag) {
    RECT r; GetWindowRect(h, out r);
    uint pid; GetWindowThreadProcessId(h, out pid);
    return "  " + tag + " hwnd=0x" + h.ToInt64().ToString("X8") + " id=" + GetDlgCtrlID(h)
         + " class=" + Cls(h) + " text='" + Txt(h).Replace("\r"," ").Replace("\n"," ") + "'"
         + " visible=" + IsWindowVisible(h) + " enabled=" + IsWindowEnabled(h)
         + " rect=" + r.L + "," + r.T + " " + (r.R-r.L) + "x" + (r.B-r.T) + " pid=" + pid;
  }
  public static List<string> Dump(string match, int limit) {
    var outp = new List<string>();
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      if (!IsWindowVisible(h)) return true;
      string t = Txt(h), c = Cls(h);
      if (t.Length == 0 && c.Length == 0) return true;
      if (match.Length > 0 && t.IndexOf(match, StringComparison.OrdinalIgnoreCase) < 0
                           && c.IndexOf(match, StringComparison.OrdinalIgnoreCase) < 0) return true;
      outp.Add("=== WIN32 WINDOW " + Line(h, "TOP").Trim() + " ===");
      EnumChildWindows(h, delegate(IntPtr ch, IntPtr l2) {
        if (outp.Count < limit) outp.Add(Line(ch, "W32"));
        return true;
      }, IntPtr.Zero);
      return outp.Count < limit;
    }, IntPtr.Zero);
    return outp;
  }
  public static IntPtr Find(string match, string target) {
    IntPtr found = IntPtr.Zero;
    EnumWindows(delegate(IntPtr h, IntPtr l) {
      if (!IsWindowVisible(h)) return true;
      string t = Txt(h), c = Cls(h);
      if (match.Length > 0 && t.IndexOf(match, StringComparison.OrdinalIgnoreCase) < 0
                           && c.IndexOf(match, StringComparison.OrdinalIgnoreCase) < 0) return true;
      var kids = new List<IntPtr>();
      EnumChildWindows(h, delegate(IntPtr ch, IntPtr l2) { kids.Add(ch); return true; }, IntPtr.Zero);
      for (int pass = 1; pass <= 3 && found == IntPtr.Zero; pass++) {
        foreach (IntPtr k in kids) {
          string kt = Txt(k), kc = Cls(k);
          int id = GetDlgCtrlID(k);
          if (pass == 1 && (kt == target || id.ToString() == target)) { found = k; break; }
          if (pass == 2 && kt.IndexOf(target, StringComparison.OrdinalIgnoreCase) >= 0 && kt.Length > 0) { found = k; break; }
          if (pass == 3 && kc.IndexOf(target, StringComparison.OrdinalIgnoreCase) >= 0) { found = k; break; }
        }
      }
      return found == IntPtr.Zero;
    }, IntPtr.Zero);
    return found;
  }
  public static void Click(int x, int y) {
    SetCursorPos(x, y);
    mouse_event(0x0002, 0, 0, 0, IntPtr.Zero);
    mouse_event(0x0004, 0, 0, 0, IntPtr.Zero);
  }
  public static void ClickCentre(IntPtr h) {
    RECT r; GetWindowRect(h, out r);
    Click((r.L + r.R) / 2, (r.T + r.B) / 2);
  }
  public static void BmClick(IntPtr h) { SendMessageNum(h, 0x00F5, IntPtr.Zero, IntPtr.Zero); }
  public static void SetText(IntPtr h, string s) { SendMessageStr(h, 0x000C, IntPtr.Zero, s); }
}
"@
}
"""


@public_tool
def win_ui_tree(match=None, limit=250, timeout=45, host=None):
    _h, _err = hosts.check(host, "win_ui_tree", "windows")
    if _err:
        return _err
    host = _h.name
    m = str(match or "").replace('"', "").replace("`", "")
    body = _PS_UI_PRELUDE + _PS_WIN32 + """
$lim = __LIM__
$i = 0
$tops = Get-Tops "__MATCH__"
foreach ($w in $tops) {
  Write-Output ("=== UIA WINDOW name='" + $w.Current.Name + "' class=" + $w.Current.ClassName + " ===")
  try {
    foreach ($e in $w.FindAll($TS::Descendants, $CT)) {
      Write-Output (Describe $e $i); $i++
      if ($i -ge $lim) { break }
    }
  } catch { Write-Output ("  UIA_ENUM_FAILED " + $_.Exception.Message) }
  if ($i -ge $lim) { Write-Output "  ...(UIA cut at limit)"; break }
}
Write-Output ("UIA_CONTROL_COUNT=" + $i)
$w32 = [VmWin32]::Dump("__MATCH__", $lim)
foreach ($l in $w32) { Write-Output $l }
Write-Output ("W32_LINE_COUNT=" + $w32.Count)
if ($tops.Count -eq 0 -and $w32.Count -eq 0) { Write-Output "NO_WINDOW_MATCHED" }
""".replace("__LIM__", str(int(limit))).replace("__MATCH__", m)
    text, timed_out = _wc._session1(host, body, timeout=int(timeout),
                                             task="labhand_uitree")
    if timed_out:
        return VMResult(False, f"win_ui_tree: no result within {int(timeout)}s")
    if "NO_WINDOW_MATCHED" in text:
        # ok=False: nothing was measured. As ok=True this scored as progress every time
        # (the text differs per call), so a wrong `match` string could be repeated
        # forever without ever tripping the stall detector.
        return VMResult(False, f"no window matches '{match}' - is the program running? "
                                 "(win_gui_run starts one on the real desktop)",
                          detail=text[:600],
                          known=[f"win_ui_tree({match}): no window matched"])
    def _count(rx):
        m = re.search(rx, text)
        return int(m.group(1)) if m else 0
    nu = _count(r"UIA_CONTROL_COUNT=(\d+)")
    nw = _count(r"W32_LINE_COUNT=(\d+)")
    detail, _ = _spill(host, text, "uitree")
    return VMResult(True, f"win_ui_tree: {nu} UIA control(s), {nw} Win32 line(s)",
                      detail=detail,
                      known=[f"win_ui_tree({match or 'all'}) -> {text[:400]}"],
                      info=detail, match=_find_match(text))


@public_tool
def win_ui_click(hwnd=None, target=None, window=None, x=None, y=None, after=1,
                 timeout=45, host=None):
    _h, _err = hosts.check(host, "win_ui_click", "windows")
    if _err:
        return _err
    host = _h.name
    if hwnd is None and target is None and (x is None or y is None):
        return VMResult(False, "win_ui_click: give `hwnd` (from win_ui_tree's W32 "
                                 "lines), or `target`, or both `x` and `y`")
    w = str(window or "").replace('"', "").replace("`", "")
    t = str(target or "").replace('"', "").replace("`", "")
    hw = str(hwnd or "").replace('"', "").replace("`", "").strip()
    if hw:
        try:
            int(hw, 16) if hw.lower().startswith("0x") else int(hw)
        except ValueError:
            return VMResult(False, f"win_ui_click: hwnd='{hwnd}' is not a number - "
                                     "copy it verbatim from a W32 line (e.g. 0x000A1B2C)")
    act = _PS_UI_PRELUDE + _PS_WIN32 + """
$h = [IntPtr]::Zero
$did = ""
if ("__HWND__" -ne "") { $h = [IntPtr]([int64]("__HWND__")) }
if ($h -eq [IntPtr]::Zero -and "__TARGET__" -ne "") {
  $el = Find-One "__WINDOW__" "__TARGET__"
  if ($el -ne $null) {
    Write-Output ("TARGET_UIA " + (Describe $el 0).Trim())
    foreach ($pn in @("Invoke","Toggle","SelectionItem","ExpandCollapse")) {
      if ($did -ne "") { break }
      try {
        $pt = ([type]("System.Windows.Automation." + $pn + "Pattern"))::Pattern
        $p = $el.GetCurrentPattern($pt)
        if ($p -ne $null) {
          switch ($pn) {
            "Invoke"         { $p.Invoke() }
            "Toggle"         { $p.Toggle() }
            "SelectionItem"  { $p.Select() }
            "ExpandCollapse" { $p.Expand() }
          }
          $did = "CLICKED_UIA_" + $pn
        }
      } catch { }
    }
  }
  if ($did -eq "") { $h = [VmWin32]::Find("__WINDOW__", "__TARGET__") }
}
if ($did -eq "" -and $h -ne [IntPtr]::Zero) {
  Write-Output ("TARGET_W32 " + [VmWin32]::Line($h, "W32").Trim())
  $cls = [VmWin32]::Cls($h)
  if ($cls -match "(?i)button") { [VmWin32]::BmClick($h); $did = "CLICKED_BM_CLICK" }
  else { [VmWin32]::ClickCentre($h); $did = "CLICKED_MOUSE_ON_CONTROL" }
}
if ($did -eq "" -and "__XY__" -ne "") {
  [VmWin32]::Click(__X__, __Y__); $did = "CLICKED_MOUSE_AT___X__,__Y__"
}
if ($did -eq "") { Write-Output "NOT_FOUND" } else { Write-Output $did }
Start-Sleep -Seconds __AFTER__
"""
    act = (act.replace("__HWND__", hw).replace("__TARGET__", t)
              .replace("__WINDOW__", w).replace("__AFTER__", str(int(after)))
              .replace("__XY__", "yes" if (x is not None and y is not None) else "")
              .replace("__X__", str(int(x)) if x is not None else "0")
              .replace("__Y__", str(int(y)) if y is not None else "0"))
    what = (f"hwnd={hwnd}" if hw else f"target='{target}'" if t else f"({x},{y})")
    text, timed_out = _wc._session1(host, act + _PS_LIST_WINDOWS,
                                             timeout=int(timeout),
                                             task="labhand_uiclick")
    if timed_out:
        return VMResult(False, f"win_ui_click: no result within {int(timeout)}s")
    if "NOT_FOUND" in text:
        return VMResult(False, f"win_ui_click: nothing matched {what}"
                                 + (f" in windows matching '{window}'" if window else "")
                                 + ". Run win_ui_tree first and target whichever layer "
                                   "came back non-empty: an hwnd from a W32 line for a "
                                   "WinForms/Win32 dialog, or the AutomationId/Name from a "
                                   "UIA line for a Qt app (Qt has no child hwnds at all). "
                                   "If neither layer names the control, click it by the "
                                   "x/y centre of the rect win_ui_tree printed.")
    m = re.search(r"CLICKED_[A-Za-z_0-9,]+", text)
    how = m.group(0) if m else "?"
    detail, _ = _spill(host, text, "uiclick")
    return VMResult(True, f"clicked {what} via {how}", detail=detail,
                      known=[f"win_ui_click({what}) -> {text[:400]}"],
                      info=detail, match=_find_match(text))


_SENDKEYS_SPECIAL = "+^%~(){}[]"


@public_tool
def win_ui_type(text, hwnd=None, target=None, window=None, enter=False,
                sendkeys=False, after=1, timeout=45, host=None):
    _h, _err = hosts.check(host, "win_ui_type", "windows")
    if _err:
        return _err
    host = _h.name
    if text is None:
        return VMResult(False, "win_ui_type: `text` is required")
    raw = str(text)
    keys = raw if sendkeys else "".join(
        ("{" + c + "}") if c in _SENDKEYS_SPECIAL else c for c in raw)
    keys = keys.replace('"', "").replace("`", "")
    val = raw.replace('"', "").replace("`", "")
    w = str(window or "").replace('"', "").replace("`", "")
    t = str(target or "").replace('"', "").replace("`", "")
    hw = str(hwnd or "").replace('"', "").replace("`", "").strip()
    if hw:
        try:
            int(hw, 16) if hw.lower().startswith("0x") else int(hw)
        except ValueError:
            return VMResult(False, f"win_ui_type: hwnd='{hwnd}' is not a number - "
                                     "copy it verbatim from a W32 line")
    body = _PS_UI_PRELUDE + _PS_WIN32 + """
$h = [IntPtr]::Zero
$did = ""
if ("__HWND__" -ne "") { $h = [IntPtr]([int64]("__HWND__")) }
if ($h -eq [IntPtr]::Zero -and "__TARGET__" -ne "") {
  $el = Find-One "__WINDOW__" "__TARGET__"
  if ($el -ne $null) {
    Write-Output ("TARGET_UIA " + (Describe $el 0).Trim())
    try {
      $p = $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
      if ($p -ne $null -and -not $p.Current.IsReadOnly) { $p.SetValue("__VAL__"); $did = "TYPED_UIA_VALUE" }
    } catch { }
    if ($did -eq "") { try { $el.SetFocus(); Start-Sleep -Milliseconds 250 } catch { } }
  }
  if ($did -eq "") { $h = [VmWin32]::Find("__WINDOW__", "__TARGET__") }
}
if ($did -eq "" -and $h -ne [IntPtr]::Zero) {
  Write-Output ("TARGET_W32 " + [VmWin32]::Line($h, "W32").Trim())
  [VmWin32]::SetText($h, "__VAL__")
  $back = [VmWin32]::Txt($h)
  Write-Output ("READBACK='" + $back + "'")
  if ($back -eq "__VAL__") { $did = "TYPED_WM_SETTEXT" }
  else {
    [VmWin32]::ClickCentre($h); Start-Sleep -Milliseconds 200
    [System.Windows.Forms.SendKeys]::SendWait("__KEYS__")
    $did = "TYPED_SENDKEYS_AFTER_WM_SETTEXT_FAILED"
  }
}
if ($did -eq "") {
  [System.Windows.Forms.SendKeys]::SendWait("__KEYS__")
  $did = "TYPED_SENDKEYS_TO_FOCUS"
}
Write-Output $did
if (__ENTER__) {
  if ($h -ne [IntPtr]::Zero) { [VmWin32]::SetForegroundWindow($h) | Out-Null; [VmWin32]::SetFocus($h) | Out-Null }
  [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
  Write-Output "PRESSED_ENTER"
}
Start-Sleep -Seconds __AFTER__
"""
    body = (body.replace("__HWND__", hw).replace("__TARGET__", t)
                .replace("__WINDOW__", w).replace("__VAL__", val)
                .replace("__KEYS__", keys).replace("__AFTER__", str(int(after)))
                .replace("__ENTER__", "$true" if enter else "$false"))
    where = (f"hwnd={hwnd}" if hw else f"target='{target}'" if t else "the focused control")
    out, timed_out = _wc._session1(host, body + _PS_LIST_WINDOWS,
                                            timeout=int(timeout),
                                            task="labhand_uitype")
    if timed_out:
        return VMResult(False, f"win_ui_type: no result within {int(timeout)}s")
    m = re.search(r"TYPED_[A-Z_]+", out)
    how = m.group(0) if m else "?"
    if (t or hw) and "TARGET_UIA" not in out and "TARGET_W32" not in out \
            and how == "TYPED_SENDKEYS_TO_FOCUS":
        # The hwnd branch had no such guard: a stale/closed handle fell through to
        # SendKeys and the tool still reported "typed 'xyz' into hwnd=0x...". The Brain
        # then filed a KNOWN fact that it had filled a field it had not touched.
        aimed = f"target='{target}'" if t else f"hwnd={hwnd}"
        return VMResult(False, f"win_ui_type: nothing matched {aimed} - the text went "
                                 "to whatever had focus instead, which is probably not "
                                 "what you wanted. Run win_ui_tree again (the handle may "
                                 "be stale) and use a CURRENT hwnd or AutomationId.")
    detail, _ = _spill(host, out, "uitype")
    return VMResult(True, f"typed '{raw[:40]}' into {where} via {how}", detail=detail,
                      known=[f"win_ui_type({where}) -> {out[:400]}"],
                      info=detail, match=_find_match(out))


@public_tool
def win_key(keys, window=None, after=1, timeout=45, host=None):
    _h, _err = hosts.check(host, "win_key", "windows")
    if _err:
        return _err
    host = _h.name
    raw = str(keys or "")
    if not raw.strip():
        return VMResult(False, "win_key: `keys` is empty - give SendKeys text, "
                                 "e.g. keys='{ENTER}' to accept a dialog or '{ESC}' to "
                                 "cancel one")
    if '"' in raw or "`" in raw:
        return VMResult(False, "win_key: `keys` cannot contain a double-quote or "
                                 "backtick - those are not valid SendKeys anyway")
    w = str(window or "").replace('"', "").replace("`", "")
    body = _PS_UI_PRELUDE + _PS_WIN32 + """
$foc = ""
if ("__WINDOW__" -ne "") {
  $tops = Get-Tops "__WINDOW__"
  if ($tops.Count -gt 0) {
    try {
      $hwnd = [IntPtr]$tops[0].Current.NativeWindowHandle
      [VmWin32]::SetForegroundWindow($hwnd) | Out-Null
      Start-Sleep -Milliseconds 250
      $foc = "FOCUSED '" + $tops[0].Current.Name + "'"
    } catch { $foc = "FOCUS_FAILED " + $_.Exception.Message }
  } else { $foc = "NO_WINDOW_MATCHED" }
}
if ($foc -ne "") { Write-Output $foc }
if ($foc -ne "NO_WINDOW_MATCHED") {
  [System.Windows.Forms.SendKeys]::SendWait("__KEYS__")
  Write-Output "SENT __KEYS__"
}
Start-Sleep -Seconds __AFTER__
"""
    body = (body.replace("__WINDOW__", w).replace("__KEYS__", raw)
                .replace("__AFTER__", str(int(after))))
    out, timed_out = _wc._session1(host, body + _PS_LIST_WINDOWS,
                                            timeout=int(timeout), task="labhand_key")
    if timed_out:
        return VMResult(False, f"win_key: no result within {int(timeout)}s")
    if "NO_WINDOW_MATCHED" in out:
        return VMResult(False, f"win_key: no window matches '{window}' - run "
                                 "win_ui_tree to see the exact title, or omit `window` "
                                 "to send to the foreground window.")
    detail, _ = _spill(host, out, "winkey")
    return VMResult(True, f"sent keys '{raw[:40]}'"
                      + (f" to '{window}'" if window else " to the foreground window"),
                      detail=detail, known=[f"win_key({raw[:40]}) -> {out[:300]}"],
                      info=detail, match=_find_match(out))


# Build the proven UIA InvokePattern drive PowerShell (used by win_ui_seq, and by
# win_frida's `drive` so the app is clicked WHILE the Frida hooks are still live).
_UI_DRIVE_TMPL = """
$names = @(__SEQ__)
$tops = Get-Tops "__WINDOW__"
if ($tops.Count -eq 0) { Write-Output "NO_WINDOW_MATCHED" } else {
  $win = $tops[0]
  Write-Output ("SEQ WINDOW name='" + $win.Current.Name + "' class=" +
                $win.Current.ClassName + " matched=" + $tops.Count)
  $map = @{}
  try {
    foreach ($e in $win.FindAll($TS::Descendants, $CT)) {
      $id = $e.Current.AutomationId; $nm = $e.Current.Name
      if ($id -and -not $map.ContainsKey($id)) { $map[$id] = $e }
      if ($nm -and -not $map.ContainsKey($nm)) { $map[$nm] = $e }
    }
  } catch { Write-Output ("UIA_ENUM_FAILED " + $_.Exception.Message) }
  $ok = 0; $fail = 0
  foreach ($n in $names) {
    $e = $map[$n]
    if ($e -eq $null) {
      Write-Output ("FAILED '" + $n + "' - no control with that AutomationId or Name")
      $fail++
      continue
    }
    try {
      $ip = $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
      if ($ip -eq $null) { throw "no InvokePattern" }
      $ip.Invoke()
      $ok++
    } catch {
      Write-Output ("FAILED '" + $n + "' - " + $_.Exception.Message)
      $fail++
      continue
    }
    Start-Sleep -Milliseconds __PAUSE__
  }
  Write-Output ("PRESSED=" + $ok + " FAILED=" + $fail + " OF=" + $names.Count)
  Start-Sleep -Seconds __AFTER__
  Write-Output ("=== UIA WINDOW AFTER SEQUENCE name='" + $win.Current.Name + "' ===")
  $i = 0
  try {
    foreach ($e in $win.FindAll($TS::Descendants, $CT)) {
      Write-Output (Describe $e $i); $i++
      if ($i -ge __LIM__) { Write-Output "  ...(dump cut at limit)"; break }
    }
  } catch { Write-Output ("UIA_ENUM_FAILED " + $_.Exception.Message) }
  Write-Output ("UIA_CONTROL_COUNT=" + $i)
}
"""


def _ui_drive_ps(names, window, pause=250, after=2, limit=250):
    seq = ",".join("'" + n + "'" for n in names)
    return _PS_UI_PRELUDE + _UI_DRIVE_TMPL.replace("__SEQ__", seq) \
        .replace("__WINDOW__", str(window)).replace("__PAUSE__", str(int(pause))) \
        .replace("__AFTER__", str(int(after))).replace("__LIM__", str(int(limit)))


@public_tool
def win_ui_seq(clicks, window=None, pause=250, after=2, limit=250, timeout=120, host=None):
    _h, _err = hosts.check(host, "win_ui_seq", "windows")
    if _err:
        return _err
    host = _h.name
    raw = str(clicks or "")
    names = [x.strip() for x in raw.split(",")] if "," in raw else list(raw)
    names = [n for n in names if n]
    if not names:
        return VMResult(False, "win_ui_seq: `clicks` is empty - give e.g. '1,2,3,OK'")
    if len(names) > 200:
        return VMResult(False, f"win_ui_seq: {len(names)} presses in one call is over "
                                 "the 200 cap - split the sequence")
    bad = [n for n in names if '"' in n or "`" in n or "'" in n or "\n" in n]
    if bad:
        return VMResult(False, f"win_ui_seq: button name {bad[0]!r} contains a quote or "
                                 "backtick and cannot be passed through - click that one "
                                 "with win_ui_click")
    w = str(window or "").replace('"', "").replace("`", "")
    seq = ",".join("'" + n + "'" for n in names)
    body = _PS_UI_PRELUDE + """
$names = @(__SEQ__)
$tops = Get-Tops "__WINDOW__"
if ($tops.Count -eq 0) { Write-Output "NO_WINDOW_MATCHED" } else {
  $win = $tops[0]
  Write-Output ("SEQ WINDOW name='" + $win.Current.Name + "' class=" +
                $win.Current.ClassName + " matched=" + $tops.Count)
  # Resolve every button ONCE up front. Re-running FindAll per press would multiply the
  # cost of a 25-press sequence by 25 for no new information - the control set of a
  # keypad does not change while you press it.
  $map = @{}
  try {
    foreach ($e in $win.FindAll($TS::Descendants, $CT)) {
      $id = $e.Current.AutomationId; $nm = $e.Current.Name
      if ($id -and -not $map.ContainsKey($id)) { $map[$id] = $e }
      if ($nm -and -not $map.ContainsKey($nm)) { $map[$nm] = $e }
    }
  } catch { Write-Output ("UIA_ENUM_FAILED " + $_.Exception.Message) }
  $ok = 0; $fail = 0
  foreach ($n in $names) {
    $e = $map[$n]
    if ($e -eq $null) {
      Write-Output ("FAILED '" + $n + "' - no control with that AutomationId or Name")
      $fail++
      continue
    }
    try {
      $ip = $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
      if ($ip -eq $null) { throw "no InvokePattern" }
      $ip.Invoke()
      $ok++
    } catch {
      Write-Output ("FAILED '" + $n + "' - " + $_.Exception.Message)
      $fail++
      continue
    }
    Start-Sleep -Milliseconds __PAUSE__
  }
  Write-Output ("PRESSED=" + $ok + " FAILED=" + $fail + " OF=" + $names.Count)
  Start-Sleep -Seconds __AFTER__
  Write-Output ("=== UIA WINDOW AFTER SEQUENCE name='" + $win.Current.Name + "' ===")
  $i = 0
  try {
    foreach ($e in $win.FindAll($TS::Descendants, $CT)) {
      Write-Output (Describe $e $i); $i++
      if ($i -ge __LIM__) { Write-Output "  ...(dump cut at limit)"; break }
    }
  } catch { Write-Output ("UIA_ENUM_FAILED " + $_.Exception.Message) }
  Write-Output ("UIA_CONTROL_COUNT=" + $i)
}
""".replace("__SEQ__", seq).replace("__WINDOW__", w) \
   .replace("__PAUSE__", str(int(pause))).replace("__AFTER__", str(int(after))) \
   .replace("__LIM__", str(int(limit)))
    text, timed_out = _wc._session1(host, body, timeout=int(timeout),
                                             task="labhand_uiseq")
    if timed_out:
        budget = len(names) * int(pause) / 1000.0 + int(after)
        return VMResult(False, f"win_ui_seq: no result within {int(timeout)}s - "
                                 f"{len(names)} presses at {int(pause)}ms plus the read "
                                 f"needs at least ~{budget:.0f}s, so raise `timeout` or "
                                 "lower `pause`")
    if "NO_WINDOW_MATCHED" in text:
        return VMResult(False, f"win_ui_seq: no window matches '{window}' - is the "
                                 "program running? win_gui_run(kill=false) starts one",
                          detail=text[:600],
                          known=[f"win_ui_seq({window or 'all'}): no window matched"])
    m = re.search(r"PRESSED=(\d+) FAILED=(\d+) OF=(\d+)", text)
    if m:
        nok, nfail, ntot = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        nok, nfail, ntot = 0, 0, len(names)
    detail, _ = _spill(host, text, "uiseq")
    summary = f"win_ui_seq: pressed {nok}/{ntot}" + (f", {nfail} FAILED" if nfail else "")
    return VMResult(nok > 0, summary, detail=detail,
                      known=[f"win_ui_seq({raw[:60]}) -> {text[:400]}"],
                      info=detail, match=_find_match(text))
