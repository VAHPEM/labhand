# -*- coding: utf-8 -*-
"""read_file's cap note reaches a windows page too (P4, 2026-11-21).

_read_file_one clamps `length` to PAGE_MAX and gets the "(asked for N, capped to M ...)"
note; it then handed the already-clamped length to _read_file_sftp, which clamped again,
found nothing to cap and returned an empty note: a windows page asked for 10**7 bytes
came back capped to 11000 with no "continue from the offset" hint, while linux said it.
VM-free: the fakes of tests/test_read_file_seek.py (fake SFTP / in-process python3)."""
from labhand import config, remote, shell
from labhand.output import _clamp_page

from test_read_file_seek import SIZE, _box, _linux_exec, _win_sftp, blob  # noqa: F401

BIG = 10 ** 7


def _note(n):
    return _clamp_page(n)[1]


def test_read_file_cap_note_windows_page_says_it_was_capped(blob, monkeypatch):  # noqa: F811
    root, data = blob
    _win_sftp(root, _box(), monkeypatch)
    r = shell.read_file("/big.bin", offset=0, length=BIG, host="windows")
    assert r.ok
    assert f"bytes 0..{config.PAGE_MAX} (total {SIZE})" in r.summary
    assert r.summary.endswith(_note(BIG)), r.summary
    assert f"asked for {BIG}, capped to {config.PAGE_MAX}" in r.summary


def test_read_file_cap_note_windows_matches_linux_wording(blob, monkeypatch):  # noqa: F811
    root, _ = blob
    _win_sftp(root, _box(), monkeypatch)
    monkeypatch.setattr(remote, "ssh_exec", _linux_exec(root, _box()))
    w = shell._read_file_one("/big.bin", offset=7, length=BIG, host="windows")
    k = shell._read_file_one("big.bin", offset=7, length=BIG, host="kali")
    assert w.ok and k.ok
    # the same summary apart from the path the caller gave
    assert w.summary.replace("/big.bin", "big.bin") == k.summary
    assert _note(BIG) in w.summary


def test_read_file_cap_note_windows_absent_when_not_capped(blob, monkeypatch):  # noqa: F811
    root, _ = blob
    _win_sftp(root, _box(), monkeypatch)
    for n in (4000, config.PAGE_MAX, None, 0):
        r = shell._read_file_one("/big.bin", offset=0, length=n, host="windows")
        assert r.ok and "capped to" not in r.summary, (n, r.summary)


def test_read_file_cap_note_sftp_direct_call_still_clamps(blob, monkeypatch):  # noqa: F811
    """_read_file_sftp called on its own (no caller note) still clamps and says so."""
    root, _ = blob
    _win_sftp(root, _box(), monkeypatch)
    r = shell._read_file_sftp("/big.bin", 0, BIG, "windows")
    assert r.ok and f"bytes 0..{config.PAGE_MAX} " in r.summary
    assert r.summary.endswith(_note(BIG))
