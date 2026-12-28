"""How an action on the real screen ends when something comes in between: a killed server or helper, a second server, a
modal dialog, a second monitor. On a session that plays the real one."""
import contextlib
import json
import os
import signal
import subprocess
import sys
import time

import pytest
from client import family, start_time, until
from real_kit import HERE, Real, Rig, events
from test_real_user import held

LONG = "shift+Left " * 50


@pytest.fixture(scope="module", params=[True, False], ids=["extension", "tree"])
def rig(request, runtime):
    with Rig(runtime, extension=request.param) as r:
        r.extension = request.param
        yield r


@contextlib.contextmanager
def opened(rig, tmp_path, *what):
    log = tmp_path / "log.jsonl"
    pid, window = rig.run("log_app.py", log, *what)
    assert rig.focused(pid)
    yield log, pid, window
    rig.stage.end(pid)


def patient(rig, name, *args):
    """An action; again when our own input was taken for the user's, as it can be on a busy machine."""
    for _ in range(4):
        r = rig.act(name, *args)
        if "user active" not in r["reason"]:
            break
    return r


def inside(rig):
    """What a remote session of ours leaves in the shell: PipeWire's nodes, casts and sessions, the signs in the panel."""
    env = rig.stage.env
    dump = json.loads(subprocess.run(["/usr/bin/pw-dump"], env=env, capture_output=True, timeout=20).stdout)
    paths = [subprocess.run(["/usr/bin/gdbus", "introspect", "--session", "--recurse", "--only-properties", "--dest", name,
                             "--object-path", "/" + name.replace(".", "/")], env=env, capture_output=True, text=True,
                            timeout=20).stdout.count("/Session/") for name in (
                                "org.gnome.Mutter.ScreenCast", "org.gnome.Mutter.RemoteDesktop")]
    signs = rig.stage.shell("Main.panel.statusArea.screenSharing._handles.size")
    return sorted(str(o["info"]["props"].get("node.name")) for o in dump if o["type"].endswith(":Node")), paths, signs


@contextlib.contextmanager
def caught(rig, log, what, arguments, tries=8):
    """A server of its own, stopped in a long action while it holds something: (the server, its helper, its processes, the
    place in the log). The helper stands still (SIGSTOP), so that it cannot let go before the test has done its part. Every
    server that was started has ended when this is over."""
    for _ in range(tries):
        rig.rested()
        seen = len(events(log))
        p = subprocess.Popen([sys.executable, str(HERE / "real_server.py"), rig.target.told(), what, json.dumps(arguments)],
                             stdout=subprocess.PIPE, text=True)
        ours = {}
        try:
            while until(lambda: held(log, seen) or p.poll() is not None, 30, 0.002) and p.poll() is None:
                ours = ours or family(p.pid)
                helper = next((q for q in ours if q != p.pid), None)
                if not helper or not stopped(helper):
                    break
                if holds_still(log, seen):
                    yield p, helper, ours, seen
                    return
                os.kill(helper, signal.SIGCONT)        # it was between two keys: the same server goes on
        finally:
            ended(p, ours)
    raise AssertionError("it never held anything")


def stopped(pid):
    """Stop a process; whether it stands still now."""
    try:
        os.kill(pid, signal.SIGSTOP)
        return bool(until(lambda: "(" in (line := open(f"/proc/{pid}/stat").read()) and
                          line.rsplit(")", 1)[1].split()[0] == "T", 5, 0.001))
    except OSError:
        return False


def holds_still(log, seen):
    """Whether something is held once the events that were on their way have come."""
    until(lambda: not held(log, seen), 0.1, 0.005)
    return bool(held(log, seen))


def ended(p, ours):
    """End a server and its helper, and wait for both."""
    if p.poll() is None:
        p.kill()
    p.wait(20)
    p.stdout.close()
    for pid, start in ours.items():
        if pid != p.pid and start_time(pid) == start:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGCONT)
    assert until(lambda: not [q for q, start in ours.items() if start_time(q) == start], 20), ours


@pytest.mark.parametrize("what", ["drag", "key"])
@pytest.mark.parametrize("killed", ["server", "helper"])
def test_killed_in_the_middle(rig, tmp_path, what, killed):
    if what == "drag" and not rig.extension:
        pytest.skip("no drag without the extension")
    with opened(rig, tmp_path, "sheet") as (log, _, window):
        w = next(w for w in rig.windows() if w["id"] == window)
        rig.real.close()                   # it may hold the lock, and a remote session of its own
        time.sleep(0.3)
        before, arguments = inside(rig), [LONG]
        if what == "drag":
            x, y = w["x"] + 60, w["y"] + w["height"] - 200
            arguments = [x, y, x + 300, y + 150]
        with caught(rig, log, what, arguments) as (p, helper, ours, seen):
            os.kill(p.pid if killed == "server" else helper, signal.SIGKILL)
            at = time.monotonic()
            if killed == "server":
                os.kill(helper, signal.SIGCONT)
            said = p.stdout.read()
            p.wait(20)
            if killed == "helper":
                assert json.loads(said)["status"] == "unverified" and "ended" in json.loads(said)["reason"], said
            assert until(lambda: not held(log, seen), 5, 0.01), held(log, seen)
            print(f"{what}, {killed} killed: all released, last event {(events(log)[-1][0] - at) * 1000:.0f} ms after it")
            assert until(lambda: not [q for q, start in ours.items() if start_time(q) == start], 10)
        assert until(lambda: inside(rig) == before, 10), (before, inside(rig))
        count = len(events(log))
        time.sleep(0.3)
        assert len(events(log)) == count   # nothing goes on
        r = patient(rig, "key", "Home")    # and the next server gets the screen
        assert r["status"] != "refused", r


def test_a_second_server_is_told_who_has_the_screen(rig, tmp_path):
    with opened(rig, tmp_path, "sheet") as (log, pid, _):
        ref = rig.ref("text box", "Field", pid)
        assert rig.act("set_text", ref, "eins")["ok"]
        second = Real(rig.target)
        try:
            mine = second.find("text box", "Field", str(pid))["nodes"][0]["ref"]       # to read needs no lock
            rig.rested()
            for r in (second.set_text(mine, "zwei"), second.key("Home"), second.type("zwei")):
                assert r["status"] == "refused" and \
                    f"in use by the labhand-desktop server with pid {os.getpid()}" in r["reason"], r
            assert events(log, "text")[-1][2] == "eins"
            rig.real.close()               # the first one leaves
            rig.rested()
            assert second.set_text(mine, "zwei")["ok"]
            assert until(lambda: events(log, "text")[-1][2] == "zwei", 3)
        finally:
            second.close()


def test_a_modal_dialog_ends_the_action_and_blocks_what_lies_behind_it(rig, tmp_path):
    for i in range(6):                     # a false stop on a busy machine can come first: then again, with a new window
        (tmp_path / str(i)).mkdir()
        with opened(rig, tmp_path / str(i), "sheet", "dialog") as (log, pid, _):
            ref = rig.ref("text box", "Field", pid)
            r = rig.act("key", "F6 " + "Left Right " * 24)
            if "user active" in r["reason"]:
                continue
            _the_dialog_ended(rig, log, ref, r)
            return
    raise AssertionError("a false stop at every try")


def _the_dialog_ended(rig, log, ref, r):
    assert until(lambda: events(log, "dialog"), 5)
    assert r["status"] == "refused" and "during the action" in r["reason"] and "inputs had been sent" in r["reason"], r
    time.sleep(0.2)
    came = [e[2] for e in events(log, "dialog key")]
    print(f"extension {rig.extension}: {len(came)} keys reached the dialog before it was seen")
    assert len(came) <= (1 if rig.extension else 4)            # without it only the accessibility tree tells, and late
    r = patient(rig, "set_text", ref, "dahinter")
    assert r["status"] == "refused" and "must be answered first" in r["reason"], r
    assert not [e for e in events(log, "text") if e[2]]


def test_the_extension_answers_nobody_without_the_key(rig, tmp_path):
    if not rig.extension:
        pytest.skip("no extension there")
    key = rig.stage.home / ".local/state/labhand-desktop-real/key"
    assert key.stat().st_mode & 0o777 == 0o600 and len(key.read_text()) == 64

    def ask(method, *args):
        done = subprocess.run(["/usr/bin/gdbus", "call", "--session", "-d", "org.gnome.Shell", "-o", "/org/labhand/Hidden",
                               "-m", "org.labhand.Hidden." + method, *args], env=rig.stage.env, capture_output=True,
                              text=True, timeout=20)
        return done.stdout + done.stderr
    with opened(rig, tmp_path, "sheet") as (_, _, window):
        for method, *args in (("Hello", "0" * 64), ("Hello", "null"), ("Hello", ""), ("Windows",), ("State",),
                              ("At", "9", "9"), ("Do", window, "close", "(0,0,0,0)")):
            assert "only labhand may ask" in ask(method, *args), method
        assert "true" in ask("Hello", key.read_text())
        assert "only labhand may ask" in ask("Windows")        # another connection: the key counts for its own only
        assert window in [w["id"] for w in rig.windows()]


def test_two_monitors(runtime, tmp_path):
    with Rig(runtime, monitors=2) as rig, opened(rig, tmp_path, "sheet") as (log, pid, _):
        assert rig.real.status()["monitors"] == 2
        for name, args in (("click", ("", 300, 300)), ("drag", (300, 300, 400, 350)), ("scroll", ("", 300, 300, 1))):
            r = rig.act(name, *args)
            assert r["status"] == "refused" and "more than one monitor" in r["reason"], (name, r)
        assert not events(log, "press", "scroll", "drag")
        assert rig.act("set_text", rig.ref("text box", "Field", pid), "chữ")["status"] == "confirmed"
        r = rig.real.screenshot()
        print("a picture with two monitors:", r["status"], r["reason"], r.get("width"), r.get("height"))
        assert r["ok"] or r["reason"]
