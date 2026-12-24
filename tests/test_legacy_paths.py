# -*- coding: utf-8 -*-
"""A pre-inventory `.env` without KALI_PYTHON / WIN_PYTHON_EXE: the old settings are still
read, the default is derived from the SSH user, and a missing interpreter names the key."""
import pytest

from labhand import _windows_common, hosts, jobs, remote, windows

ENV = {"KALI_HOST": "10.0.0.5", "KALI_USER": "analyst", "WIN_HOST": "10.0.0.10", "WIN_USER": "analyst"}
LIN = "/home/analyst/analysis-venv/bin/python3"
WIN = r"C:\Users\analyst\AppData\Local\Programs\Python\Python314\python.exe"


@pytest.fixture
def legacy():
    hosts.reload(ENV)
    yield hosts.inventory()
    hosts.reload()


def test_legacy_paths_old_settings_are_still_read():
    inv = hosts.load(dict(ENV, KALI_PYTHON="/v/python3", WIN_PYTHON_EXE=r"C:\Py\python.exe"))
    assert inv["kali"].python == "/v/python3" and inv["windows"].python == r"C:\Py\python.exe"
    assert not inv["kali"].python_key and not inv["windows"].python_key


def test_legacy_paths_default_follows_the_ssh_user(legacy):
    k, w = legacy["kali"], legacy["windows"]
    assert (k.python, k.python_key) == (LIN, "KALI_PYTHON")
    assert (w.python, w.python_key) == (WIN, "WIN_PYTHON_EXE")
    assert hosts.legacy_python("linux", "root") == "/root/analysis-venv/bin/python3"
    assert hosts.legacy_python("linux", "") == "python3"
    assert hosts.legacy_python("windows", "") == "python"


def test_legacy_paths_named_inventory_is_unchanged():
    h = hosts.load({"LABHAND_HOSTS": "a", "A_HOST": "h", "A_USER": "u", "A_OS": "linux"})["a"]
    assert (h.python, h.python_key) == ("python3", "")


@pytest.mark.parametrize("shown", [
    f"bash: line 1: {LIN}: No such file or directory",
    f"timeout: failed to run command '{LIN}': No such file or directory",
    f"sh: 1: {LIN}: not found",
    f"timeout: failed to run command \u2018{LIN}\u2019: No such file or directory",
])
def test_legacy_paths_linux_missing_interpreter_says_what_to_set(legacy, shown):
    hint = hosts.missing_python_hint(legacy["kali"], "cmd", shown, "")
    assert "set KALI_PYTHON=" in hint and "\n" not in hint


def test_legacy_paths_windows_missing_interpreter_says_what_to_set(legacy):
    w, cmd = legacy["windows"], f'"{WIN}" "launcher.py" 20 "c.txt"'
    gone = "The system cannot find the path specified."
    assert "set WIN_PYTHON_EXE=" in hosts.missing_python_hint(w, cmd, "", gone)
    # the interpreter ran (__RC=): the message is about the command's own path
    assert hosts.missing_python_hint(w, cmd, "__RC=1", gone) == ""
    assert hosts.missing_python_hint(w, "dir nowhere", "", gone) == ""


@pytest.mark.parametrize("out, err", [
    ("", f"""'"{WIN}"' is not recognized as an internal or external command,\r\n"""),
    (f"& : The term '{WIN}' is not recognized as the name of a cmdlet", ""),
    (f"& : The term '{WIN[:40]}\r\n{WIN[40:]}' is not \r\nrecognized as the name", ""),
])
def test_legacy_paths_windows_not_recognized_says_what_to_set(legacy, out, err):
    w = legacy["windows"]
    assert "set WIN_PYTHON_EXE=" in hosts.missing_python_hint(w, "cmd", out, err)
    # the interpreter ran (__RC=): the message comes from the command itself
    assert hosts.missing_python_hint(w, "cmd", out + "\n__RC=1", err) == ""


def test_legacy_paths_win_frida_desktop_says_what_to_set(legacy, monkeypatch):
    monkeypatch.setattr(remote, "win_samples", lambda host=None: r"C:\Users\analyst\samples")
    monkeypatch.setattr(remote, "write_remote", lambda *a, **k: None)
    monkeypatch.setattr(remote, "remove_quiet", lambda *a, **k: None)
    monkeypatch.setattr(_windows_common, "_sync_to_windows", lambda *a: (True, ""))
    gone = f"& : The term '{WIN}' is not recognized as the name of a cmdlet"
    monkeypatch.setattr(_windows_common, "_session1", lambda *a, **k: (gone, False))
    r = windows.win_frida("send(1)", program=r"C:\x\a.exe", desktop=True, wait=1)
    assert not r.ok and "set WIN_PYTHON_EXE=" in r.summary


def test_legacy_paths_no_hint_for_a_configured_interpreter():
    h = hosts.load(dict(ENV, KALI_PYTHON=LIN))["kali"]
    assert hosts.missing_python_hint(h, "c", f"{LIN}: No such file or directory", "") == ""


class _Channel:
    closed = eof_received = True

    def __init__(self, out, err):
        self._out, self._err = out.encode(), err.encode()

    def recv_ready(self):
        return bool(self._out)

    def recv_stderr_ready(self):
        return bool(self._err)

    def recv(self, n):
        out, self._out = self._out, b""
        return out

    def recv_stderr(self, n):
        err, self._err = self._err, b""
        return err

    def exit_status_ready(self):
        return True

    def close(self):
        pass


def test_legacy_paths_ssh_exec_appends_the_line(legacy, monkeypatch):
    class Stream:
        channel = _Channel("", f"bash: line 1: {LIN}: No such file or directory\n")

    class Client:
        def exec_command(self, cmd, timeout=None):
            return None, Stream(), None

    monkeypatch.setattr(remote, "_get", lambda host: Client())
    _, err = remote.ssh_exec("x", host="kali")
    assert "set KALI_PYTHON=" in err.splitlines()[-1]


def test_legacy_paths_windows_job_start_says_what_to_set(legacy, monkeypatch):
    monkeypatch.setattr(remote, "win_samples", lambda host=None: r"C:\Users\analyst\samples")
    monkeypatch.setattr(remote, "write_remote", lambda *a, **k: None)
    monkeypatch.setattr(remote, "ssh_exec", lambda *a, **k: ("JOB_CREATE_FAILED=9", ""))
    r = jobs.job_start(command="whoami", name="j", host="windows")
    assert not r.ok and "set WIN_PYTHON_EXE=" in r.summary
