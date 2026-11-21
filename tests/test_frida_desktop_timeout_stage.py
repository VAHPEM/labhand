# -*- coding: utf-8 -*-
"""win_frida(desktop=True) that times out must still report the stage the driver reached.

Measured 2026-11-21 on the ARM64 Windows VM: run_in_session1 writes the task's output only
when its body completes, so a timed-out desktop call came back with no driver output and the
message said "never reached SCRIPT_LOADED" although the target had been spawned, hooked and
was running. The driver now tees its stdout into a per-call stage file
(`_lh_frida_stage_<token>.txt`, desktop runs only); on a timeout the tool reads it back.
"""
import json
import os
import re
import subprocess
import sys

import pytest

from labhand import _windows_common, remote, windows
from test_frida_timeout_tree import Lab  # noqa: F401  (the fake VM)

STAGES = ("FRIDA_VERSION=17.18.0\nFRIDA_PYTHON=win-amd64 py\nMODE=spawn pid=2516 program=x\n"
          "SCRIPT_LOADED=yes\nRESUMED=yes\n")


@pytest.fixture
def lab(monkeypatch):
    return Lab(monkeypatch)


def _desktop(lab, monkeypatch, staged, result):
    seen = []

    def session1(host, body, **kw):
        m = re.search(r'& "[^"]+" "[^"]+" "(?P<cfg>[^"]+)" 2>&1', body)
        cfg = json.loads(lab.files[m["cfg"]])
        seen.append(cfg)
        if staged is not None and "stage_path" in cfg:
            lab.files[cfg["stage_path"].rsplit("\\", 1)[-1]] = staged
        return result
    monkeypatch.setattr(_windows_common, "_session1", session1)
    return seen


def test_frida_desktop_timeout_stage_reported_from_the_stage_file(lab, monkeypatch):
    seen = _desktop(lab, monkeypatch, STAGES, ("", True))
    r = windows.win_frida("send(1)", program="C:\\x\\t.exe", desktop=True, host="windows")
    assert not r.ok
    assert "hooks loaded and the target was running" in r.summary, r.summary
    assert "never reached SCRIPT_LOADED" not in r.summary
    assert "MODE=spawn pid=2516" in r.summary
    stage = seen[0]["stage_path"].rsplit("\\", 1)[-1]
    assert re.fullmatch(r"_lh_frida_stage_\d{10,}_\d+_[0-9a-f]{8}\.txt", stage)
    assert stage not in lab.files                       # removed after the call


def test_frida_desktop_timeout_stage_before_load(lab, monkeypatch):
    _desktop(lab, monkeypatch, "FRIDA_VERSION=17.18.0\nMODE=spawn pid=7 program=x\n", ("", True))
    r = windows.win_frida("send(1)", program="C:\\x\\t.exe", desktop=True, host="windows")
    assert not r.ok and "never reached SCRIPT_LOADED" in r.summary
    assert "MODE=spawn pid=7" in r.summary              # the stage it did reach is shown


def test_frida_desktop_timeout_stage_no_file_keeps_old_message(lab, monkeypatch):
    _desktop(lab, monkeypatch, None, ("", True))
    r = windows.win_frida("send(1)", program="C:\\x\\t.exe", desktop=True, host="windows")
    assert not r.ok and "never reached SCRIPT_LOADED" in r.summary


def test_frida_desktop_timeout_stage_finished_run_not_doubled(lab, monkeypatch):
    out = STAGES + "SEND \"x\"\nSEND_COUNT=1\nKILLED=2516\n__FRIDA_END__"
    _desktop(lab, monkeypatch, STAGES, (out, False))
    r = windows.win_frida("send('x')", program="C:\\x\\t.exe", desktop=True, host="windows")
    assert r.ok and r.detail.count("SCRIPT_LOADED=yes") == 1


def test_frida_desktop_timeout_stage_only_on_the_desktop_path(lab):
    cfgs = []

    def respond(run, cmd):
        if run:
            m = re.fullmatch(r'"[^"]+" "[^"]+" "(?P<cfg>[^"]+)"', run["command"])
            cfgs.append(json.loads(lab.files[m["cfg"]]))
            return STAGES + "SEND_COUNT=0\n__FRIDA_END__\n__RC=0\n", ""
        return "", ""
    lab.respond = respond
    windows.win_frida("send(1)", program="C:\\x\\t.exe", host="windows")
    assert cfgs and "stage_path" not in cfgs[0]


def test_frida_desktop_timeout_stage_real_driver_tees(tmp_path):
    """The real driver, run locally: everything it prints also lands in the stage file."""
    drv = remote.scratch_name("frida_drv", "py")
    cfg = remote.scratch_name("frida_cfg", "json")
    stage = tmp_path / remote.scratch_name("frida_stage", "txt")
    (tmp_path / drv).write_text(windows._FRIDA_DRIVER, encoding="utf-8")
    (tmp_path / cfg).write_text(json.dumps({"js_path": str(tmp_path / "none.js"),
                                            "max_lines": 5, "stage_path": str(stage)}),
                                encoding="utf-8")
    env = dict(os.environ, PYTHONPATH="")
    p = subprocess.run([sys.executable, "-I", str(tmp_path / drv), cfg], capture_output=True,
                       text=True, timeout=60, cwd=str(tmp_path.parent), env=env)
    staged = stage.read_text(encoding="utf-8")
    assert staged.strip() and staged.strip() in p.stdout.replace("\r", "")
    assert ("FRIDA_MISSING" in staged) or ("FRIDA_VERSION=" in staged), (staged, p.stderr)
