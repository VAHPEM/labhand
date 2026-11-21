# -*- coding: utf-8 -*-
"""win_frida(python=...): an opt-in native ARM64 interpreter, the x64 default unchanged.

Measured 2026-11-21 on the ARM64 Windows VM: the default interpreter (<NAME>_PYTHON, x64
Python 3.14 + x64 frida 17.18.0 under emulation) cannot hook the ARM64 notepad.exe
("NotSupportedError: missing helper able to handle the given target"); a native ARM64
Python 3.14.7 + frida 17.18.0 (wheel cp37-abi3-win_arm64) can. python="arm64" picks the
inventory key <NAME>_PYTHON_ARM64, any other value is an interpreter path.

VM-free, with the fake lab of tests/test_frida_timeout_tree.py.
"""
import asyncio
import re

import pytest

from labhand import _windows_common, remote, windows
from test_frida_timeout_tree import Lab, PY  # noqa: F401  (Lab: the fake VM)

ARM = "C:\\Users\\lab\\py314arm\\python.exe"
DONE = ("FRIDA_VERSION=17.18.0\nFRIDA_PYTHON=win-arm64 " + ARM + "\nMODE=spawn pid=5 program=x"
        "\nSCRIPT_LOADED=yes\nRESUMED=yes\nSEND \"arm64\"\nSEND_COUNT=1\nKILLED=5\n__FRIDA_END__\n"
        "__RC=0\n")


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.delenv("WINDOWS_PYTHON_ARM64", raising=False)
    return Lab(monkeypatch)


def _runs(lab, out=DONE):
    runs = []

    def respond(run, cmd):
        if run:
            m = re.fullmatch(r'"(?P<py>[^"]+)" "(?P<drv>[^"]+)" "(?P<cfg>[^"]+)"', run["command"])
            runs.append(dict(run, interp=m["py"], driver=lab.files[m["drv"].rsplit("\\", 1)[-1]]))
            return out, ""
        return "", ""
    lab.respond = respond
    return runs


def test_frida_arm64_default_stays_the_host_python(lab):
    runs = _runs(lab)
    r = windows.win_frida("send(1)", program="C:\\Windows\\System32\\notepad.exe",
                          host="windows")
    assert r.ok and [x["interp"] for x in runs] == [PY]
    assert remote.python_for("windows") == PY        # nothing else changed it


def test_frida_arm64_inventory_key(lab, monkeypatch):
    monkeypatch.setenv("WINDOWS_PYTHON_ARM64", "  " + ARM + "  ")
    runs = _runs(lab)
    r = windows.win_frida("send(1)", program="C:\\Windows\\System32\\notepad.exe",
                          host="windows", python="ARM64")
    assert r.ok, r.summary
    assert [x["interp"] for x in runs] == [ARM]
    assert int(runs[0]["limit"]) == 90                # still the tree-killing launcher
    assert "FRIDA_PYTHON=win-arm64" in r.detail and '"arm64"' in r.detail
    # the driver reports which interpreter actually ran it
    # (sysconfig: platform.machine() says ARM64 for the emulated x64 Python too, measured)
    assert 'print("FRIDA_PYTHON=%s %s" % (sysconfig.get_platform(), sys.executable))' \
        in runs[0]["driver"]


def test_frida_arm64_missing_key_refused_before_any_connection(lab):
    r = windows.win_frida("send(1)", program="notepad.exe", host="windows", python="arm64")
    assert not r.ok and "WINDOWS_PYTHON_ARM64" in r.summary and "not set" in r.summary
    assert lab.cmds == [] and lab.files == {}


def test_frida_arm64_explicit_path_and_bad_paths(lab):
    runs = _runs(lab)
    assert windows.win_frida("send(1)", pid=9, host="windows", python=ARM).ok
    assert runs[-1]["interp"] == ARM
    for bad in ('C:\\x\\py.exe" & calc', "C:\\x\\py.exe & calc", "C:\\%PATH%\\py.exe",
                "C:\\x\\py\n.exe", "$(x).exe"):
        n = len(lab.cmds)
        r = windows.win_frida("send(1)", pid=9, host="windows", python=bad)
        assert not r.ok and "not a plain interpreter path" in r.summary, bad
        assert len(lab.cmds) == n                      # refused before running anything
    assert windows.win_frida("send(1)", pid=9, host="windows", python="").ok
    assert runs[-1]["interp"] == PY                    # "" = the default, like None


def test_frida_arm64_desktop_path_uses_it_too(lab, monkeypatch):
    monkeypatch.setenv("WINDOWS_PYTHON_ARM64", ARM)
    bodies = []
    monkeypatch.setattr(_windows_common, "_session1",
                        lambda host, body, **kw: (bodies.append(body), (DONE, False))[1])
    r = windows.win_frida("send(1)", program="C:\\Windows\\System32\\notepad.exe",
                          desktop=True, host="windows", python="arm64")
    assert r.ok, r.summary
    assert bodies and bodies[0].startswith('& "' + ARM + '" "')
    bodies.clear()
    windows.win_frida("send(1)", program="C:\\Windows\\System32\\notepad.exe",
                      desktop=True, host="windows")
    assert bodies[0].startswith('& "' + PY + '" "')     # default unchanged on this path too


def test_frida_arm64_missing_helper_error_names_the_way_out(lab):
    _runs(lab, "FRIDA_VERSION=17.18.0\nMODE=spawn pid=12004 program=notepad.exe\n"
               "FRIDA_ERROR NotSupportedError: missing helper able to handle the given target"
               "\nSEND_COUNT=0\nKILLED=12004\n__FRIDA_END__\n__RC=0\n")
    r = windows.win_frida("send(1)", program="C:\\Windows\\System32\\notepad.exe",
                          host="windows")
    assert not r.ok and "python='arm64'" in r.summary and "_PYTHON_ARM64" in r.summary


def test_frida_arm64_mcp_tool_forwards_python(monkeypatch):
    pytest.importorskip("mcp")
    from labhand import mcp_server
    from labhand._result import VMResult
    seen = {}
    monkeypatch.setattr(windows, "win_frida",
                        lambda script, **kw: (seen.update(kw), VMResult(True, "ok"))[1])
    asyncio.run(mcp_server.mcp.call_tool("win_frida", {"script": "send(1)", "pid": 3,
                                                       "python": "arm64"}))
    assert seen["python"] == "arm64"
    asyncio.run(mcp_server.mcp.call_tool("win_frida", {"script": "send(1)", "pid": 3}))
    assert seen["python"] is None
    schema = {t.name: t for t in asyncio.run(mcp_server.mcp.list_tools())}["win_frida"]
    props = getattr(schema, "inputSchema", None) or getattr(schema, "input_schema")
    assert "python" in props["properties"]
