"""A drag between two windows with the bare desktop between them, on a session that plays the real one. On Ubuntu a window
with the desktop's icons lies there, which the shell leaves out of its list. Here the helper's code runs from a copy that
leaves out the windows named `icons`; what a movement meets there can change in the middle of a drag."""
import json
import shutil
import time

import pytest
from client import ROOT, until
from real_kit import Rig, events

FALSE_STOPS = 4
HOOK = """

import json, os, time
import place
_listed, _own_init = place.Screen.windows, RealEngine.__init__
place.Screen.windows = lambda self, end: [w for w in _listed(self, end) if not w["title"].startswith("icons")]


def _with_change(self, *args):
    _own_init(self, *args)
    still = self.still
    judge = self.allow.__self__

    def changed():
        "When ARM says so, a window opens at this movement before the last question, or the user's hand stops the drag."
        point = judge.judged and judge.judged[1]
        if self.down and point and os.path.exists(ARM):
            with open(ARM) as f:
                arm = json.load(f)
            if arm["from"] <= point[0]:
                os.unlink(ARM)
                end = time.monotonic() + 10
                first = judge.screen.at(*point, end)["window"]
                open(ARM + ".go", "w").close()
                while judge.screen.at(*point, end)["window"] == first and time.monotonic() < end:
                    time.sleep(0.01)
                time.sleep(0.2)
                open(ARM + ".hit", "w").close()
        still()
    self.still = changed
    sent = self._now

    def stopped(method, signature, values):
        sent(method, signature, values)
        if method == "NotifyPointerMotionAbsolute" and self.down and os.path.exists(ARM + ".stop"):
            with open(ARM + ".stop") as f:
                arm = json.load(f)
            if arm["from"] <= values[1]:
                os.unlink(ARM + ".stop")
                if "over" in arm:                          # a window opens first, and comes to lie over the first one
                    screen, end = self.allow.__self__.screen, time.monotonic() + 10
                    open(ARM + ".go", "w").close()
                    while not (new := [w for w in screen.windows(end) if w["title"] == arm["over"]]):
                        time.sleep(0.01)
                    name, there = new[0]["id"], 0
                    while there < 5 and time.monotonic() < end:        # not taken while the window is being made
                        if screen.window(name, end)["frame"] == [20, 60, 480, 480]:
                            there += 1                                 # and it stays
                        else:
                            there = 0
                            place.Screen.do(screen, name, "place", end, (20, 60, 480, 480))
                        time.sleep(0.1)
                    if there == 5 and screen.at(*self.begun, end)["window"] == name:
                        open(ARM + ".hit", "w").close()
                self.at = values[1:]
                self.watch.why = "refused: user active"
                self.watch.let_go()                        # as the thread does that asks for the user's input
    self._now = stopped


RealEngine.__init__ = _with_change
"""


@pytest.fixture(scope="module")
def rig(runtime, tmp_path_factory):
    folder = tmp_path_factory.mktemp("copy")
    code, arm = folder / "code", folder / "arm"
    shutil.copytree(ROOT / "labhand" / "desktop", code, ignore=shutil.ignore_patterns("__pycache__"))
    with open(code / "real_engine.py", "a") as f:
        f.write(HOOK.replace("ARM", repr(str(arm))))
    with Rig(runtime, code=str(code)) as r:
        r.arm = arm
        yield r


class Stand:
    """The icons below, a window with a text to drag, and at the other side of a gap one that takes it."""

    def __init__(self, rig, folder, *source):
        self.rig, self.folder, self.pids, self.n = rig, folder, [], 0
        self.start(1, "icons", "drop", "bare", "max")
        assert until(lambda: events(self.log("icons"), "active"), 20)
        for name, what, x in (("sheet", ("bare", "source", *source), 60), ("goal", ("bare", "drop", "shows"), 760)):
            pid, window = rig.run("log_app.py", self.log(name), name, *what)
            self.pids.append(pid)
            for step in (("resize", {"width": 400, "height": 400}), ("move", {"x": x, "y": 100})):
                assert until(lambda: rig.act("window_do", window, step[0], **step[1])["ok"], 10), rig.windows()   # it just opened
        self.where = {w["title"]: w for w in rig.windows()}
        assert "icons" not in self.where
        assert self.where["goal"]["x"] - self.where["sheet"]["x"] - self.where["sheet"]["width"] >= 60, self.where

    def log(self, name):
        return self.folder / f"{name}.jsonl"

    def start(self, wait, name, *what):
        self.pids.append(self.rig.stage.run("/usr/bin/python3", ROOT / "tests/desktop/log_app.py", self.log(name), name, *what))
        if wait:
            assert until(lambda: events(self.log(name), "open"), 20), self.rig.stage.output(self.pids[-1])

    def drag(self):
        a, b = self.where["sheet"], self.where["goal"]
        return self.rig.act("drag", a["x"] + 100, a["y"] + 300, b["x"] + 200, b["y"] + 250)

    def close(self):
        for pid in self.pids:
            self.rig.stage.end(pid)


@pytest.fixture
def stand(rig, tmp_path):
    made = []

    def make(name, *what, **arm):
        """`name`: the window that opens at the movement that comes to `arm`."""
        for i in range(FALSE_STOPS):
            for end in ("", ".go", ".hit", ".stop"):
                rig.arm.with_name("arm" + end).unlink(missing_ok=True)
            folder = tmp_path / str(i)
            folder.mkdir()
            made.append(s := Stand(rig, folder))
            if name:
                s.start(0, name, "drop", *what, f"when={rig.arm}.go")
                time.sleep(0.8)
            if arm:
                rig.arm.with_name("arm" + arm.pop("how", "")).write_text(json.dumps(arm))
            r = s.drag()
            time.sleep(0.5)
            print(r["status"], r["reason"], {n: [e[1] for e in events(s.log(n), "dropped")] for n in ("icons", "goal", "sheet")})
            if "user active" not in r["reason"] or "stop" in what and not rig.arm.with_name("arm.stop").exists():
                return s, r
            made.pop().close()
        pytest.fail(f"always {r}")
    yield make
    for s in made:
        s.close()


def dropped(s, *names):
    return {n for n in names if events(s.log(n), "dropped")}


def test_a_drag_crosses_what_lay_there_before(stand):
    s, r = stand("")
    assert r["status"] == "confirmed", r
    assert dropped(s, "goal", "icons") == {"goal"}


@pytest.mark.parametrize("name, at", [("icons two", 480), ("icons two", 200), ("other", 480)],
                         ids=["replaced", "opens over the first window", "one of another program"])
def test_a_window_that_opens_on_the_way_ends_the_drag(rig, stand, name, at):
    s, r = stand(name, "max", **{"from": at})
    assert rig.arm.with_name("arm.hit").exists() and events(s.log(name), "open"), r
    assert r["status"] == "refused" and "may have been dropped" not in r["reason"], r
    assert not dropped(s, "goal", "icons", name), r


def test_a_stop_over_the_desktop_lets_go_on_the_bar(rig, stand):
    s, r = stand("", "stop", how=".stop", **{"from": 500})
    assert r["status"] == "refused" and "user active" in r["reason"] and "may have been dropped" not in r["reason"], r
    assert not dropped(s, "goal", "icons", "sheet"), r


def test_a_stop_over_the_desktop_drops_nothing_in_a_terminal_over_the_start(rig, stand):
    s, r = stand("terminal", "bare", "pty", "stop", how=".stop", over="terminal", **{"from": 500})
    # written right before the stop, when the terminal was the window at the drag's start
    assert rig.arm.with_name("arm.hit").exists() and events(s.log("terminal"), "open"), (r, rig.windows())
    assert any(w["title"] == "terminal" and w["x"] == 20 and w.get("never_touched") for w in rig.windows()), rig.windows()
    assert r["status"] == "refused" and "user active" in r["reason"], r
    assert not dropped(s, "goal", "icons", "sheet", "terminal") and not events(s.log("terminal"), "press"), r


def again(rig, *drag):
    """The answer when nobody was taken for the user."""
    for _ in range(FALSE_STOPS):
        r = rig.act("drag", *drag)
        if "user active" not in r["reason"]:
            return r
    pytest.fail(f"always {r}")


def test_the_desktop_is_no_goal_and_no_start(rig, stand):
    s, _ = stand("")
    a = s.where["sheet"]
    before, taken = len(events(s.log("icons"), "dropped")), len(events(s.log("sheet"), "taken"))
    r = again(rig, a["x"] + 100, a["y"] + 300, 600, 350)
    assert r["status"] == "refused" and "a part of the desktop itself lies there" in r["reason"], r
    assert "may have been dropped" not in r["reason"] and len(events(s.log("sheet"), "taken")) > taken, r
    assert rig.act("drag", 600, 350, a["x"] + 100, a["y"] + 300)["status"] == "refused"
    assert rig.act("click", "", 600, 350)["status"] == "refused"
    assert len(events(s.log("icons"), "dropped")) == before and not events(s.log("icons"), "press")
