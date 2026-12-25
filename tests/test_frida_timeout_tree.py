# -*- coding: utf-8 -*-
"""win_frida without desktop=True must have a REAL, tree-killing timeout (docs/DESIGN.md
invariant "a killed call never leaves a process running on the VM").

Measured 2026-11-21 on the ARM64 Windows VM before the fix: the non-desktop driver ran under
a bare `ssh_exec(read_timeout=timeout+30)`; a call that hit its timeout returned while
cmd -> the driver's python -> the spawned target (a child of the driver) kept running.
Now the driver runs under `remote.win_run_bounded` (taskkill /T /F of the whole tree at the
limit) and the target pid the driver printed is killed once more, by pid + image name.

VM-free: the SFTP side is a dict, `ssh_exec` is a recorder with a per-test responder that
plays the remote launcher (`__TIMEOUT_KILLED__` / `__RC=`), as tests/test_scratch_unique.py.
"""
import json
import re

import pytest

from labhand import _windows_common, remote, windows

WINHOME = "C:\\Users\\test"
WINS = WINHOME + "\\" + remote._wdw()
PY = remote.python_for("windows")
TARGET = "C:\\lab\\sleeper.exe"
LAUNCH = re.compile(r'"(?P<py>[^"]+)" "(?P<launcher>[^"]+\\_lh_winrun_[^"]+\.py)" '
                    r'(?P<limit>\d+) "(?P<cmdfile>_lh_wincmd_[^"]+\.txt)"')


class Lab:
    def __init__(self, monkeypatch):
        self.files, self.cmds = {}, []
        self.respond = lambda run, cmd: ("", "")
        monkeypatch.setitem(remote._WIN_HOME, "windows", WINHOME)
        monkeypatch.setattr(remote, "write_remote", self._write)
        monkeypatch.setattr(remote, "read_bytes", self._read)
        monkeypatch.setattr(remote, "remove_quiet", self._remove)
        monkeypatch.setattr(remote, "ssh_exec", self._ssh)
        monkeypatch.setattr(_windows_common, "_sync_to_windows", lambda p, h: (True, ""))

    def _write(self, path, content, host=None):
        self.files[path.rsplit("/", 1)[-1]] = content

    def _read(self, path, host=None):
        name = path.rsplit("/", 1)[-1]
        if name not in self.files:
            raise IOError(2, "No such file", path)
        c = self.files[name]
        return c.encode() if isinstance(c, str) else c

    def _remove(self, names, host=None):
        for n in names:
            self.files.pop(n, None)

    def _ssh(self, cmd, host=None, read_timeout=None):
        self.cmds.append((cmd, read_timeout))
        m = LAUNCH.fullmatch(cmd)
        run = None
        if m:
            run = dict(m.groupdict(), command=self.files[m["cmdfile"]],
                       launcher_src=self.files[m["launcher"].rsplit("\\", 1)[-1]],
                       read_timeout=read_timeout)
        return self.respond(run, cmd)

    def taskkills(self):
        return [c for c, _ in self.cmds if c.lower().startswith("taskkill")]


@pytest.fixture
def lab(monkeypatch):
    return Lab(monkeypatch)


def _killed(stage):
    """What the remote launcher returns when it killed the tree at the limit."""
    return lambda run, cmd: ((stage + "\n__TIMEOUT_KILLED__ after 45s (whole process tree)\n"
                              "__RC=124\n", "") if run else ("SUCCESS: killed", ""))


SPAWNED = ("FRIDA_VERSION=17.18.0\nMODE=spawn pid=4242 program=" + TARGET
           + "\nSCRIPT_LOADED=yes\nRESUMED=yes")


def test_frida_timeout_tree_driver_runs_under_the_tree_killing_launcher(lab):
    runs = []

    def respond(run, cmd):
        if run:
            m = re.fullmatch(r'"[^"]+" "[^"]+" "(?P<cfg>[^"]+)"', run["command"])
            run["cfg"] = json.loads(lab.files[m["cfg"]])     # removed after the call
            runs.append(run)
            return SPAWNED + "\nSEND \"hi\"\nSEND_COUNT=1\nKILLED=4242\n__FRIDA_END__\n__RC=0\n", ""
        return "", ""
    lab.respond = respond
    r = windows.win_frida("send('hi')", program=TARGET, wait=8, timeout=90, host="windows")
    assert r.ok, r.summary
    assert len(runs) == 1, lab.cmds                # the driver went through the launcher
    run = runs[0]
    assert run["launcher_src"] == remote._WIN_LAUNCHER and "taskkill" in run["launcher_src"]
    assert int(run["limit"]) == 90                 # the call's own timeout is the kill limit
    m = re.fullmatch(r'"(?P<py>[^"]+)" "(?P<drv>[^"]+)" "(?P<cfg>[^"]+)"', run["command"])
    assert m and m["py"] == PY and m["drv"].startswith(WINS + "\\_lh_frida_drv_")
    assert run["cfg"]["program"] == TARGET
    assert "__RC=" not in r.detail and "__FRIDA_END__" not in r.detail
    assert lab.taskkills() == []                   # a finished call kills nothing extra
    # no bare `"python" "drv" "cfg"` exec outside the launcher any more
    assert not any(re.fullmatch(r'"[^"]+" "[^"]+_lh_frida_drv_[^"]+" "[^"]+"', c)
                   for c, _ in lab.cmds)


def test_frida_timeout_tree_spawned_target_killed_by_pid_and_image(lab):
    lab.respond = _killed(SPAWNED)
    r = windows.win_frida("send('hi')", program=TARGET, wait=8, timeout=90, host="windows",
                          kill=False)                   # even with kill=False: it timed out
    assert not r.ok
    assert "did not finish within 90s" in r.summary, r.summary
    assert lab.taskkills() == ['taskkill /F /T /PID 4242 /FI "IMAGENAME eq sleeper.exe" 2>&1']
    assert "TARGET_KILL pid=4242" in r.summary
    assert "__TIMEOUT_KILLED__" not in r.summary and "__RC=" not in r.summary


def test_frida_timeout_tree_spawn_name_without_extension_gets_exe(lab):
    lab.respond = _killed(SPAWNED.replace(TARGET, "C:\\lab\\sleeper"))
    windows.win_frida("send(1)", program="C:\\lab\\sleeper", host="windows")
    assert lab.taskkills() == ['taskkill /F /T /PID 4242 /FI "IMAGENAME eq sleeper.exe" 2>&1']


def test_frida_timeout_tree_stuck_before_spawn_relies_on_tree_kill(lab):
    killed = _killed("FRIDA_VERSION=17.18.0")           # killed before any pid was printed
    limits = []

    def respond(run, cmd):
        if run:
            limits.append(int(run["limit"]))
        return killed(run, cmd)
    lab.respond = respond
    r = windows.win_frida("send(1)", program=TARGET, wait=20, timeout=70, host="windows")
    assert not r.ok and "never reached SCRIPT_LOADED" in r.summary
    assert limits == [70]               # the launcher's taskkill /T took the whole tree
    assert lab.taskkills() == []        # no pid known, nothing more to target


def test_frida_timeout_tree_attached_target_follows_kill(lab):
    att = "FRIDA_VERSION=17.18.0\nMODE=attach pid=777 image=target.exe\nSCRIPT_LOADED=yes"
    lab.respond = _killed(att)
    r = windows.win_frida("send(1)", pid=777, host="windows")          # kill=True default
    assert not r.ok
    # review F2: by pid AND the image recorded at attach time, and only that process
    assert lab.taskkills() == ['taskkill /F /PID 777 /FI "IMAGENAME eq target.exe" 2>&1']
    lab.cmds.clear()
    r = windows.win_frida("send(1)", pid=777, kill=False, host="windows")
    assert not r.ok and lab.taskkills() == []           # not this call's process: left alone


def test_frida_timeout_tree_ssh_read_gave_up_still_kills_target(lab):
    # the SSH read timed out before the launcher reported (no __RC line at all)
    lab.respond = lambda run, cmd: ((SPAWNED, "\n(TIMEOUT after 115s - the command was "
                                     "still running)") if run else ("", ""))
    r = windows.win_frida("send(1)", program=TARGET, host="windows")
    assert not r.ok and "did not finish" in r.summary
    assert len(lab.taskkills()) == 1 and "/PID 4242" in lab.taskkills()[0]


def test_frida_timeout_tree_driver_crash_is_not_a_timeout(lab):
    lab.respond = lambda run, cmd: ((SPAWNED + "\nTraceback ...\nMemoryError\n__RC=1\n", "")
                                    if run else ("", ""))
    r = windows.win_frida("send(1)", program=TARGET, host="windows")
    assert not r.ok and "exited (rc=1) without finishing" in r.summary
    assert "MemoryError" in r.summary
    assert len(lab.taskkills()) == 1                    # its target is cleaned up too


def test_frida_timeout_tree_finished_then_teardown_killed_keeps_the_lines(lab):
    # review F1: a kill at the limit is never a finished run, even after an END line; the
    # lines the driver printed before the kill are kept in detail
    lab.respond = _killed(SPAWNED + "\nSEND \"x\"\nSEND_COUNT=1\nKILLED=4242\n__FRIDA_END__")
    r = windows.win_frida("send('x')", program=TARGET, host="windows")
    assert not r.ok and "KILLED" in r.summary and "SEND_COUNT=1" in r.summary
    assert 'SEND "x"' in r.detail


def test_frida_timeout_tree_unfilterable_image_is_not_killed_blind(lab):
    lab.respond = _killed(SPAWNED.replace(TARGET, 'C:\\lab\\we"ird&.exe'))
    r = windows.win_frida("send(1)", program="C:\\lab\\we&ird.exe", host="windows")
    assert lab.taskkills() == [] and "skipped" in r.summary


def test_frida_timeout_tree_kill_failure_keeps_the_result(lab):
    def respond(run, cmd):
        if run:
            return _killed(SPAWNED)(run, cmd)
        raise EOFError("connection lost")
    lab.respond = respond
    r = windows.win_frida("send(1)", program=TARGET, host="windows")
    assert not r.ok and "TARGET_KILL_FAILED pid=4242: EOFError" in r.summary


def test_frida_timeout_tree_rc_found_despite_launcher_stderr(lab):
    # the launcher's own stderr arrives after its __RC line: still a crash, not a timeout
    lab.respond = lambda run, cmd: ((SPAWNED + "\nboom\n__RC=3\n", "Warning: something\n")
                                    if run else ("", ""))
    r = windows.win_frida("send(1)", program=TARGET, host="windows")
    assert not r.ok and "exited (rc=3)" in r.summary and "Warning: something" in r.summary


def test_frida_timeout_tree_forged_spawn_line_from_target_ignored(lab):
    # the target (resumed after the driver's MODE line) prints a forged one: the first wins
    lab.respond = _killed(SPAWNED + "\nMODE=spawn pid=4 program=C:\\x\\sleeper.exe")
    windows.win_frida("send(1)", program=TARGET, host="windows")
    assert lab.taskkills() == ['taskkill /F /T /PID 4242 /FI "IMAGENAME eq sleeper.exe" 2>&1']
