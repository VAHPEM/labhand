# -*- coding: utf-8 -*-
"""labhand.windows_frida — Windows instrumentation: win_frida (Frida hooks).
Re-exported by labhand.windows."""
import re, json, shlex
from . import remote, hosts
from .hosts import workdir as _wd
from ._result import VMResult, _spill, _find_match, public_tool
from .safety import _security_block
from . import _windows_common as _wc
from .windows_ui import _ui_drive_ps


# --- Windows: Frida, the scriptable debugger ----------------------------------------
# Measured 2026-09-23 on the Windows VM (Win 11 ARM64, build 26200):
#   * frida 17.18.0 installs from pip and RUNS.
#   * It spawns and instruments an x86-64 PE running under the ARM64 x64 emulator:
#       Process.arch == 'x64', pointerSize 8, 30 modules enumerated (the emulator's
#       own xtajit64se.dll shows up among them), module memory is readable, and
#       Interceptor.attach at an ABSOLUTE address (base+0x1000) installs with no error.
#   * So the VM needs no x64dbg, no cdb, no Windows SDK: breakpoints, argument/return
#     inspection, memory dumps and patching are all reachable from a JS string the
#     Brain writes. This is the muscle that replaces "step it in a debugger".
# The driver below is deliberately dumb: it spawns/attaches, loads the Brain's script,
# prints every send() payload as one raw line, and stops. No interpretation.

_FRIDA_DRIVER = r'''# -*- coding: utf-8 -*-
import json, sys, time, os
_HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(_HERE, os.path.basename(sys.argv[1])), "r", encoding="utf-8"))
MAXL = int(CFG.get("max_lines", 800))
_SP = CFG.get("stage_path")
if _SP:
    # desktop runs: the session-1 task hands its output over only when it completes, so a
    # timed-out call would lose every stage line; tee them into the per-call stage file
    class _Tee(object):
        def __init__(self, a, path):
            self.a, self.f = a, open(path, "a", encoding="utf-8")
        def write(self, x):
            try:
                self.f.write(x); self.f.flush()
            except Exception:
                pass
            return self.a.write(x)
        def flush(self):
            try:
                self.f.flush()
            except Exception:
                pass
            self.a.flush()
        def __getattr__(self, name):
            return getattr(self.a, name)
    sys.stdout = _Tee(sys.stdout, _SP)
try:
    import frida
except Exception as e:
    print("FRIDA_MISSING %s: %s" % (type(e).__name__, e))
    print("(install it on the Windows VM with:  python -m pip install frida frida-tools)")
    print("__FRIDA_END__"); sys.exit(0)
print("FRIDA_VERSION=%s" % frida.__version__)
import sysconfig   # win-amd64 / win-arm64 = the interpreter's own build (platform.machine()
print("FRIDA_PYTHON=%s %s" % (sysconfig.get_platform(), sys.executable))  # says the OS's)
js = open(CFG["js_path"], "r", encoding="utf-8").read()
lines = []
def _empty_obj(v):
    if isinstance(v, dict):
        return (not v) or any(_empty_obj(x) for x in v.values())
    if isinstance(v, list):
        return any(_empty_obj(x) for x in v)
    return False
def on_message(message, data):
    t = message.get("type")
    if t == "send":
        pl = message.get("payload")
        try:
            s = json.dumps(pl, ensure_ascii=False, default=str)
        except Exception:
            s = repr(pl)
        if data:
            s += "  +DATA[%d]=%s" % (len(data), data[:96].hex())
        lines.append("SEND " + s)
        if _empty_obj(pl) and not data:
            lines.append("  !! a value in that payload arrived EMPTY ({}). An ArrayBuffer"
                         " (readByteArray) does NOT survive inside a payload - it is"
                         " silently dropped. Use hex(ptr, n) instead, or"
                         " send({...}, buf) with the buffer as the SECOND argument.")
    elif t == "error":
        lines.append("JS_ERROR line %s: %s" % (message.get("lineNumber"), message.get("description")))
        st = message.get("stack")
        if st:
            lines.append("  stack: " + str(st)[:400])
    else:
        lines.append(str(t).upper() + " " + json.dumps(message, ensure_ascii=False, default=str)[:600])
pid = None; spawned = False
try:
    if CFG.get("pid"):
        pid = int(CFG["pid"]); _img = ""
        try:      # the image name now, so a kill after a timeout can check the pid was not reused
            _img = next((p.name for p in frida.get_local_device().enumerate_processes()
                         if p.pid == pid), "")
        except Exception:
            pass
        print("MODE=attach pid=%d image=%s" % (pid, _img or "?"))
    else:
        argv = [CFG["program"]] + [str(a) for a in (CFG.get("args") or [])]
        pid = frida.spawn(argv); spawned = True
        print("MODE=spawn pid=%d program=%s" % (pid, CFG["program"]))
    session = frida.attach(pid)
    script = session.create_script(js)
    script.on("message", on_message)
    script.load()
    print("SCRIPT_LOADED=yes")
    if spawned:
        frida.resume(pid); print("RESUMED=yes")
    _dps = CFG.get("drive_ps1")
    if _dps:
        time.sleep(float(CFG.get("drive_delay", 1.2)))  # let the GUI paint before we click
        try:
            import subprocess
            _dp = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", _dps],
                capture_output=True, text=True, timeout=int(CFG.get("drive_timeout", 90)))
            print("DRIVE_BEGIN")
            _so = (_dp.stdout or "").strip()
            if _so:
                print(_so)
            _se = (_dp.stderr or "").strip()
            if _se:
                print("DRIVE_STDERR " + _se[:800])
            print("DRIVE_END")
        except Exception as _de:
            print("DRIVE_ERROR %s: %s" % (type(_de).__name__, _de))
    t0 = time.time(); wait = float(CFG.get("wait", 8))
    while time.time() - t0 < wait:
        time.sleep(0.2)
    time.sleep(0.4)
except Exception as e:
    print("FRIDA_ERROR %s: %s" % (type(e).__name__, e))
for l in lines[:MAXL]:
    print(l)
if len(lines) > MAXL:
    print("...(%d further send() lines DROPPED - aggregate in the script and send once,"
          " or raise max_lines)" % (len(lines) - MAXL))
print("SEND_COUNT=%d" % len(lines))
if pid is not None:
    if CFG.get("kill", True):
        try:
            frida.kill(pid); print("KILLED=%d" % pid)
        except Exception as e:
            print("KILL_FAILED %s" % e)
    else:
        print("LEFT_RUNNING=%d  (a later win_frida can attach with pid=%d)" % (pid, pid))
print("__FRIDA_END__")
'''


# One line, so a JS_ERROR line number is exactly 1 more than the Brain's own line;
# _fix_js_lines() puts it back before the Brain ever sees it. Gives every script
# hex(p,n) - because readByteArray inside a send() payload is silently dropped -
# plus at(mod,off) for "the address Ghidra showed me".
_FRIDA_PRELUDE_TMPL = (
    "function hex(p,n){var u=new Uint8Array(ptr(p).readByteArray(n));var o='';"
    "for(var i=0;i<u.length;i++){o+=('0'+u[i].toString(16)).slice(-2);}return o;} "
    "function at(m,o){return Process.getModuleByName(m).base.add(o);} "
    "function mod(m){return Process.getModuleByName(m);} "
    # exp(dll, ...parts): resolve an export by SUBSTRING match on its (mangled) name -
    # so you hook `exp('Qt6Widgets.dll','QLineEdit','setText')` instead of guessing the
    # exact C++ decoration (which was the repeated JS_ERROR on ch8). Returns the address
    # or null.
    "function exp(m){var a=[].slice.call(arguments,1);var es=Process.getModuleByName(m).enumerateExports();"
    "for(var i=0;i<es.length;i++){var n=es[i].name.toLowerCase();var ok=true;"
    "for(var j=0;j<a.length;j++){if(n.indexOf((''+a[j]).toLowerCase())<0){ok=false;break;}}"
    "if(ok)return es[i].address;}return null;} "
    # key(vk) / click(x,y): DRIVE the GUI from inside THIS call so a hooked handler
    # actually fires (hooks die when the call returns). Needs desktop=true so the window
    # is real. VK digits '0'-'9' = 0x30-0x39; get x,y from a win_ui_tree rect (centre of
    # the button). One press/click with your hook installed catches the handler.
    "var _NF={};function _nf(n,r,a){if(!_NF[n]){_NF[n]=new NativeFunction(Module.getGlobalExportByName(n),r,a);}return _NF[n];} "
    "function key(vk){var f=_nf('keybd_event','void',['uint8','uint8','uint32','pointer']);f(vk,0,0,ptr(0));Thread.sleep(0.03);f(vk,0,2,ptr(0));} "
    "function click(x,y){_nf('SetCursorPos','int',['int','int'])(x,y);var m=_nf('mouse_event','void',['uint32','uint32','uint32','uint32','pointer']);m(2,0,0,0,ptr(0));Thread.sleep(0.03);m(4,0,0,0,ptr(0));} "
    "var LOG_PATH='__LOGPATH__';var _LF=null;"
    "function log(s){try{if(!_LF){_LF=new File(LOG_PATH,'a');}_LF.write(''+s+'\\n');"
    "_LF.flush();}catch(e){send({log_failed:''+e,path:LOG_PATH});}}\n"
)


# Native ARM64 targets (measured 2026-11-21 on the ARM64 Windows VM, build 26200): the
# default interpreter (<NAME>_PYTHON, an x64 Python 3.14 + x64 frida 17.18.0 running under
# emulation) hooks x64 targets only; spawning the ARM64 C:\Windows\System32\notepad.exe
# fails with "NotSupportedError: missing helper able to handle the given target". A native
# ARM64 Python 3.14.7 + frida 17.18.0 (PyPI wheel cp37-abi3-win_arm64) spawns and hooks it
# (Process.arch == 'arm64', Interceptor on kernelbase!CreateFileW fires). `python=` picks
# the interpreter the driver runs under: None = the host's default (unchanged), "arm64" =
# the inventory key <NAME>_PYTHON_ARM64, anything else = that interpreter path.
_FRIDA_ARCH_HINT = ("; 'missing helper able to handle the given target' = the target's "
                    "architecture differs from this frida's (the default Python on the "
                    "ARM64 VM is x64: it hooks x64 targets only). For a native ARM64 "
                    "target pass python='arm64' (inventory key <NAME>_PYTHON_ARM64)")
_PY_PATH_OK = re.compile(r"^[A-Za-z0-9 _.:\\/()+,~-]+$")


def _frida_python(host, python):
    """(interpreter, error) for win_frida's `python=`: None -> (None, None) = the host's
    default; "arm64" -> <NAME>_PYTHON_ARM64 from the inventory; else the path given."""
    if python is None or str(python).strip() == "":
        return None, None
    want = str(python).strip()
    if want.lower() == "arm64":
        key = f"{hosts.prefix(host)}_PYTHON_ARM64"
        want = hosts.setting(host, "PYTHON_ARM64")
        if not want:
            return None, (f"win_frida: python='arm64' needs the inventory key {key} (the "
                          "path of a native ARM64 python.exe with frida installed on "
                          f"{host}); it is not set")
        src = key
    else:
        src = "python="
    if not _PY_PATH_OK.match(want):
        return None, (f"win_frida: {src} {want!r} is not a plain interpreter path (letters, "
                      "digits, space and _.:\\/()+,~- only: it is quoted into cmd.exe and "
                      "PowerShell command lines)")
    return want, None


# MEASURED ch8 run 1, steps 27-38: the Brain tried to have its hook write
# `samples/hook_log.txt` - a RELATIVE path, which frida resolves against the TARGET
# process's working directory, not samples/ - and got "No such file or directory".
# Four steps went into rediscovering that only an absolute forward-slash path works.
# log() now has that path baked in and the tool reads the file back by itself.
_FRIDA_PRELUDE = _FRIDA_PRELUDE_TMPL           # kept for any existing reference


# _fix_js_lines must shift by however many lines the prelude really adds - hardcoding
# "1" would silently mis-number every JS error the day someone adds a second line.
_PRELUDE_LINES = _FRIDA_PRELUDE_TMPL.count("\n")


def _fix_js_lines(text):
    """Report the Brain's OWN line numbers: subtract the lines the prelude added."""
    def shift(m):
        try:
            return m.group(1) + str(int(m.group(2)) - _PRELUDE_LINES) + m.group(3)
        except Exception:  # noqa: BLE001
            return m.group(0)
    text = re.sub(r"(JS_ERROR line )(\d+)(:)", shift, text or "")
    # the raw stack frames carry the same off-by-one; leaving them un-shifted makes
    # the Brain doubt the corrected number right above them
    return re.sub(r"(/script\d*\.js:)(\d+)(\b)", shift, text)


def _frida_timeout_msg(text, timeout, desktop, wait, driven):
    """The message shown when the Frida driver did not finish in time. It used to
    ALWAYS end with 'a GUI program needs desktop=true', which sent the Brain chasing a
    GUI theory even when the driver plainly reported it had spawned, loaded the script
    and resumed the target (GhostStream ch2: a console PE that simply runs past `wait`).
    Read the stage markers the driver already printed and name the REAL possibilities
    instead of guessing one."""
    t = text or ""
    loaded = "SCRIPT_LOADED=yes" in t
    running = ("RESUMED=yes" in t) or ("MODE=attach" in t)
    if loaded and running:
        # Hooks are in and the target is live: the timeout is the WAIT loop, i.e. the
        # program itself did not return / reach the hook inside the window. This is the
        # common, misdiagnosed case.
        msg = (f"win_frida: hooks loaded and the target was running, but the call did "
               f"not finish within {timeout}s (wait={wait}s). This usually means the "
               "PROGRAM is still busy, NOT that plumbing failed. Likely one of: (a) it "
               "is waiting for input (stdin / a prompt / a socket / a keypress) - feed "
               "it, or drive its GUI with drive=/win_ui_*; (b) it Sleep()s or loops for "
               "a long time before the hooked code runs - RAISE `timeout` (and `wait`) "
               "to cover it; (c) it does heavy work - same, give it longer; (d) it is "
               "blocked on a message box / modal dialog you must dismiss.")
        if not desktop and not driven:
            msg += (" If it is a GUI app whose window never appeared on the service "
                    "desktop, add desktop=true so the window really runs.")
        return msg
    if loaded and not running:
        return (f"win_frida: the script loaded but the target was never resumed within "
                f"{timeout}s - the spawn/attach step is stuck. Check the program path "
                "and that the process is startable; for a GUI/launcher app prefer "
                "launch=<run.bat> or win_gui_run(kill=false)+pid=.")
    # never got to SCRIPT_LOADED: attach/spawn or JS compile stage
    hint = ""
    if not desktop:
        hint = (" If the target is a GUI or launcher app it may be crashing on the "
                "invisible service desktop; try desktop=true, or launch=<run.bat>.")
    return (f"win_frida: the driver never reached SCRIPT_LOADED within {timeout}s - it "
            "did not finish spawning/attaching or compiling the JS (this is a startup "
            "problem, not a result)." + hint)


@public_tool
def win_frida(script, program=None, args="", pid=None, wait=8, kill=True,
              desktop=False, max_lines=800, timeout=90,
              drive=None, drive_window=None, drive_pause=250, drive_after=2,
              launch=None, launch_wait=5, bat_text="", bat_names=(), host=None,
              python=None):
    _h, _err = hosts.check(host, "win_frida", "windows")
    if _err:
        return _err
    host = _h.name
    frida_py, _perr = _frida_python(host, python)
    if _perr:
        return VMResult(False, _perr)
    # `wait` is time spent INSIDE the driver letting hooks run; `timeout` bounds the whole
    # driver from outside. MEASURED ch8 run 5 s58: the Brain asked for wait=200 (to press
    # 25x10 keys and measure) but left timeout=90, so the driver was killed at 90 s every
    # time and the measurement never completed. wait can never be honoured beyond timeout,
    # so lift timeout to cover it instead of failing.
    try:
        wait = float(wait); timeout = int(timeout)
    except (TypeError, ValueError):
        wait, timeout = 8.0, 90
    if wait + 40 > timeout:
        timeout = int(wait) + 40
    if not (script or "").strip():
        return VMResult(False, "win_frida: `script` is empty - give me the JavaScript "
                                 "to run inside the process")
    drive_names = []
    if drive:
        _raw = str(drive)
        drive_names = [x.strip() for x in _raw.split(",")] if "," in _raw else list(_raw)
        drive_names = [n for n in drive_names if n]
        _bad = [n for n in drive_names if '"' in n or "`" in n or "'" in n or "\n" in n]
        if _bad:
            return VMResult(False, f"win_frida: drive button {_bad[0]!r} has a quote/"
                                     "backtick and cannot be passed through")
        if len(drive_names) > 200:
            return VMResult(False, f"win_frida: {len(drive_names)} drive presses is over "
                                     "the 200 cap - split it")
        if not desktop:
            desktop = True  # UIA Invoke needs the real session-1 desktop the app lives on
    launch_bat_win = None
    target_exe = None
    if launch:
        desktop = True  # the launched GUI app lives on the session-1 desktop
        _lb = str(launch).replace('"', "").replace("'", "")
        launch_bat_win = remote.win_samples(host) + "\\" + _lb.replace("/", "\\")
        _bat_txt = bat_text
        _m = re.search(r"([A-Za-z0-9_.\- ]+\.exe)", _bat_txt)
        target_exe = _m.group(1).strip() if _m else None
        if not target_exe:
            return VMResult(False, f"win_frida(launch): could not find a .exe to "
                                     f"attach to inside '{_lb}'. Launch it with "
                                     "win_gui_run and pass pid= instead.")
        # Launch in a SEPARATE session-1 task (Start-Process returns; the GUI persists),
        # then resolve the real target pid. Doing this inside the frida driver made the
        # GUI a child of the driver task, so run_in_session1 waited for the whole tree
        # and timed out (ch8 run 10). This mirrors the proven win_gui_run + pid= path.
        _stem = target_exe[:-4] if target_exe.lower().endswith(".exe") else target_exe
        _ps = (
            f'taskkill /F /T /IM "{target_exe}" 2>$null | Out-Null\n'
            f'Start-Process -FilePath "{launch_bat_win}" -WorkingDirectory "{remote.win_samples(host)}"\n'
            f'Start-Sleep -Seconds {int(launch_wait)}\n'
            f'$p = Get-Process -Name "{_stem}" -ErrorAction SilentlyContinue | '
            'Sort-Object StartTime | Select-Object -Last 1\n'
            'if ($p) { Write-Output ("LAUNCH_PID=" + $p.Id) } '
            'else { Write-Output "LAUNCH_PID=none" }\n'
        )
        try:
            _lout, _lt = _wc._session1(host, _ps, timeout=int(launch_wait) + 40,
                                                task="frida_launch")
        except Exception as _e:  # noqa: BLE001
            return VMResult(False, f"win_frida(launch): launch step failed: "
                                     f"{_e.__class__.__name__}: {_e}")
        _lm = re.search(r"LAUNCH_PID=(\d+)", _lout)
        if not _lm:
            return VMResult(False, f"win_frida(launch): '{target_exe}' was not "
                                     f"running after launching '{_lb}'. Raise "
                                     "launch_wait, or use win_gui_run + pid=. Tail: "
                                     f"{_lout[-200:]}")
        pid = int(_lm.group(1))
    if not program and not pid and not launch:
        return VMResult(False, "win_frida: give `program` (to spawn), `pid` (to "
                                 "attach), or `launch` (a .bat that starts a GUI app "
                                 "- one call launches it, finds the real process and "
                                 "hooks it)")
    # A launcher-based GUI app (a run.bat sets env like QT_QPA_PLATFORM_PLUGIN_PATH
    # before starting the .exe) CRASHES when spawned directly - measured ch8 run 8 s39:
    # spawning FlareAuthenticator.exe gave "Application Error" and the driver hung the
    # full timeout. If we are about to SPAWN a GUI target (desktop/drive) and a .bat
    # launcher is among the inputs, redirect to the proven two-step instead of burning
    # `timeout` seconds on a crash.
    if program and not pid and not launch and (desktop or drive_names):
        _bat = next((n for n in bat_names
                     if n.lower().endswith(".bat")), None)
        if _bat:
            return VMResult(False,
                f"win_frida: '{program}' looks like a launcher-based GUI app ('{_bat}' "
                "is present and usually sets env the .exe needs). Spawning the .exe "
                "directly tends to crash with 'Application Error' and hang this call. Do "
                f"it in two steps: win_gui_run(program='{_bat}', kill=false) to launch "
                "it and note the PID it prints, then win_frida(pid=<that pid>, drive=..., "
                "...) to hook AND drive the LIVE process. OR simpler, ONE call: "
                f"win_frida(launch='{_bat}', drive='...', script='...') launches "
                "it, finds the real process, and hooks+drives it - no PID juggling.")
    blocked = _security_block(script)
    if blocked:
        return VMResult(False, f"blocked: this script touches {blocked}")

    prog = None
    if program:
        prog = str(program).replace('"', "")
        if not re.match(r"^([A-Za-z]:|[\\/])", prog):
            prog = remote.win_samples(host) + "\\" + prog
    frida_sync_note = ""
    if prog and not pid:
        _ok, frida_sync_note = _wc._sync_to_windows(prog, host)
        if not _ok:
            return VMResult(False, frida_sync_note)
    if isinstance(args, str):
        arglist = shlex.split(args) if args.strip() else []
    else:
        arglist = list(args or [])

    # Every file of this call is per-call (`_lh_frida_js_<token>.js`, `..._cfg_...json`,
    # `..._drv_...py`, `..._drive_...ps1`, `..._log_...txt`; the driver gets its config's
    # name as argv[1], the config carries the others) and removed after the call: fixed
    # names let two labhand processes hook with each other's script (found 2026-11-20).
    tok = remote.scratch_token()
    pre = remote.scratch_prefix()           # LABHAND_SCRATCH_PREFIX (default `_lh_`)
    js_name, cfg_name = f"{pre}frida_js_{tok}.js", f"{pre}frida_cfg_{tok}.json"
    drv_name, drive_name = f"{pre}frida_drv_{tok}.py", f"{pre}frida_drive_{tok}.ps1"
    log_name, stage_name = f"{pre}frida_log_{tok}.txt", f"{pre}frida_stage_{tok}.txt"
    from .output import own_names           # owned: left out of a new-file report
    own_names([js_name, cfg_name, drv_name, drive_name, log_name, stage_name])
    try:
        return _win_frida_run(host, script, program, pid, prog, arglist, wait, kill,
                              desktop, max_lines, timeout, drive_names, drive_window,
                              drive_pause, drive_after, frida_sync_note,
                              js_name, cfg_name, drv_name, drive_name, log_name,
                              python=frida_py, stage_name=stage_name)
    finally:
        remote.remove_quiet([js_name, cfg_name, drv_name, drive_name, log_name, stage_name],
                            host=host)


# MEASURED 2026-11-21 on the ARM64 Windows VM, before this fix: the non-desktop driver ran
# under a bare ssh_exec, so a call that hit its timeout came back while cmd -> the driver's
# python -> the spawned target (a direct child of the driver) all kept running on the VM;
# with kill=False the target stayed for good, and nothing the driver printed before the
# stall came back (its stdout was block-buffered). Now it runs under
# remote.win_run_bounded like every other Windows command: the WHOLE tree is killed with
# taskkill /T /F at `timeout`, and the output streams (PYTHONUNBUFFERED) so the stage
# markers printed before the kill survive. Then the target pid the driver printed is killed
# once more by pid AND image name (`/PID n /FI "IMAGENAME eq x"` is an AND: a pid reused
# meanwhile by a program with another image is left alone): a spawned target always, with
# /T (this call created it and anything it started; it may still be suspended); an attached
# one only with kill=True and WITHOUT /T, by the image name the driver recorded at attach
# time (a finished call only frida.kill()s that one process; its children were not created
# by this call). No recorded image -> no kill.
# A finished run needs the driver's __FRIDA_END__ AND the launcher's __RC=0 AND no kill: a
# spawned target shares the driver's stdout and can print __FRIDA_END__ itself (review F1,
# 2026-11-21), so a run killed at the limit is reported as killed even after an END line.
def _frida_bounded(host, python, drv, cfg_name, timeout, prog, pid, kill):
    """Run the frida driver outside session 1 with a real, tree-killing timeout.
    Returns (text, state): state is "ok", "killed" (the launcher killed the tree at the
    limit), "timeout" (the SSH read gave up first) or "rc=<n>" (the driver exited without
    finishing)."""
    o, e = remote.win_run_bounded(f'"{python}" "{drv}" "{cfg_name}"', int(timeout),
                                  host=host)
    o = o or ""
    # the launcher's last stdout line; its own stderr (e) comes after it, so look in o only
    rc = re.search(r"\s*__RC=(\d+)\s*$", o)
    if rc:
        o = o[:rc.start()]
    killed = "__TIMEOUT_KILLED__" in o
    o = re.sub(r"[ \t]*__TIMEOUT_KILLED__[^\n]*\n?", "", o)
    text = (o + "\n" + (e or "")).strip()
    if "__FRIDA_END__" in text and rc and rc.group(1) == "0" and not killed:
        return text, "ok"
    state = "killed" if killed else ("timeout" if not rc else f"rc={rc.group(1)}")
    note = _frida_kill_target(host, text, prog, pid, kill)
    return (text + "\n" + note if note else text), state


def _frida_kill_target(host, text, prog, pid, kill):
    """After a driver that did not finish: kill the target it spawned (or attached to,
    with kill=True), by pid AND image name; never without the image name."""
    # the FIRST such line is the driver's own: it prints it before the target is resumed,
    # so a target writing a forged one to the shared stdout can only come later
    m = None if pid else re.search(r"^MODE=spawn pid=(\d+)", text or "", re.M)
    if m:
        tpid, tree = int(m.group(1)), "/T "
        image = str(prog or "").replace("/", "\\").rsplit("\\", 1)[-1]
        if image and "." not in image:
            image += ".exe"        # CreateProcess appends .exe to a name without one
    elif pid and kill:
        # attach mode: nothing shares the driver's stdout, the line is the driver's own
        tpid, tree = int(pid), ""
        a = re.search(r"^MODE=attach pid=%d image=([^\r\n]*?)[ \t\r]*$" % tpid,
                      text or "", re.M)
        image = a.group(1) if a else ""
        if image in ("", "?"):
            return (f"TARGET_KILL pid={tpid}: skipped (the driver recorded no image name "
                    "for it, so a reused pid could not be told apart)")
    else:
        return ""
    if not image:
        return f"TARGET_KILL pid={tpid}: skipped (no image name to filter on)"
    if not re.fullmatch(r"[A-Za-z0-9 ._()+,=@#~!-]+", image):
        return f"TARGET_KILL pid={tpid}: skipped (image name {image!r} cannot be filtered)"
    cmd = f'taskkill /F {tree}/PID {tpid} /FI "IMAGENAME eq {image}"'
    try:
        o, e = remote.ssh_exec(cmd + " 2>&1", host=host, read_timeout=25)
    except Exception as ex:  # noqa: BLE001 - the result of the call stands
        return f"TARGET_KILL_FAILED pid={tpid}: {ex.__class__.__name__}: {ex}"
    return f"TARGET_KILL pid={tpid}: " + " ".join(((o or "") + (e or "")).split())[:300]


# MEASURED 2026-11-21 on the ARM64 Windows VM: a desktop=True call that timed out came back
# with NO driver output - run_in_session1 writes the task's output only when its body
# completes - so _frida_timeout_msg said "never reached SCRIPT_LOADED" while the target had
# been spawned, hooked and was running. The driver now tees its stdout into the per-call
# stage file; on a timeout that file is the driver's output.
def _frida_staged(host, text, stage_name):
    """`text` from a timed-out desktop run, completed by the driver's stage file."""
    try:
        staged = remote.read_bytes(f"{_wd()}/{stage_name}",
                                   host=host).decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001 - no stage file: the driver never started
        return text
    if not staged or "FRIDA_VERSION=" in (text or ""):
        return text
    return ((text or "").strip() + "\n" + staged).strip()


def _win_frida_run(host, script, program, pid, prog, arglist, wait, kill, desktop,
                   max_lines, timeout, drive_names, drive_window, drive_pause, drive_after,
                   frida_sync_note, js_name, cfg_name, drv_name, drive_name, log_name,
                   python=None, stage_name=None):
    python = python or remote.python_for(host)
    cfg = {"program": prog, "args": arglist, "wait": float(wait),
           "kill": bool(kill), "max_lines": int(max_lines),
           "js_path": remote.win_samples(host) + "\\" + js_name}
    if desktop and stage_name:
        cfg["stage_path"] = remote.win_samples(host) + "\\" + stage_name
    if pid:
        cfg["pid"] = int(pid)
    drive_ps1_local = None
    if drive_names:
        _dwin = str(drive_window or "").replace('"', "").replace("`", "")
        _drive_body = _ui_drive_ps(drive_names, _dwin, drive_pause, drive_after, 250)
        drive_ps1_local = _drive_body
        cfg["drive_ps1"] = remote.win_samples(host) + "\\" + drive_name
    # the log name is unique to this call, so no stale log from an earlier call can be
    # read as fresh data (the old fixed `_frida_log.txt` had to be deleted first)
    log_win = remote.win_samples(host) + "\\" + log_name
    log_js = log_win.replace("\\", "/")
    script_full = _FRIDA_PRELUDE_TMPL.replace("__LOGPATH__", log_js) + script
    try:
        remote.write_remote(f"{_wd()}/{js_name}", script_full, host=host)
        remote.write_remote(f"{_wd()}/{cfg_name}", json.dumps(cfg), host=host)
        remote.write_remote(f"{_wd()}/{drv_name}", _FRIDA_DRIVER, host=host)
        if drive_ps1_local is not None:
            remote.write_remote(f"{_wd()}/{drive_name}", drive_ps1_local, host=host)
    except Exception as e:  # noqa: BLE001
        return VMResult(False, f"win_frida: could not upload the script/driver: "
                                 f"{e.__class__.__name__}: {e}")

    drv = remote.win_samples(host) + "\\" + drv_name
    state = "ok"
    if desktop:
        text, timed_out = _wc._session1(host, 
            '& "' + python + '" "' + drv + '" "' + cfg_name + '" 2>&1',
            timeout=int(timeout), task="frida")
        if timed_out and stage_name:
            text = _frida_staged(host, text, stage_name)
    else:
        text, state = _frida_bounded(host, python, drv, cfg_name,
                                     timeout, prog, pid, kill)
        timed_out = state in ("timeout", "killed")

    ended = "__FRIDA_END__" in text
    # session 1 output does not pass through ssh_exec, which adds this line elsewhere
    hint = "" if ended else hosts.missing_python_hint(hosts.get(host), "", text, "")
    if hint:
        return VMResult(False, f"win_frida: the driver did not start. {hint}",
                        detail=text[-1500:])
    text = _fix_js_lines(text.replace("__FRIDA_END__", "").strip())
    if frida_sync_note:
        text = frida_sync_note + "\n" + text
    if "FRIDA_MISSING" in text:
        return VMResult(False, "win_frida: frida is not importable on the Windows VM - "
                                 + text[:300])
    if state.startswith("rc="):
        return VMResult(False, f"win_frida: the driver exited ({state}) without "
                                 "finishing - a crash of the driver or of frida itself, "
                                 "not a timeout and not a result\n" + text[-1500:])
    if state == "killed" and ended:
        # an END line and a kill: either the driver finished and its teardown hung, or the
        # target printed END into the shared stdout - the run is not reported as finished
        m = re.search(r"^SEND_COUNT=(\d+)", text, re.M)
        detail, _ = _spill(host, text, "frida")
        return VMResult(False, f"win_frida: KILLED at the {int(timeout)}s limit (whole "
                                 "process tree) after an __FRIDA_END__ line - that line "
                                 "may come from the spawned target (it shares the "
                                 "driver's stdout), so this is not a finished run; "
                                 + (f"the output shows SEND_COUNT={m.group(1)} before the "
                                    "kill (see detail)" if m else
                                    "the driver never printed SEND_COUNT, so the hooks' "
                                    "send() lines are lost")
                                 + "\n" + text[-600:], detail=detail, info=detail)
    if timed_out:
        killed_note = (f" The call was KILLED at the {int(timeout)}s limit (whole process "
                       "tree)." if state == "killed" else "")
        return VMResult(False, _frida_timeout_msg(text, int(timeout), desktop,
                                                    wait, bool(drive_names))
                                 + killed_note + "\n" + text[-600:])
    if not text:
        return VMResult(False, "win_frida: the driver produced NO output at all - "
                                 "that is a plumbing failure, not a result")
    nsend = 0
    m = re.search(r"SEND_COUNT=(\d+)", text)
    if m:
        nsend = int(m.group(1))
    jserr = "JS_ERROR" in text
    ferr = "FRIDA_ERROR" in text
    logged = ""
    try:
        logged = remote.read_bytes(f"{_wd()}/{log_name}",
                                   host=host).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - no log file is the normal case
        logged = ""
    if logged.strip():
        # the per-call log file is removed after the call; the whole log is part of this
        # result, so a long one lands in its spill file (paged with read_file)
        text += (f"\n=== log() file: {len(logged)} chars ===\n" + logged)
    # The hook-lifetime trap, caught at the one moment it is provable.
    if not logged.strip() and nsend == 0 and "Interceptor.attach" in script \
            and not (jserr or ferr):
        text += ("\n=== NOTE FROM THE TOOL ===\nYour hooks installed but nothing ever "
                 "hit them, and they are GONE now: the script is unloaded when this "
                 "call returns. Whatever runs the hooked code must run INSIDE this "
                 "call (drive the program from your own JS and raise `wait`); a "
                 "win_ui_seq or a second win_frida afterwards cannot reach a hook "
                 "from this one.")
    detail, _ = _spill(host, text, "frida")
    head = f"win_frida: {nsend} send() line(s)"
    if logged.strip():
        head += f", {len(logged.splitlines())} log() line(s)"
    if jserr:
        head += "; the SCRIPT threw (see JS_ERROR - check the Frida 17 API names)"
    if ferr:
        head += "; frida itself errored (see FRIDA_ERROR)"
        if "missing helper able to handle the given target" in text:
            head += _FRIDA_ARCH_HINT
    # ok=False when the script never ran: a JS_ERROR with nothing sent used to return
    # ok=True, so the error text itself scored as "novel information" -> progress, the
    # stall counter reset, and a KNOWN fact was recorded about a hook that never
    # installed. Wrong API name is the most common failure this tool has.
    ok = not ((ferr or jserr) and nsend == 0 and not logged.strip())
    return VMResult(ok, head, detail=detail,
                      known=[f"win_frida({program or ('pid ' + str(pid))}) -> {text[:400]}"],
                      info=detail, match=_find_match(text))
