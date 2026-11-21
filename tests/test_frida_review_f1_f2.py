# -*- coding: utf-8 -*-
"""Review findings F1 / F2 (2026-11-21) on win_frida's non-desktop bounded run.

F1: a spawned target shares the driver's stdout, so it can print `__FRIDA_END__`; a run the
launcher then KILLED at its limit came back ok=True "0 send() line(s)" with no word of the
kill. Now END counts only with the launcher's `__RC=0` and no kill.
F2: after an attach-mode (`pid=`, kill=True) timeout the tool ran `taskkill /F /T /PID n`:
no image filter (a reused pid hit an unrelated process) and the attached process's whole
tree died, while a finished call only frida.kill()s that process. Now: the image name the
driver recorded at attach time, `/FI "IMAGENAME eq ..."`, no `/T`; no image -> no kill.
VM-free: the fake VM of tests/test_frida_timeout_tree.py.
"""
import pytest

from labhand import windows
from test_frida_timeout_tree import Lab, SPAWNED, TARGET, _killed  # noqa: F401


@pytest.fixture
def lab(monkeypatch):
    return Lab(monkeypatch)


HOOK = "Interceptor.attach(ptr(1), {onEnter(){send(1)}})"
FORGED = SPAWNED + "\n__FRIDA_END__"          # END written by the TARGET, then a hang


def _ran(stage, rc, err=""):
    return lambda run, cmd: ((stage + f"\n__RC={rc}\n", err) if run else ("", ""))


def test_frida_forged_end_killed_run_is_not_ok(lab):
    lab.respond = _killed(FORGED)
    r = windows.win_frida(HOOK, program=TARGET, timeout=30, host="windows")
    assert r.ok is False
    assert "KILLED at the 48s limit" in r.summary
    assert "never printed SEND_COUNT" in r.summary            # the lines are lost: say so
    assert "nothing ever hit them" not in (r.detail or "")    # no false hook-lifetime note


def test_frida_forged_end_killed_run_still_kills_the_target(lab):
    lab.respond = _killed(FORGED)
    windows.win_frida(HOOK, program=TARGET, timeout=30, host="windows")
    assert lab.taskkills() == ['taskkill /F /T /PID 4242 /FI "IMAGENAME eq sleeper.exe" 2>&1']


def test_frida_forged_end_with_driver_crash_is_rc_not_ok(lab):
    lab.respond = _ran(FORGED + "\nTraceback ...\nboom", 1)
    r = windows.win_frida(HOOK, program=TARGET, host="windows")
    assert not r.ok and "exited (rc=1) without finishing" in r.summary


def test_frida_forged_end_without_launcher_rc_is_a_timeout(lab):
    # the SSH read gave up before the launcher reported: no __RC, not a finished run
    lab.respond = lambda run, cmd: ((FORGED, "\n(TIMEOUT after 115s)") if run else ("", ""))
    r = windows.win_frida(HOOK, program=TARGET, host="windows")
    assert not r.ok and "did not finish" in r.summary


def test_frida_forged_end_plain_kill_says_killed(lab):
    lab.respond = _killed(SPAWNED)
    r = windows.win_frida(HOOK, program=TARGET, timeout=30, host="windows")
    assert not r.ok and "KILLED at the 48s limit" in r.summary


def test_frida_forged_end_real_finish_still_ok(lab):
    lab.respond = _ran(SPAWNED + '\nSEND 1\nSEND_COUNT=1\nKILLED=4242\n__FRIDA_END__', 0)
    r = windows.win_frida(HOOK, program=TARGET, host="windows")
    assert r.ok and r.summary.startswith("win_frida: 1 send() line")
    assert lab.taskkills() == []


def test_frida_forged_end_frida_missing_still_reported(lab):
    lab.respond = _ran("FRIDA_MISSING ModuleNotFoundError: x\n__FRIDA_END__", 0)
    r = windows.win_frida(HOOK, program=TARGET, host="windows")
    assert not r.ok and "not importable" in r.summary


ATT = "FRIDA_VERSION=17.18.0\nMODE=attach pid=777 image=notepad.exe\nSCRIPT_LOADED=yes"


def test_frida_attach_kill_filters_on_image_and_no_tree(lab):
    lab.respond = _killed(ATT)
    r = windows.win_frida("send(1)", pid=777, host="windows")          # kill=True default
    assert not r.ok
    assert lab.taskkills() == ['taskkill /F /PID 777 /FI "IMAGENAME eq notepad.exe" 2>&1']


def test_frida_attach_kill_unknown_image_kills_nothing(lab):
    for stage in ("FRIDA_VERSION=17.18.0\nMODE=attach pid=777 image=?\nSCRIPT_LOADED=yes",
                  "FRIDA_VERSION=17.18.0"):             # lookup failed / never got there
        lab.cmds.clear()
        lab.respond = _killed(stage)
        r = windows.win_frida("send(1)", pid=777, host="windows")
        assert lab.taskkills() == [] and "TARGET_KILL pid=777: skipped" in r.summary


def test_frida_attach_kill_ignores_line_for_other_pid(lab):
    lab.respond = _killed(ATT.replace("pid=777", "pid=778"))
    windows.win_frida("send(1)", pid=777, host="windows")
    assert lab.taskkills() == []


def test_frida_attach_kill_never_uses_a_spawn_line(lab):
    # attach mode never spawns: a MODE=spawn line there is not the driver's and is ignored
    lab.respond = _killed(ATT + "\nMODE=spawn pid=4 program=C:\\x\\evil.exe")
    windows.win_frida("send(1)", pid=777, host="windows")
    assert lab.taskkills() == ['taskkill /F /PID 777 /FI "IMAGENAME eq notepad.exe" 2>&1']


def test_frida_attach_kill_unfilterable_image_is_skipped(lab):
    lab.respond = _killed(ATT.replace("notepad.exe", 'we"ird&.exe'))
    r = windows.win_frida("send(1)", pid=777, host="windows")
    assert lab.taskkills() == [] and "cannot be filtered" in r.summary


def test_frida_attach_kill_false_leaves_it(lab):
    lab.respond = _killed(ATT)
    windows.win_frida("send(1)", pid=777, kill=False, host="windows")
    assert lab.taskkills() == []


def test_frida_attach_kill_driver_records_the_image():
    d = windows._FRIDA_DRIVER
    assert 'print("MODE=attach pid=%d image=%s" % (pid, _img or "?"))' in d
    assert "enumerate_processes()" in d


def test_frida_attach_kill_crlf_output(lab):
    # the real launcher output has CRLF line ends (live 2026-11-21: the image was missed
    # and the attached process left running)
    lab.respond = _killed(ATT.replace("\n", "\r\n"))
    windows.win_frida("send(1)", pid=777, host="windows")
    assert lab.taskkills() == ['taskkill /F /PID 777 /FI "IMAGENAME eq notepad.exe" 2>&1']
