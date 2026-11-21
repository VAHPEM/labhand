# -*- coding: utf-8 -*-
"""read_file pages by seek: only the requested window is read on linux and windows hosts
(L5, 2026-11-21). VM-free: the linux side runs the exact python3 snippet read_file sends,
in-process, against a real temp file with an `open` that counts the bytes it hands out;
the windows side gets a fake SFTP whose file objects count the bytes read.

Each case is also compared with a reference copy of the pre-seek implementation (whole
read + slice): the output (ok, summary, detail, known) must be identical."""
import base64
import contextlib
import io
import os
import shlex
import traceback

import pytest

from labhand import remote, shell
from labhand._result import VMResult, _find_match
from labhand.output import _clamp_page

SIZE = 1 << 20          # 1 MiB test file


# ---------------------------------------------------------------- shared fixtures

@pytest.fixture
def blob(tmp_path):
    """A 1 MiB file with multi-byte UTF-8 characters all over it (3-byte '€' at
    positions that land on page edges) and a short tail."""
    unit = ("abc€" * 1000).encode("utf-8")       # 6000 bytes, '€' = 3 bytes
    data = (unit * (SIZE // len(unit) + 1))[:SIZE]
    (tmp_path / "big.bin").write_bytes(data)
    (tmp_path / "empty.txt").write_bytes(b"")
    return tmp_path, data


class _Counting:
    """A file wrapper that counts every byte it returns."""
    def __init__(self, f, box):
        self._f, self._box = f, box

    def read(self, n=-1):
        d = self._f.read(n)
        self._box["read"] += len(d)
        return d

    def __getattr__(self, name):
        return getattr(self._f, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._f.close()


def _linux_exec(workdir, box):
    """A fake remote.ssh_exec: runs the `python3 -c <py>` read_file sends, in-process,
    cwd = `workdir`, with `open` counting the bytes read. Returns (stdout, stderr)."""
    def ssh_exec(cmd, host=None, read_timeout=None):
        argv = shlex.split(cmd)
        py = argv[argv.index("-c") + 1]
        box["cmds"].append(cmd)
        out, old = io.StringIO(), os.getcwd()

        def _open(p, mode="r", *a, **k):
            return _Counting(open(p, mode, *a, **k), box)
        try:
            os.chdir(workdir)
            with contextlib.redirect_stdout(out):
                exec(compile(py, "<remote>", "exec"), {"open": _open})
        except BaseException:  # noqa: BLE001 - the remote side prints a traceback
            return out.getvalue(), traceback.format_exc()
        finally:
            os.chdir(old)
        return out.getvalue(), ""
    return ssh_exec


class _FakeSFTPFile:
    def __init__(self, path, box):
        if os.path.isdir(path) or not os.path.exists(path):
            raise IOError(2, "No such file")
        self._f, self._box = open(path, "rb"), box
        self._size = os.path.getsize(path)

    def stat(self):
        return type("A", (), {"st_size": self._size})()

    def seek(self, off, whence=0):
        self._f.seek(off, whence)

    def read(self, n=None):
        d = self._f.read() if n is None or n < 0 else self._f.read(n)
        self._box["read"] += len(d)
        return d

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class _FakeSFTP:
    def __init__(self, root, box):
        self.root, self.box = root, box

    def _p(self, p):
        return os.path.join(self.root, p.lstrip("/"))

    def open(self, p, mode="r", *a, **k):
        self.box["paths"].append(p)
        return _FakeSFTPFile(self._p(p), self.box)

    file = open                                    # paramiko alias (old read_bytes used it)

    def stat(self, p):
        return type("A", (), {"st_size": os.path.getsize(self._p(p))})()


def _win_sftp(root, box, monkeypatch):
    sftp = _FakeSFTP(root, box)
    monkeypatch.setattr(remote, "_sftp_op", lambda host, fn, quick=False: fn(sftp))
    monkeypatch.setattr(remote, "is_windows", lambda h: h == "windows")


def _box():
    return {"read": 0, "cmds": [], "paths": []}


# --------------------------------------------- reference: the pre-seek implementation

def _old_kali(path, offset, length, data_or_err, total=None):
    """The pre-2026-11-21 linux read_file after the remote side returned (whole read)."""
    offset = int(offset or 0)
    length, cap_note = _clamp_page(length)
    if isinstance(data_or_err, Exception):
        return VMResult(False, f"read_file: {path} does not exist on kali "
                                 "(nothing was saved there yet).")
    d = data_or_err
    raw = d[offset:offset + length]
    body = raw.decode("utf-8", "replace")
    end = offset + len(raw)
    if not raw and offset >= len(d):
        return VMResult(False, f"read_file: offset {offset} is at/after the end of "
                                 f"{path} (total {len(d)} bytes) - there is nothing "
                                 "more to read in this file; you already have all of it.")
    return VMResult(True, f"read {path} bytes {offset}..{end} (total {len(d)}){cap_note}",
                      detail=f"[{path} {offset}..{end}/{len(d)}]\n" + body,
                      known=[f"read_file {path}[{offset}:{end}]"], match=_find_match(body))


def _old_win(path, offset, length, data):
    offset = int(offset or 0)
    # the pre-seek path clamped twice and dropped the cap note on windows; since the
    # cap-note fix (test_read_file_cap_note_*) a windows page carries it like linux.
    length, cap_note = _clamp_page(length)
    s = data[offset:offset + length]
    body = s.decode("utf-8", "replace")
    end = offset + len(s)
    if not s and offset >= len(data):
        return VMResult(False, f"read_file: offset {offset} is at/after the end of "
                                 f"{path} (total {len(data)} bytes) - you already have "
                                 "all of it.")
    return VMResult(True, f"read {path} bytes {offset}..{end} (total {len(data)}){cap_note}",
                      detail=f"[{path} {offset}..{end}/{len(data)}]\n" + body,
                      known=[f"read_file {path}[{offset}:{end}]"], match=_find_match(body))


def _same(a, b):
    assert (a.ok, a.summary, a.detail, a.known, a.match) == \
           (b.ok, b.summary, b.detail, b.known, b.match)


# offset/length pairs: start, middle, a '€' cut at both window edges, near the end,
# exactly the end, past EOF, length 0 (= default page), a capped length, negative offsets
CASES = [(0, 4000), (1, 4000), (5998, 10), (6001, 7), (SIZE - 100, 4000), (SIZE - 4000, 4000),
         (SIZE, 4000), (SIZE + 5, 10), (10, 0), (0, 10 ** 7), (-50, 4000), (-50, 20),
         (-(SIZE + 10), 30), (0, None), (None, 5), (SIZE - 1, 1)]


# ---------------------------------------------------------------- linux

def test_read_file_seek_linux_reads_only_the_window(blob, monkeypatch):
    root, data = blob
    box = _box()
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, box))
    r = shell.read_file("big.bin", offset=SIZE - 4000, length=4000, host="kali")
    assert r.ok and f"bytes {SIZE - 4000}..{SIZE} (total {SIZE})" in r.summary
    assert r.detail.endswith(data[-4000:].decode("utf-8", "replace"))
    # the whole-file read handed out SIZE bytes; the window read hands out 4000
    assert box["read"] <= 4000, box["read"]


@pytest.mark.parametrize("offset,length", CASES)
def test_read_file_seek_linux_output_identical_to_whole_read(blob, monkeypatch, offset, length):
    root, data = blob
    box = _box()
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, box))
    new = shell._read_file_one("big.bin", offset=offset, length=length, host="kali")
    _same(new, _old_kali("big.bin", offset, length, data))
    n = _clamp_page(length)[0]
    assert box["read"] <= max(n, 0)


def test_read_file_seek_linux_missing_dir_and_empty(blob, monkeypatch):
    root, _ = blob
    (root / "adir").mkdir()
    box = _box()
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, box))
    r = shell._read_file_one("nope.txt", host="kali")
    assert not r.ok and "does not exist on kali" in r.summary
    r = shell._read_file_one("adir", host="kali")
    assert not r.ok and r.summary.startswith("read_file failed:") and "Directory" in r.summary
    r = shell._read_file_one("empty.txt", host="kali")
    _same(r, _old_kali("empty.txt", 0, 4000, b""))


def test_read_file_seek_linux_non_regular_file_still_read_whole(blob, monkeypatch):
    """/proc files report st_size 0: they keep the whole read (else they would look empty)."""
    root, _ = blob
    box = _box()
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, box))
    real = os.fstat
    monkeypatch.setattr(os, "fstat", lambda fd: os.stat_result(
        (0o020644,) + tuple(real(fd))[1:6] + (0,) + tuple(real(fd))[7:]))   # char dev, size 0
    r = shell._read_file_one("big.bin", offset=10, length=5, host="kali")
    assert r.ok and f"bytes 10..15 (total {SIZE})" in r.summary


def test_read_file_seek_linux_command_has_no_whole_read(monkeypatch):
    cmds = []
    monkeypatch.setattr(remote, "ssh_exec", lambda cmd, host=None, read_timeout=None:
                        cmds.append(cmd) or ("3|" + base64.b64encode(b"abc").decode(), ""))
    shell._read_file_one("x'y\".txt", offset=7, length=9, host="kali")
    py = shlex.split(cmds[0])[-1]
    assert ").read()" not in py.split("else:")[0] and "f.seek(a)" in py
    assert "open('x\\'y\".txt','rb')" in py                    # repr-quoted path, as before


# ---------------------------------------------------------------- windows

def test_read_file_seek_windows_reads_only_the_window(blob, monkeypatch):
    root, data = blob
    box = _box()
    _win_sftp(root, box, monkeypatch)
    monkeypatch.setattr(shell, "_wd", lambda: "")
    monkeypatch.setattr(shell, "_wdw", lambda: "")
    r = shell.read_file("/big.bin", offset=SIZE - 4000, length=4000, host="windows")
    assert r.ok and f"bytes {SIZE - 4000}..{SIZE} (total {SIZE})" in r.summary
    assert r.detail.endswith(data[-4000:].decode("utf-8", "replace"))
    assert box["read"] <= 4000, box["read"]


@pytest.mark.parametrize("offset,length", CASES)
def test_read_file_seek_windows_output_identical_to_whole_read(blob, monkeypatch, offset, length):
    root, data = blob
    box = _box()
    _win_sftp(root, box, monkeypatch)
    new = shell._read_file_one("/big.bin", offset=offset, length=length, host="windows")
    _same(new, _old_win("/big.bin", offset, length, data))
    assert box["read"] <= max(_clamp_page(length)[0], 0)


def test_read_file_seek_windows_missing_dir_and_empty(blob, monkeypatch):
    root, _ = blob
    (root / "adir").mkdir()
    box = _box()
    _win_sftp(root, box, monkeypatch)
    for p in ("/nope.txt", "/adir"):
        r = shell._read_file_one(p, host="windows")
        assert not r.ok and "does not exist on windows" in r.summary
    _same(shell._read_file_one("/empty.txt", host="windows"), _old_win("/empty.txt", 0, 4000, b""))


def test_read_file_seek_windows_unknown_size_falls_back_to_whole_read(blob, monkeypatch):
    root, data = blob
    box = _box()
    _win_sftp(root, box, monkeypatch)
    monkeypatch.setattr(_FakeSFTPFile, "stat", lambda self: type("A", (), {"st_size": None})())
    _same(shell._read_file_one("/big.bin", offset=5, length=9, host="windows"),
          _old_win("/big.bin", 5, 9, data))


# ---------------------------------------------------------------- cross-host fallback

def test_read_file_seek_fallback_windows_to_kali_reads_only_the_window(blob, monkeypatch):
    """Asked on windows, the file lives on kali: the fallback page is a window read too,
    and the 'found on host X' wording is unchanged."""
    root, data = blob
    winroot = root / "win"
    winroot.mkdir()
    box = _box()
    _win_sftp(str(winroot), box, monkeypatch)
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, box))
    monkeypatch.setattr(shell, "_wd", lambda: "")
    monkeypatch.setattr(shell, "_wdw", lambda: "")
    from labhand import hosts
    monkeypatch.setattr(hosts, "names", lambda: ["kali", "windows"])
    r = shell.read_file("big.bin", offset=SIZE - 10, length=4000, host="windows")
    assert r.ok and r.summary.startswith(
        "read_file: 'big.bin' is NOT on windows but IS on kali - served it from kali. "
        f"read big.bin bytes {SIZE - 10}..{SIZE} (total {SIZE})")
    assert r.known == [f"read_file big.bin[{SIZE - 10}:{SIZE}]  (file lives on kali, not windows)"]
    assert box["read"] <= 4000
