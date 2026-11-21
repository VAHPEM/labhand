"""labhand.windows was split by concern (L8); the facade must keep every name it had.

The name lists below were taken from main before the split (eb4fa2b, `vars(labhand.windows)`).
"""
import ast
import json
import os
import pathlib
import re
import shlex

import pytest

from labhand import (_result, _windows_common, hosts, images, remote, safety, windows,
                     windows_desktop, windows_frida, windows_ui)

ROOT = pathlib.Path(__file__).resolve().parent.parent

# every public (no leading underscore) name of labhand.windows on main -> its home now
PUBLIC_BEFORE = {
    "win_windows": windows_desktop, "win_screenshot": windows_desktop,
    "win_gui_run": windows_desktop,
    "win_ui_tree": windows_ui, "win_ui_click": windows_ui, "win_ui_type": windows_ui,
    "win_key": windows_ui, "win_ui_seq": windows_ui,
    "win_frida": windows_frida,
    "VMResult": _result, "public_tool": _result,
}
PUBLIC_MODULES_BEFORE = {"os": os, "re": re, "json": json, "shlex": shlex,
                         "remote": remote, "hosts": hosts}

# the private names it had, which tests and callers reach through the facade -> home
PRIVATE_BEFORE = {
    "_PS_LIST_WINDOWS": _windows_common, "_PS_SCREENSHOT": _windows_common,
    "_ps_screenshot": _windows_common, "_session1": _windows_common,
    "_win_shot_image": _windows_common, "_win_exists": _windows_common,
    "_sync_to_windows": _windows_common,
    "_PS_DEEP_TEXT": windows_desktop, "_win_gui_run_rest": windows_desktop,
    "_PS_UI_PRELUDE": windows_ui, "_PS_WIN32": windows_ui, "_SENDKEYS_SPECIAL": windows_ui,
    "_UI_DRIVE_TMPL": windows_ui, "_ui_drive_ps": windows_ui,
    "_FRIDA_DRIVER": windows_frida, "_FRIDA_PRELUDE_TMPL": windows_frida,
    "_FRIDA_ARCH_HINT": windows_frida, "_PY_PATH_OK": windows_frida,
    "_frida_python": windows_frida, "_FRIDA_PRELUDE": windows_frida,
    "_PRELUDE_LINES": windows_frida, "_fix_js_lines": windows_frida,
    "_frida_timeout_msg": windows_frida, "_frida_bounded": windows_frida,
    "_frida_kill_target": windows_frida, "_frida_staged": windows_frida,
    "_win_frida_run": windows_frida,
    "_spill": _result, "_find_match": _result, "_security_block": safety,
    "_prepare_image": images, "_wd": None, "_wdw": None,
}

WIN_MODULES = ["windows.py", "_windows_common.py", "windows_desktop.py", "windows_ui.py",
               "windows_frida.py"]
# shared helpers tests replace; the tool modules must look them up at call time
PATCHED_HELPERS = ["_session1", "_win_shot_image", "_sync_to_windows", "_ps_screenshot",
                   "_win_exists"]


@pytest.mark.parametrize("name", sorted(PUBLIC_BEFORE))
def test_windows_split_public_name_same_object(name):
    home = PUBLIC_BEFORE[name]
    assert getattr(windows, name) is getattr(home, name)


@pytest.mark.parametrize("name", sorted(PUBLIC_MODULES_BEFORE))
def test_windows_split_public_module_attr_kept(name):
    assert getattr(windows, name) is PUBLIC_MODULES_BEFORE[name]


@pytest.mark.parametrize("name", sorted(PRIVATE_BEFORE))
def test_windows_split_private_name_same_object(name):
    home = PRIVATE_BEFORE[name]
    if home is None:                                   # aliases of hosts functions
        assert getattr(windows, name) is {"_wd": hosts.workdir,
                                          "_wdw": hosts.workdir_win}[name]
    else:
        assert getattr(windows, name) is getattr(home, name)


def test_windows_split_no_name_lost_or_added():
    now = {k for k in vars(windows) if not k.startswith("__")}
    before = set(PUBLIC_BEFORE) | set(PUBLIC_MODULES_BEFORE) | set(PRIVATE_BEFORE)
    assert now == before


def test_windows_split_tools_live_in_their_module():
    for name, home in PUBLIC_BEFORE.items():
        if name.startswith("win_"):
            assert getattr(windows, name).__module__ == home.__name__


@pytest.mark.parametrize("fname", WIN_MODULES)
def test_windows_split_module_size(fname):
    n = len((ROOT / "labhand" / fname).read_text(encoding="utf-8").splitlines())
    assert n <= 700, f"{fname}: {n} lines"


@pytest.mark.parametrize("fname", ["windows_desktop.py", "windows_ui.py", "windows_frida.py"])
def test_windows_split_helpers_called_through_common(fname):
    """A bare `_session1(...)` (from-imported) would not see a patch of
    labhand._windows_common; every call must be `_wc.<helper>(...)`."""
    tree = ast.parse((ROOT / "labhand" / fname).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "_windows_common":
            assert not {a.name for a in node.names} & set(PATCHED_HELPERS), fname
        if isinstance(node, ast.Name):
            assert node.id not in PATCHED_HELPERS, f"{fname}:{node.lineno} {node.id}"


def test_windows_split_patch_of_common_reaches_every_caller(monkeypatch):
    """Replace _session1 in _windows_common: a tool from each module must hit it."""
    seen = []

    def fake(host, body, **kw):
        seen.append(body)
        return "", True                       # timed out: every tool returns early

    monkeypatch.setattr(_windows_common, "_session1", fake)
    rs = [windows.win_windows(), windows.win_ui_tree(), windows.win_key("a")]
    assert len(seen) == 3, [r.summary for r in rs]
