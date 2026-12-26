# -*- coding: utf-8 -*-
"""labhand.macos._utm_launchd — run `utmctl` as a transient launchd job so macOS lets it reach UTM.

Why (measured 2026-11-29, macOS 15.5): macOS attributes utmctl's Apple Events to its
*responsible process*, the app at the top of the caller's process tree, not to utmctl. Under
Desktop Commander / ccbridge that is /usr/local/bin/node (hardened runtime, no
com.apple.security.automation.apple-events entitlement): tccd logs "Policy disallows prompt
for /usr/local/bin/node; access to kTCCServiceAppleEvents denied", utmctl gets OSStatus -1743
and sees no VM, and no Automation grant can fix it (macOS never prompts, never lists node).
The responsible process survives detaching (ppid 1), so a plain subprocess cannot escape it.

A job that launchd itself starts in the user's GUI domain (`launchctl bootstrap gui/<uid>`)
is its own responsible process: utmctl (com.utmapp.utmctl) is then accepted and lists the VMs.
run() writes a throw-away plist in a temp dir (never ~/Library/LaunchAgents), bootstraps it
(RunAtLoad, no KeepAlive: it runs once) together with a watcher job, polls `launchctl print` until
the job exits, reads stdout / stderr from files, and always boots both out and removes the temp
dir (also on a timeout, where bootout kills utmctl). The watcher unloads the job and itself when
utmctl ends even if the caller was killed; the next call sweeps a dead caller's temp dir.
It returns None only when utmctl provably never ran (not macOS, no launchctl, bootstrap refused
with a real non-zero code such as an SSH login, launchd could not spawn it, LABHAND_UTM_LAUNCHD=0),
so the caller may fall back to a direct call; a bootstrap without an answer is an error instead.
"""
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import tempfile
import time

LAUNCHCTL_DEFAULT = "/bin/launchctl"
_POLL = 0.1
_CTL_TIMEOUT = 15          # one launchctl call
_GRACE = 30                 # the watcher outlives the caller's timeout by this much, then unloads anyway
_EXIT = re.compile(r"^\s*last exit code = (-?\d+)\b[^\n]*$", re.M)   # "1", also "78: EX_CONFIG"
_SIGNAL = re.compile(r"^\s*last terminating signal = [^\n]*?(\d+)\s*$", re.M)
_RUNNING = re.compile(r"^\s*state = running\s*$", re.M)
_SPAWN_FAILED = re.compile(r"^\s*state = spawn (scheduled|failed)\s*$", re.M)
_TMP = re.compile(r"^labhand-utmctl-(\d+)-")

# Runs as its own launchd job next to utmctl's, so it survives a killed caller (SIGTERM / SIGKILL skip
# Python's finally). It waits until utmctl's job has exited, keeps that `launchctl print` text in $st
# (written before the job disappears, so the caller can still read the exit code), then boots out
# utmctl's job and itself. Past its deadline (caller timeout + _GRACE) it boots both out anyway.
_WATCH = r'''lc=$1 d=$2 job=$3 me=$4 st=$5 end=$(( $(date +%s) + $6 )) seen=0 n=0
while :; do
  if p=$("$lc" print "$d/$job" 2>&1); then
    seen=1
    if printf '%s\n' "$p" | grep -Eq '^[[:space:]]*(last exit code = -?[0-9]|last terminating signal = )' &&
       ! printf '%s\n' "$p" | grep -Eq '^[[:space:]]*state = running'; then
      printf '%s\n' "$p" >"$st.tmp" && mv -f "$st.tmp" "$st"; break
    fi
  else
    n=$((n + 1)); { [ $seen = 1 ] || [ $n -ge 50 ]; } && break
  fi
  [ "$(date +%s)" -ge $end ] && break
  sleep 0.1
done
"$lc" bootout "$d/$job" >/dev/null 2>&1
"$lc" bootout "$d/$me" >/dev/null 2>&1
'''


def launchctl_path():
    """$LABHAND_LAUNCHCTL, else /bin/launchctl, if executable; None when the route is off."""
    if os.environ.get("LABHAND_UTM_LAUNCHD", "1").strip().lower() in ("0", "no", "false", "off"):
        return None
    p = os.environ.get("LABHAND_LAUNCHCTL") or LAUNCHCTL_DEFAULT
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else None


def _ctl(lc, *args):
    try:
        p = subprocess.run([lc, *args], capture_output=True, text=True, timeout=_CTL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _exit_code(printed):
    """Exit code from `launchctl print`: N, -signal (like subprocess), or None while it runs."""
    if _RUNNING.search(printed):
        return None
    m = _EXIT.search(printed)
    if m:
        return int(m.group(1))
    m = _SIGNAL.search(printed)
    if m:
        return -int(m.group(1))
    return None


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _sweep():
    """Remove labhand-utmctl-<pid>-* temp dirs whose caller died mid-call (its finally never ran)."""
    base = tempfile.gettempdir()
    try:
        names = os.listdir(base)
    except OSError:
        return
    for n in names:
        m = _TMP.match(n)
        if m and int(m.group(1)) != os.getpid() and not _alive(int(m.group(1))):
            shutil.rmtree(os.path.join(base, n), ignore_errors=True)


def run(exe, args, timeout):
    """(rc, combined output) of `exe args` run by launchd, rc None = timed out / unknown outcome;
    None = route unavailable AND utmctl provably never ran (the caller may then run it directly)."""
    lc = launchctl_path()
    if lc is None:
        return None
    _sweep()
    domain = f"gui/{os.getuid()}"
    label = f"com.labhand.utmctl.{os.getpid()}.{time.time_ns()}.{secrets.token_hex(4)}"
    watcher = label + ".watch"
    tmp = tempfile.mkdtemp(prefix=f"labhand-utmctl-{os.getpid()}-")
    out, err, plist, wplist, status = (os.path.join(tmp, n) for n in
                                       ("out", "err", "job.plist", "watch.plist", "status"))
    what = f"utmctl {' '.join(args)}"
    try:
        with open(plist, "wb") as f:
            plistlib.dump({"Label": label, "ProgramArguments": [exe, *args], "RunAtLoad": True,
                           "StandardOutPath": out, "StandardErrorPath": err,
                           "ProcessType": "Interactive"}, f)
        with open(wplist, "wb") as f:
            plistlib.dump({"Label": watcher, "RunAtLoad": True, "ProcessType": "Standard",
                           "ProgramArguments": ["/bin/sh", "-c", _WATCH, "labhand-utmctl-watch", lc, domain,
                                                label, watcher, status, str(int(timeout) + _GRACE)]}, f)
        rc, msg = _ctl(lc, "bootstrap", domain, plist, wplist)
        if rc is None:                  # launchctl hung / failed to run: the job may already be running
            return None, f"{what}: launchctl bootstrap gave no answer ({msg.strip()}); job booted out, not retried"
        if rc != 0:                     # launchd refused (no GUI domain: SSH, before login): never ran
            return None
        deadline = time.monotonic() + timeout
        gone = 0
        while True:
            prc, printed = _ctl(lc, "print", f"{domain}/{label}")
            if prc != 0:                # the watcher booted it out: it kept the final print in `status`
                printed = _read(status)
                gone = gone + 1 if not printed else 0
            if printed and _SPAWN_FAILED.search(printed) and _EXIT.search(printed):
                return None             # launchd could not spawn utmctl (78: EX_CONFIG): it never ran
            code = _exit_code(printed) if printed else None
            if code is not None:
                return code, (_read(out) + _read(err)).strip()
            if gone >= 20:
                return None, f"{what}: the launchd job vanished without an exit status"
            if time.monotonic() >= deadline:
                return None, f"{what} did not finish in {timeout}s"
            time.sleep(_POLL)
    finally:
        _ctl(lc, "bootout", f"{domain}/{label}")    # kills it if still running; harmless once exited
        _ctl(lc, "bootout", f"{domain}/{watcher}")
        shutil.rmtree(tmp, ignore_errors=True)
