"""Ending processes and removing folders, without GNOME."""
import os
import signal
import subprocess
import sys
import time

import pytest

from client import start_time, until
from labhand.desktop import guard, procs

ID = "s-test0001"


@pytest.fixture
def base(tmp_path):
    folder = tmp_path / guard.FOLDER / ID
    folder.mkdir(parents=True)
    return os.path.realpath(folder)


def test_marked_processes_end_and_others_stay():
    ours = subprocess.Popen(["/bin/sleep", "900"], env={guard.MARK: ID})
    deaf = subprocess.Popen(["/bin/sh", "-c", "trap '' TERM; echo; while :; do sleep 0.1; done"],
                            env={guard.MARK: ID, "PATH": "/usr/bin:/bin"}, stdout=subprocess.PIPE)
    other = subprocess.Popen(["/bin/sleep", "900"], env={guard.MARK: ID + "0"})
    try:
        deaf.stdout.readline()
        assert set(procs.marked(ID)) >= {ours.pid, deaf.pid} and other.pid not in procs.marked(ID)
        assert procs.end_processes(ID, term_s=0.3) == {}
        assert ours.wait(5) == -signal.SIGTERM and deaf.wait(5) == -signal.SIGKILL and other.poll() is None
    finally:
        for p in (ours, deaf, other):
            p.kill()
            p.wait()
        deaf.stdout.close()


def test_a_reused_id_is_not_signalled():
    p = subprocess.Popen(["/bin/sleep", "900"])
    try:
        start = start_time(p.pid)
        procs.send(p.pid, start - 1, signal.SIGKILL)
        time.sleep(0.1)
        assert p.poll() is None
        procs.send(p.pid, start, signal.SIGKILL)
        assert p.wait(5) == -signal.SIGKILL
    finally:
        p.kill()
        p.wait()


def test_a_folder_with_locked_parts_is_removed_and_links_are_not_followed(base, tmp_path):
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "file").write_text("x")
    os.makedirs(base + "/a/b")
    open(base + "/a/b/c", "w").close()
    os.symlink(kept, base + "/a/link")
    os.chmod(base + "/a/b", 0o500)
    os.chmod(base + "/a", 0o500)
    assert procs.remove_folder(base) and not os.path.exists(base) and (kept / "file").exists()


def test_only_a_sessions_folder_is_removed(tmp_path):
    with pytest.raises(guard.Refused):
        procs.remove_folder(str(tmp_path))
    assert tmp_path.exists()


def test_sweep_takes_abandoned_sessions_only(base):
    root = os.path.dirname(base)
    in_use, stranger = root + "/s-inuse000", root + "/something"
    os.mkdir(in_use)
    os.mkdir(stranger)
    holder = subprocess.Popen([sys.executable, "-c", "import fcntl, os, sys, time; fd = os.open(sys.argv[1], 0); "
                               "fcntl.flock(fd, 2); print(1, flush=True); time.sleep(900)", in_use],
                              stdout=subprocess.PIPE)
    left = subprocess.Popen(["/bin/sleep", "900"], env={guard.MARK: ID})
    try:
        holder.stdout.readline()
        procs.sweep(root)
        assert sorted(os.listdir(root)) == ["s-inuse000", "something"] and left.wait(5)
        holder.kill()
        holder.wait()
        procs.sweep(root)
        assert until(lambda: os.listdir(root) == ["something"], 5)
    finally:
        for p in (holder, left):
            p.kill()
            p.wait()
        holder.stdout.close()
