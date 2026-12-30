"""What a hidden session cannot show, by a fake desktop on a bus of the test's own (fake_desktop.py): the dialog of
polkit, the lock screen, several monitors, a shell that gives no pointer, a slow accessibility bus."""
import json
import os
import subprocess

import pytest
from client import start_time, until
from real_kit import HERE, PYTHON, Real, events, without_guard

from labhand.desktop.real_target import Target

CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path=%s</listen><auth>EXTERNAL</auth><policy context="default">
<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""


class Fake:
    """A fake desktop and labhand on it."""

    def __init__(self, folder, code=None, **state):
        self.folder = os.path.realpath(folder)
        self.path, self.log = self.folder + "/state.json", self.folder + "/log.jsonl"
        self.set(**state)
        with open(self.folder + "/bus.conf", "w") as f:
            f.write(CONFIG % (self.folder + "/bus"))
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.folder}/bus"}
        self.daemon = subprocess.Popen(["/usr/bin/dbus-daemon", "--nofork", "--config-file=" + self.folder + "/bus.conf"],
                                       env=env, stderr=subprocess.DEVNULL)
        assert until(lambda: os.path.exists(self.folder + "/bus"), 10)
        self.p = subprocess.Popen([PYTHON, str(HERE / "fake_desktop.py"), self.path, self.log], env=env,
                                  stdout=subprocess.PIPE)
        assert self.p.stdout.readline() == b"ready\n"
        home = self.folder + "/home"
        os.makedirs(home + "/.local/state/labhand-desktop-real", mode=0o700)
        if state.get("extension"):
            with open(home + "/.local/state/labhand-desktop-real/key", "w") as f:
                f.write("k")
        self.target = Target(env["DBUS_SESSION_BUS_ADDRESS"], self.folder, home, os.path.realpath(PYTHON), 0.1)
        self.real = Real(self.target, code)

    def set(self, **state):
        with open(self.path + ".new", "w") as f:
            json.dump(state, f)
        os.replace(self.path + ".new", self.path)

    def got(self):
        """Everything that reached the desktop: keys, buttons, wheel, moves, text."""
        try:
            with open(self.log) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def close(self):
        self.real.close()
        for p in (self.p, self.daemon):
            p.kill()
            p.wait()
        self.p.stdout.close()


@pytest.fixture
def fake(short, _gi):
    made = []

    def make(code=None, **state):
        made.append(Fake(short, code, **state))
        return made[-1]
    yield make
    for f in made:
        f.close()


@pytest.fixture(params=[True, False], ids=["extension", "tree"])
def extension(request):
    return request.param


@pytest.fixture(params=[None, "copy"], ids=["guard", "NO-guard"])
def code(request, tmp_path):
    return request.param and without_guard(tmp_path)


def everything(f, pointer):
    """Every tool that acts, once."""
    ref = (f.real.find("text box", "Field").get("nodes") or [{"ref": "ra1"}])[0]["ref"]
    out = {"set_text": f.real.set_text(ref, "secret"), "type": f.real.type("secret"), "key": f.real.key("Left Return"),
           "act": f.real.act(ref)}
    if pointer:
        out.update(click=f.real.click("", 200, 200), drag=f.real.drag(100, 100, 300, 300), scroll=f.real.scroll(
            "", 200, 200, 1), window_do=f.real.window_do("w1", "minimize"))
    return out


def test_the_fake_desktop_takes_input_when_nothing_is_wrong(fake, extension):
    f = fake(extension=extension)
    out = everything(f, extension)
    good = [k for k, r in out.items() if r["status"] != "refused"]
    # its program does not tell where its parts are, so nothing is dragged there
    assert set(out) - set(good) <= {"act", "window_do", "click", "drag"}, out
    assert ["text", "secret"] in f.got() and ["key", 0xff0d, True] in f.got()


@pytest.mark.parametrize("what, why", [({"modal": True}, "of the desktop itself is open"),
                                       ({"locked": True}, "the screen is locked")], ids=["polkit", "lock"])
def test_a_system_dialog_or_the_lock_screen_gets_nothing(fake, extension, code, what, why):
    f = fake(code, extension=extension, **what)
    out = everything(f, extension)
    if code:                               # without the guard the keys go out
        assert any(e[0] == "key" for e in f.got()), out
        return
    assert all(r["status"] == "refused" and why in r["reason"] for r in out.values()), out
    assert f.got() == []
    seen = [f.real.tree(), f.real.find("", "Field"), f.real.screenshot()] if "locked" in what else []
    assert all(r["status"] == "refused" and why in r["reason"] for r in seen), seen


@pytest.mark.parametrize("what", [{"modal": True}, {"locked": True}], ids=["polkit", "lock"])
def test_it_comes_in_the_middle_of_an_action(fake, extension, code, what):
    f = fake(code, extension=extension, after={"inputs": 7, **what})
    r = f.real.key("Left " * 30)
    keys = [e for e in f.got() if e[0] == "key"]
    if code:
        assert len(keys) == 60
        return
    assert r["status"] == "refused" and "inputs had been sent by then" in r["reason"], r
    assert len(keys) == 8 and keys[-1][2] is False         # the one under way is let go, and no other follows
    assert not f.target.halted()


def test_a_window_whose_process_cannot_be_identified(fake, code):
    for pid in (0, 1, 2 ** 22 - 3):                  # none, another user's, none any more
        assert start_time(2 ** 22 - 3) is None
    f = fake(code, extension=True, pid=1)
    out = {}
    for pid in (0, 1, 2 ** 22 - 3):
        f.set(extension=True, pid=pid)
        out[pid] = [f.real.key("Left"), f.real.click("", 200, 200), f.real.drag(100, 100, 300, 300)]
    if code:
        assert f.got()
        return
    assert all(r["status"] == "refused" and "never touched" in r["reason"] for rs in out.values() for r in rs), out
    assert f.got() == []


@pytest.mark.parametrize("where", ["create", "start"])
def test_no_input_after_a_failed_open(fake, extension, where):
    f = fake(extension=extension, fails=where)
    for r in (f.real.key("Left"), f.real.type("x") if not extension else f.real.click("", 200, 200)):
        assert r["status"] == "refused" and "no pointer and keyboard, nothing was sent" in r["reason"], r
    assert f.got() == []
    f.set(extension=extension)             # and when the shell gives one again it works
    assert f.real.key("Left")["status"] != "refused" and len(f.got()) == 2


@pytest.mark.parametrize("state", [{"monitors": 2}, {"scale": 2.0}], ids=["two", "scaled"])
def test_pointer_actions_with_several_monitors(fake, state):
    f = fake(extension=True, **state)
    for r in (f.real.click("", 200, 200), f.real.drag(100, 100, 300, 300), f.real.scroll("", 200, 200, 1)):
        assert r["status"] == "refused" and "more than one monitor" in r["reason"], r
    assert f.got() == []
    assert f.real.key("Left")["status"] != "refused" and f.real.type("chữ")["status"] == "confirmed"


def test_a_slow_accessibility_bus_is_told(fake, extension):
    f = fake(extension=extension)
    assert "accessibility" not in f.real.find("text box", "Field")
    assert f.real.status()["accessibility"] == "ok"
    f.set(extension=extension, slow=700)
    r = f.real.find("text box", "Field")
    assert r["ok"] and r["accessibility"].startswith("slow: "), r
    assert float(r["accessibility"].split()[1]) >= 0.7, r              # more on a busy machine
    f.set(extension=extension, slow=None)  # it never answers
    out = [f.real.type("x"), f.real.key("Left"), f.real.tree()]
    assert all(r["status"] == "refused" and "accessibility bus does not answer" in r["reason"] for r in out), out
    assert f.got() == [] and f.real.status()["accessibility"] == "no answer"


def test_the_helper_refuses_another_shell_or_another_place(fake, short):
    f = fake()
    good = f.target
    for bus, folder, shell, why in ((good.bus, good.runtime_dir, "/usr/bin/gnome-shell", "not GNOME's"),
                                    (good.bus, good.runtime_dir + "/other", good.shell, "leads out of the session"),
                                    ("unix:abstract=/x", good.runtime_dir, good.shell, "leads out of the session")):
        r = Real(Target(bus, folder, good.home, shell)).key("Left")
        assert r["status"] == "refused" and why in r["reason"], r
    assert f.got() == []
