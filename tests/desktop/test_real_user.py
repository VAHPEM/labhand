"""The user touches mouse or keyboard while labhand acts on a session that plays the real one: a second client plays the
hand. The times are those of the program that got the input, on the clock that all processes share. Prints them (-s)."""
import os
import random
import shutil
import threading
import time

import pytest
from client import until
from real_kit import HERE, Real, Rig, events

from labhand.desktop import real_command

TRIALS = 40
F9 = 0xffc6
LIMIT_S = 0.2
MISSED = {"key": 2, "move": 8}             # a key is two inputs; a real mouse sends more than the one that comes here
MISSED_BUSY = 12                           # more work than cores: the shell itself then takes long to tell (docs/DESKTOP-REAL.md)
# what the sign ends: the first two (input and screen) are those of the user's hand, which has no keyboard but this one
SIGNS = "[...Main.panel.statusArea.screenSharing._handles].slice(2)"


@pytest.fixture(scope="module")
def rig(runtime):
    with Rig(runtime) as r:
        yield r


@pytest.fixture
def sheet(rig, tmp_path):
    log = tmp_path / "log.jsonl"
    pid, window = rig.run("log_app.py", log, "sheet")
    assert rig.focused(pid)
    w = next(w for w in rig.windows() if w["id"] == window)
    yield rig, log, w
    rig.target.resume()
    rig.stage.end(pid)


class Call(threading.Thread):
    """A call of a tool, under way."""

    def __init__(self, rig, name, *args):
        super().__init__()
        self.rig, self.name_, self.args, self.answer = rig, name, args, None
        rig.rested()
        self.start()

    def run(self):
        self.answer = getattr(self.rig.real, self.name_)(*self.args)

    def ended(self):
        self.join(30)
        assert self.answer, "no answer"
        return self.answer


FALSE = []                                 # stops without a hand: on a busy machine our own input arrives too late


def begin(rig, w, what, log):
    """A long drag or a long typing, seen by the program to be under way."""
    for _ in range(3):
        call, seen, under_way = attempt(rig, w, what, log)
        if under_way:
            return call, seen
        r = call.ended()
        assert "user active" in r["reason"], r
        FALSE.append(what)
        print("stopped without a hand:", r["reason"])
    raise AssertionError("three false stops in a row")


def attempt(rig, w, what, log):
    seen = len(events(log))
    if what == "drag":
        x, y = w["x"] + 60, w["y"] + w["height"] - 200
        call = Call(rig, "drag", x, y, x + 300, y + 150)
    else:
        call = Call(rig, "key", "Left Right " * 25)
    kind = "drag" if what == "drag" else "key"
    until(lambda: any(e[1] == kind for e in events(log)[seen:]) or not call.is_alive(), 10, 0.01)
    return call, seen, call.is_alive()


def held(log, seen):
    """Keys and buttons that went down and did not come up."""
    down = []
    for _, kind, *more in events(log)[seen:]:
        if kind in ("key", "press"):
            down.append(more[0] if kind == "key" else "button")
        elif kind in ("up", "release") and (what := more[0] if kind == "up" else "button") in down:
            down.remove(what)
    return down


@pytest.mark.parametrize("what", ["drag", "typing"])
@pytest.mark.parametrize("touch", ["key", "move"])
def test_the_users_input_ends_the_action(sheet, what, touch):
    rig, log, w = sheet
    missed, late, chance, load = 0, [], random.Random(1), os.getloadavg()[0]
    for _ in range(TRIALS):
        call, seen = begin(rig, w, what, log)
        time.sleep(chance.uniform(0, 0.4))
        at = rig.user("key", key=F9)["at"] if touch == "key" else rig.user("nudge")["at"]
        r = call.ended()
        time.sleep(0.05)
        assert until(lambda: not held(log, seen), 1), held(log, seen)
        if r["status"] != "refused" or not r["reason"].startswith("refused: user active"):
            missed += 1
            print("missed:", r["reason"] or r)
            continue
        # the nudge itself moves the drag on by one, so there the release is our last event
        ours = [e[0] for e in events(log)[seen:] if e[1] in ("press", "release") or
                e[1] in ("key", "up") and e[2] != "F9"]
        if ours[-1] - at > LIMIT_S:        # not in time, or a false stop later on
            missed += 1
            print(f"missed: it went on for {(ours[-1] - at) * 1000:.0f} ms")
            continue
        late.append(max(0, ours[-1] - at))
    late.sort()
    assert late
    print(f"\n{touch} of the user during a {what}: {len(late)} of {TRIALS} noticed, {missed} missed or not in time; last own event "
          f"after it: median {late[len(late) // 2] * 1000:.0f} ms, slowest {late[-1] * 1000:.0f} ms")
    busy = max(load, os.getloadavg()[0]) > os.cpu_count()
    assert missed <= (MISSED_BUSY if busy else MISSED[touch])


def test_nothing_goes_there_until_the_user_has_rested(sheet):
    rig, log, w = sheet
    call, _ = begin(rig, w, "typing", log)
    rig.user("nudge")
    assert call.ended()["reason"].startswith("refused: user active")
    seen = len(events(log))
    r = rig.real.key("Home")
    assert r["status"] == "refused" and "user active" in r["reason"] and "nobody has touched" in r["reason"], r
    time.sleep(rig.target.idle_s * 0.6)
    rig.user("nudge")                      # the time begins anew
    time.sleep(rig.target.idle_s * 0.6)
    assert rig.real.key("Home")["status"] == "refused"
    assert not [e for e in events(log)[seen:] if e[1] == "key"]
    assert rig.act("key", "Home")["status"] != "refused"
    assert until(lambda: [e[2] for e in events(log)[seen:] if e[1] == "key"] == ["Home"], 3)


def halted(rig, log, call, seen):
    r = call.ended()
    assert r["status"] == "refused" and r["reason"].startswith("refused: "), r
    assert until(lambda: not held(log, seen), 1), held(log, seen)
    count = len(events(log))
    r = rig.act("key", "Home")
    assert r["status"] == "refused" and "halted" in r["reason"] and "labhand-desktop-real resume" in r["reason"], r
    rig.real.close()                       # another helper, as after a restart of the server: the halt holds
    assert "halted" in rig.act("key", "Home")["reason"]
    assert rig.real.status()["halted"]
    assert not [e for e in events(log)[count:] if e[1] == "key"]
    assert rig.target.resume()
    assert rig.act("key", "Home")["status"] != "refused"


@pytest.mark.parametrize("what", ["drag", "typing"])
def test_the_halt_key(sheet, what):
    rig, log, w = sheet
    assert rig.real.status()["halt_key"] == "Super+Ctrl+Escape"
    call, seen = begin(rig, w, what, log)
    rig.user("keys", held=[0xffeb, 0xffe3], key=0xff1b)
    halted(rig, log, call, seen)


def test_the_halt_by_the_users_command(sheet):
    rig, log, w = sheet
    call, seen = begin(rig, w, "typing", log)
    rig.target.halt("by the user's command")
    halted(rig, log, call, seen)


def test_the_end_of_the_remote_session_by_the_desktops_sign_is_a_halt(sheet):
    rig, log, w = sheet
    call, seen = begin(rig, w, "typing", log)
    signs = rig.stage.shell(SIGNS + ".length")
    assert int(signs.strip("'")) >= 1, signs
    rig.stage.shell(SIGNS + ".forEach(h => h.stop())")
    halted(rig, log, call, seen)


def test_the_sign_ends_the_session_as_an_action_begins(sheet):
    """The halt must not be lost when nobody has taken in the signal yet: here the session ends unseen, between the look
    for a halt and the opening of the devices."""
    rig, log, _ = sheet
    r = rig.act("key", "Home")
    for _ in range(5):
        if "user active" not in r["reason"]:
            break
        r = rig.act("key", "Home")
    slow, go = rig.target.folder + "/slow", rig.target.folder + "/slow-now"
    late = Rig.__new__(Rig)
    late.__dict__.update(rig.__dict__)
    rig.real.close()
    late.real = Real(rig.target, slowed(log.parent, slow, go))
    try:
        for _ in range(8):
            if "user active" not in (r := late.act("key", "Home"))["reason"]:
                break
        assert r["status"] != "refused", r
        time.sleep(0.2)
        seen = len(events(log))
        open(slow, "w").close()
        call = Call(late, "key", "Left")
        assert until(lambda: os.path.exists(go), 10)
        rig.stage.shell(SIGNS + ".forEach(h => h.stop())")
        r = call.ended()
        assert r["status"] == "refused" and "halted" in r["reason"] and rig.target.halted(), r
        assert not [e for e in events(log)[seen:] if e[1] == "key"]
    finally:
        late.real.close()
        for name in (slow, go):
            if os.path.exists(name):
                os.unlink(name)


def slowed(folder, slow, go):
    """A copy of the code that waits 1 s before the devices are opened, when the file `slow` is there."""
    code = folder / "slowed"
    shutil.copytree(HERE.parents[1] / "labhand/desktop", code, ignore=shutil.ignore_patterns("__pycache__"))
    with open(code / "real_engine.py", "a") as f:
        f.write(f"""

_open = RealEngine.open


def _late(self):
    if os.path.exists({slow!r}):
        open({go!r}, "w").close()
        time.sleep(1)
    return _open(self)


RealEngine.open = _late
""")
    return str(code)


def test_the_halt_key_after_the_removal(runtime, tmp_path):
    """The shell runs the extension until the next login, so its key must go on to halt."""
    with Rig(runtime) as rig:
        home = real_command.Home(str(rig.stage.home), {**rig.stage.env, "GSETTINGS_BACKEND": "keyfile"})
        home.remove()
        assert not os.path.exists(rig.target.folder)
        rig.user("keys", held=[0xffeb, 0xffe3], key=0xff1b)
        assert until(rig.target.halted, 5)


def test_what_the_user_copied_last_is_put_back(rig, tmp_path):
    kind = "text/plain;charset=utf-8"
    pid, _ = rig.run("log_app.py", tmp_path / "log.jsonl", "canvas", "bare")
    try:
        assert rig.focused(pid)
        for words in ("old", "new", "newest"):
            rig.user("copy", contents={kind: words})
            for _ in range(8):
                r = rig.act("type", "by labhand")
                if "user active" not in r["reason"]:
                    break
            assert r.get("way") == "clipboard", r
            assert rig.user("clipboard")["text"] == words
    finally:
        rig.stage.end(pid)
