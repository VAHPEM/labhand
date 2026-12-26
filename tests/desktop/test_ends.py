"""Nothing of a hidden session stays, however it or its server ends. Looked at from outside: the processes seen while
it ran, anything that carries its mark, its mounts, its folder."""
import os
import signal
import threading
import time

import pytest

from client import Server, family, marked, start_time, until
from labhand.desktop import session


def remains(s, seen):
    with open("/proc/self/mountinfo") as f:
        mounts = [line.split()[4] for line in f if str(s.runtime) in line]
    return {k: v for k, v in {"processes": [p for p, start in seen.items() if start_time(p) == start],
                              "marked": marked(s.runtime), "mounts": mounts, "files": s.sessions()}.items() if v}


def nothing_stays(s, seen, seconds=30):
    assert len(seen) > 8
    until(lambda: not remains(s, seen), seconds)
    assert remains(s, seen) == {}


@pytest.fixture
def busy(server, tmp_path):
    """(server, its processes) with a session, a program, and a daemon that left its parent and dropped the mark."""
    assert server.call("desktop_start")["status"] == "confirmed"
    server.open_form(tmp_path / "state.json")
    server.call("app_open", argv=["/bin/sh", "-c", "env -i setsid sleep 900 & mkdir -p $HOME/a/b; touch $HOME/a/b/c; "
                                  "chmod 500 $HOME/a/b $HOME/a"], wait_s=0)
    seen = family(server.p.pid)
    assert any("sleep" in open(f"/proc/{p}/comm").read() for p in seen)
    return server, seen


def test_after_desktop_stop(busy):
    s, seen = busy
    server_itself = {s.p.pid: seen.pop(s.p.pid)}
    assert s.call("desktop_stop") == {"ok": True, "status": "confirmed", "reason": ""}
    assert remains(s, seen) == {}                      # at once, not a little later
    assert family(s.p.pid).keys() == server_itself.keys()
    assert not s.call("ui_tree")["ok"] and s.call("desktop_status")["running"] is False
    assert s.call("desktop_start")["started"]          # and a new one can follow


def test_after_the_servers_input_closes(busy):
    s, seen = busy
    s.close()
    nothing_stays(s, seen)


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM])
def test_after_a_signal_to_the_server(busy, sig):
    s, seen = busy
    s.p.send_signal(sig)
    s.p.wait(20)
    nothing_stays(s, seen)


def test_input_closes_while_a_call_waits(server):
    server.call("desktop_start")
    seen = family(server.p.pid)
    server.post("tools/call", {"name": "app_open", "arguments": {"argv": ["/bin/sleep", "900"], "wait_s": 120}})
    assert until(lambda: len(family(server.p.pid)) > len(seen), 20)
    began = time.monotonic()
    server.close()
    nothing_stays(server, seen)
    assert time.monotonic() - began < 60


def test_killed_while_it_starts(server):
    server.post("tools/call", {"name": "desktop_start", "arguments": {}})
    assert until(lambda: len(family(server.p.pid)) > 8, 30, 0.01)
    seen = family(server.p.pid)
    server.p.kill()
    server.p.wait(20)
    nothing_stays(server, seen)


def part_of(s, word):
    """The process of a session with `word` in its command line."""
    return next(p for p in family(s.p.pid) if word in open(f"/proc/{p}/cmdline", "rb").read())


def test_a_killed_watcher_is_cleaned_up_after_by_the_server(server):
    server.call("desktop_start")
    seen = family(server.p.pid)
    del seen[server.p.pid]
    os.kill(part_of(server, b"watcher.py"), signal.SIGKILL)
    r = server.call("ui_tree")
    assert not r["ok"] and "has ended" in r["reason"]
    nothing_stays(server, seen)


@pytest.mark.parametrize("processes", [0, 8])
def test_a_watcher_killed_while_it_starts_leaves_nothing(server, processes):
    """As soon as its folder is there, and once the shell is on its way: the server never got the word `ready`."""
    call = server.post("tools/call", {"name": "desktop_start", "arguments": {}})
    assert until(lambda: server.sessions() and len(family(server.p.pid)) > processes, 30, 0.001)
    seen = family(server.p.pid)
    del seen[server.p.pid]
    os.kill(part_of(server, b"watcher.py"), signal.SIGKILL)
    r = server.answer(call)
    assert not r["ok"] and "did not start" in r["reason"]
    assert server.call("desktop_stop")["status"] == "confirmed"
    assert remains(server, seen) == {}                 # at once: the answer said so
    assert server.call("desktop_start")["started"]


SLOW_CHILD = """import os, subprocess, sys, time
folder, program, mark = sys.argv[1:4]
sys.path.insert(0, folder)
import watcher
Real = subprocess.Popen
class Slow(Real):
    def __init__(self, argv, *a, **kw):
        if argv[0] == program:
            own = kw.get("preexec_fn")
            def prepare():
                with open(mark + ".new", "w") as f:
                    f.write(str(os.getpid()))
                os.rename(mark + ".new", mark)
                while os.path.exists(mark):
                    time.sleep(0.01)
                if own:
                    own()
            kw["preexec_fn"] = prepare
        super().__init__(argv, *a, **kw)
subprocess.Popen = Slow
watcher.Watcher().run()
"""


@pytest.mark.parametrize("program", ["/usr/bin/gnome-shell", "/usr/bin/gsettings"])
def test_a_child_that_is_just_being_made_does_not_outlive_the_watcher(runtime, tmp_path, monkeypatch, program):
    """The watcher is killed while a child is still a copy of it, without the session's mark: nobody can find it then.
    The watcher is the real one; only that moment, normally milliseconds, lasts until the test ends it."""
    mark, script, lines = tmp_path / "child", tmp_path / "slow.py", session.Lines
    script.write_text(SLOW_CHILD)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(session, "Lines", lambda argv, env: lines(
        [argv[0], str(script), session.HERE, program, str(mark)] if argv[-1].endswith("/watcher.py") else argv, env))
    s, out, root = session.Session(), {}, runtime / "labhand-desktop"
    call = threading.Thread(target=lambda: out.update(s.start()))
    call.start()
    try:
        assert until(mark.exists, 40, 0.005), out
        child = int(mark.read_text())
        began = start_time(child)
        os.kill(s.watcher.p.pid, signal.SIGKILL)
        call.join(60)
        assert out["ok"] is False and s.stop()["status"] == "confirmed" and os.listdir(root) == []
        assert began and start_time(child) == began    # the moment is met: it lives and was not found
        mark.unlink()                                  # now it goes on to become the program
        until(lambda: os.listdir(root) or start_time(child) != began, 20, 0.002)
        assert start_time(child) != began and os.listdir(root) == []
    finally:
        mark.unlink(missing_ok=True)
        call.join(60)
        s.stop()


def test_a_watcher_killed_while_it_starts_and_the_server_leaves(server):
    server.post("tools/call", {"name": "desktop_start", "arguments": {}})
    assert until(lambda: len(family(server.p.pid)) > 8, 30, 0.01)
    seen = family(server.p.pid)
    os.kill(part_of(server, b"watcher.py"), signal.SIGKILL)
    server.close()                                     # while the call cleans up
    nothing_stays(server, seen)


def test_a_killed_watcher_is_cleaned_up_after_when_the_server_leaves(server):
    server.call("desktop_start")
    seen, watcher = family(server.p.pid), part_of(server, b"watcher.py")
    os.kill(watcher, signal.SIGKILL)
    assert until(lambda: not start_time(watcher), 10)
    server.close()                                     # without another call
    nothing_stays(server, seen)


def test_both_killed_is_cleaned_up_by_the_next_start(server):
    server.call("desktop_start")
    seen, watcher = family(server.p.pid), part_of(server, b"watcher.py")
    os.kill(server.p.pid, signal.SIGSTOP)              # so that it cannot clean up after the watcher
    os.kill(watcher, signal.SIGKILL)
    server.p.kill()
    server.p.wait(20)
    old = server.sessions()
    with Server(server.runtime) as following:
        assert following.call("desktop_start")["started"]
        assert len(old) == 1 and old[0] not in following.sessions() and len(following.sessions()) == 1
        assert until(lambda: not [p for p, start in seen.items() if start_time(p) == start], 10)


def test_a_dead_shell_ends_the_session_and_says_so(server):
    server.call("desktop_start")
    seen = family(server.p.pid)
    shell = part_of(server, b"--headless")
    os.kill(shell, signal.SIGKILL)
    assert until(lambda: not start_time(shell), 10)
    r = server.call("ui_tree")
    assert not r["ok"] and "gnome-shell ended with -9" in r["reason"]
    del seen[server.p.pid]
    nothing_stays(server, seen)
    assert server.call("desktop_start")["started"]


def test_an_unused_session_ends_by_itself(runtime):
    with Server(runtime, LABHAND_DESKTOP_IDLE_MINUTES="0.05") as s:
        s.call("desktop_start")
        seen = family(s.p.pid)
        del seen[s.p.pid]
        nothing_stays(s, seen)
        r = s.call("ui_tree")
        assert not r["ok"] and "nobody used it for 0.05 minutes" in r["reason"]
