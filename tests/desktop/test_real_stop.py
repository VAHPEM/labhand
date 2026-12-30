"""Where the button of a drag is let go when the user's hand, a halt or the lock of the screen ends it, how fast, and what the
answer says of it; moving a window by its title bar; the wheel on a tooltip. The helper's code runs with a played shell."""
import json

import pytest
from test_real_logged_in import helpers

TOLD = "something may have been dropped"
STAYED = f"the button was let go where the pointer was: {TOLD} there"
WORLD = """
import json, threading, time, types
import engine, gestures, real_engine, real_gestures, real_helper
from atspi import Fail
what, more = sys.argv[2], sys.argv[3:]
nothing = lambda *_: None


def window(name, pid, frame, kind="window", **more):
    return {"id": name, "key": (f":1.{pid}", "/w"), "title": name, "name": name, "kind": kind, "pid": pid, "parent": "",
            "focused": False, "minimized": False, "maximized": False, "fullscreen": False, "frame": frame, "buffer": frame, **more}


class World:
    "A screen of 800x600: a bar at the top, windows (the last on top), the desktop's icons, which are not listed."
    icons, bar = None, "no bar" not in more            # icons: from x to x
    locked = stop = fails = False
    waits = asked = 0                      # how long the shell takes for an answer once the hand was seen; the answers since
    happens = nothing

    def __init__(self, *windows):
        self.there, self.sent, self.pointer = list(windows), [], (0, 0)
        w = self
        engine.Engine._send = lambda e, method, signature=None, *values: w.send(method, values) or ()
        watch = types.SimpleNamespace(own=0, mutex=threading.RLock(), look=w.look, settle=nothing, sent=nothing, why="",
                                      end=nothing, begin=nothing)
        self.watch, con = watch, types.SimpleNamespace(signal_subscribe=nothing)
        screen = types.SimpleNamespace(
            extension=True, size=(800, 600), state={"focus": windows[0]["id"]}, desktop=lambda end: "", at=w.at,
            windows=w.windows, window=lambda name, end: next((dict(v) for v in w.there if v["id"] == name), None),
            still=lambda v, p, end: not p or w.at(*p)["window"] == v["id"])
        # each program answers: at every place lies a plain part
        bus = types.SimpleNamespace(many=lambda c, end: [], silent=set(), web=set(), owners={},
                                    one=lambda end, key, *_: [(key[0], "/w")])
        self.g = g = real_gestures.RealGestures(types.SimpleNamespace(
            session=types.SimpleNamespace(con=con), bus=bus, state={}, watch=watch, shell=0), screen)
        g.engine.session, g.engine.stream, g.engine.open = "s", "st", nothing
        g.monitors = [(0, 0, 800, 600, 1)]
        gestures.apps = lambda bus, end: [types.SimpleNamespace(pid=v["pid"], name=v["name"], key=(v["key"][0], "/root"))
                                          for v in w.there]
        gestures._read = lambda *_: []
        g.places = types.SimpleNamespace(answered=nothing, origin=lambda f, v, end: v["frame"][:2], topmost=lambda *_: [],
                                         window_of=lambda f, pid, end: next(v for v in w.there if v["pid"] == pid))
        g.refused = lambda pid: "it is a terminal" if pid == 2 else ""
        g.no_login = g.no_secret = nothing
        self.h = h = real_helper.RealHelper.__new__(real_helper.RealHelper)
        h.gestures, h.bus, h.session, h.watch = g, bus, types.SimpleNamespace(silent=set(), con=None), watch
        h.target = types.SimpleNamespace(halted=lambda: False, why_halted=lambda: "")
        h._locked, h.check = lambda: w.locked, nothing
        h.gate = lambda q, end: g.start(end, {v["id"] for v in w.there}) or {}

    def answers(self):
        if self.watch.why:
            self.asked += 1
            time.sleep(self.waits)
        if self.fails:
            raise Fail("gone", "the extension is off")

    def at(self, x, y, end=0):
        self.answers()
        if self.bar and y < 30:
            return {"window": "", "title": "panel in panelBox"}
        for v in reversed(self.there):
            if v["frame"][0] <= x < v["frame"][0] + v["frame"][2] and v["frame"][1] <= y < v["frame"][1] + v["frame"][3]:
                return {"window": v["id"], "title": v["title"], "pid": v["pid"]}
        if self.icons and self.icons[0] <= x < self.icons[1]:
            return {"window": "icons", "title": "icons", "pid": 9}
        return {"window": "", "title": "the background"}

    def windows(self, end):
        self.answers()
        return [dict(v) for v in self.there]

    def look(self):
        if self.stop:                      # what Watch.look does when the user has touched the mouse
            self.watch.why = "refused: user active"
            raise real_engine.Stopped(self.watch.why)

    def send(self, method, values):
        if method == "NotifyPointerMotionAbsolute":
            self.pointer = tuple(map(int, values[1:]))
        self.sent.append((method, values, self.pointer, self.asked))
        self.happens(method, values)

    def moving(self, x=0):
        return bool(self.g.engine.down) and self.pointer[0] >= x and self.sent[-1][0] == "NotifyPointerMotionAbsolute"

    def ask(self, op, **q):
        r = self.h.ask({"op": op, "seconds": 20, **q})
        assert not self.g.engine.down
        up = [s for s in self.sent if s[0] == "NotifyPointerButton" and not s[1][1]]
        print(json.dumps({"status": r["status"], "reason": r.get("reason", ""), "up": up and up[-1][2], "asked": up and up[-1][3],
                          "steps": sum(s[0] == "NotifyPointerAxisDiscrete" for s in self.sent),
                          "frame": self.there[0]["frame"]}))


TERMINAL = window("terminal", 2, [0, 80, 300, 400])
"""

# from a window at the left to one at the right; between them the desktop's icons, from 300 to 500
DRAG = WORLD + """
w = World(window("source", 1, [0, 100, 300, 300]), window("goal", 3, [500, 100, 300, 300]))
w.icons = 300, 500
w.waits = 0.5 * ("slow" in more)

def happens(*_):
    x = w.pointer[0]
    if not w.moving():
        return
    if x >= 320 and "covered" in more and len(w.there) == 2:
        w.there.append(TERMINAL)           # not under the pointer: the drag goes on
    if x >= 400 and "own" in more and len(w.there) == 2:
        w.there.append(window("own", 1, [300, 100, 200, 300]))
    if what == "stop" and 440 <= x < 500 or what == "last" and x == 600:
        w.stop = True                      # the user's hand
    if what == "dialog" and 440 <= x < 500:
        w.there.append(window("question", 1, [700, 500, 50, 50], "dialog"))
    if what in ("fails", "lock") and x == (450 if "between" in more else 600):
        w.fails, w.locked = True, what == "lock"               # the shell turns the extension off; its answers end
    if what == "full" and x == 600:        # it comes in the pause before the drop, and the user's hand
        w.bar, w.stop = False, True
        w.there.append(window("full", 2, [0, 0, 800, 600], fullscreen=True))
w.happens = happens
w.ask("drag", x1=100, y1=200, x2=600, y2=200)
"""

# The shell ends the session at x = 450, over the icons, or at the goal, and so lets go of the button by itself: by GNOME's own
# sign, or with the lock, which turns the extension off too. late: labhand sends more before it hears of it.
ENDED = WORLD + """
from gi.repository import GLib
w = World(window("source", 1, [0, 100, 300, 300]), window("goal", 3, [500, 100, 300, 300]))
w.icons = 300, 500
e, halts, news = w.g.engine, [], []
session, sent, played = e.session, w.send, w.look
target = types.SimpleNamespace(halt=halts.append, halted=lambda: bool(halts), why_halted=lambda: halts[0])
w.watch.target = w.h.target = target
e.ending = lambda: w.locked

def look():                                # as in Watch.look
    if halts:
        w.watch.why = f"refused: halted ({halts[0]})"
        raise real_engine.Stopped(w.watch.why)
    played()
w.watch.look = look

def send(method, values):
    if ended:
        news.append(1)
        raise GLib.Error("no such session")
    return sent(method, values)
w.send, ended = send, []

def happens(*_):
    if w.moving() and w.pointer[0] == int(more[0]) and not ended:
        ended.append(1)
        w.locked = w.fails = what == "lock"
        if "late" not in more:
            news.append(1)
w.happens = happens

def arrives():
    if news and e.session:
        e._closed(None, None, session)     # what the shell's signal does
e._news = arrives
w.ask("drag", x1=100, y1=200, x2=600, y2=200)
"""

TITLE_BAR = WORLD + """
w = World(window("sheet", 1, [60, 100, 300, 300]))
w.icons = "icons" in more and (0, 800) or None
def happens(*_):
    if w.moving() and what != "dragged":   # as the shell does while the title bar is held
        w.there[0]["frame"] = [w.pointer[0] - 100, 100, 300, 300]
    w.stop = w.stop or what == "stop" and w.moving(400)
w.happens = happens
w.ask("drag", x1=160, y1=110, x2=510, y2=110)
"""

WHEEL = WORLD + """
w = World(window("sheet", 1, [0, 100, 400, 300]), window("tip", 1, [40, 140, 100, 30], what))
def happens(method, *_):
    steps = sum(s[0] == "NotifyPointerAxisDiscrete" for s in w.sent)
    if method == "NotifyPointerAxisDiscrete" and steps == 1:
        w.there.pop()                      # a tooltip goes away at the first step of the wheel
        if "other" in more:
            w.there = [window("other", 3, [0, 100, 400, 300])]
    if method == "NotifyPointerAxisDiscrete" and steps == 2 and "then" in more:
        w.there.append(window("second", 1, [0, 100, 400, 300]))
w.happens = happens
if "click" in more:
    w.happens = lambda method, values: method == "NotifyPointerButton" and not values[1] and len(w.there) > 1 and w.there.pop()
    w.ask("click", ref="", x=50, y=150, button="left", count=2, modifiers="")
else:
    w.ask("scroll", ref="", x=50, y=150, down=5, right=0)
"""


def played(code, *words):
    r = json.loads(helpers(code, *words))
    print(r)
    return r


@pytest.mark.parametrize("more, up, told", [
    ((), [200, 12], ""), (("covered",), [200, 12], ""), (("own",), [200, 12], ""), (("no bar",), [100, 200], f"where the drag began: {TOLD} there"),
    # the start is no place either: a terminal lies over it
    (("no bar", "covered"), None, STAYED)])
def test_where_a_stop_over_the_desktop_lets_go(more, up, told):
    r = played(DRAG, "stop", *more)
    assert r["status"] == "refused" and r["reason"].startswith("refused: user active"), r
    assert r["up"] == up if up else 440 <= r["up"][0] < 500 and r["up"][1] == 200, r
    assert told in r["reason"] and r["reason"].count(TOLD) == bool(told), r


@pytest.mark.parametrize("what", ["stop", "last"], ids=["on the way", "at the last look before the drop"])
def test_the_button_comes_up_before_the_shell_is_asked_anything(what):
    r = played(DRAG, what, "slow")
    assert r["status"] == "refused" and "user active" in r["reason"] and r["asked"] == 0, r
    assert what == "stop" or STAYED in r["reason"] and r["up"] == [600, 200], r


def test_a_drag_that_finds_no_free_place_does_not_go_to_a_covered_start():
    r = played(DRAG, "dialog", "no bar", "covered")
    assert r["status"] == "refused" and "the dialog 'question'" in r["reason"] and r["reason"].count(TOLD) == 1, r
    assert 440 <= r["up"][0] < 500, r


@pytest.mark.parametrize("more, up", [((), [200, 12]), (("no bar",), [100, 200]), (("no bar", "covered", "between"), [450, 200])])
def test_a_drag_without_an_answer_goes_to_the_place_that_was_free_before(more, up):
    r = played(DRAG, "fails", *more)
    assert r["status"] == "refused" and "could not be told" in r["reason"] and r["reason"].count(TOLD) == 1, r
    assert r["up"] == up, r


@pytest.mark.parametrize("what, why", [("lock", "the screen is locked"), ("full", "refused: user active")])
def test_what_may_have_been_dropped_is_told_whatever_ended_the_drag(what, why):
    r = played(DRAG, what)
    assert r["status"] == "refused" and r["reason"].startswith(why) and r["reason"].count(TOLD) == 1, r


@pytest.mark.parametrize("late", [(), ("late",)], ids=["heard at once", "heard late"])
@pytest.mark.parametrize("at", [450, 600], ids=["over the icons", "at the goal"])
@pytest.mark.parametrize("what, why", [("sign", "refused: halted (the user ended the remote session"), ("lock", "the screen is locked")])
def test_the_end_of_the_remote_session_in_a_drag_tells_of_a_drop(what, why, at, late):
    """And never of a place that the pointer did not get to."""
    r = played(ENDED, what, str(at), *late)
    assert r["status"] == "refused" and r["reason"].startswith(why), r
    assert STAYED in r["reason"] and r["reason"].count(TOLD) == 1 and "over the bar" not in r["reason"], r
    assert not r["up"], r                  # nothing more of ours has reached the shell


@pytest.mark.parametrize("icons", [(), ("icons",)], ids=["bare", "icons"])
def test_a_window_is_moved_by_its_title_bar_to_a_free_place(icons):
    r = played(TITLE_BAR, "moved", *icons)
    assert r["status"] == "confirmed" and r["frame"][0] == 410 and r["up"] == [510, 110], r


def test_a_stop_while_a_window_is_moved_leaves_it_where_it_is():
    """The pointer is over the window that came along, not over the desktop: on the bar the shell would maximise it."""
    r = played(TITLE_BAR, "stop", "icons")
    assert "user active" in r["reason"] and 400 <= r["up"][0] < 420 and r["up"][1] == 110, r


@pytest.mark.parametrize("icons", [(), ("icons",)], ids=["bare", "icons"])
def test_what_is_dragged_to_the_bare_desktop_is_not_dropped_there(icons):
    r = played(TITLE_BAR, "dragged", *icons)
    assert r["status"] == "refused" and "a part of the desktop itself lies there" in r["reason"], r
    assert r["up"] == [160, 110] and TOLD not in r["reason"], r


@pytest.mark.parametrize("kind, more, steps, why", [
    ("popup", (), 5, ""), ("popup", ("other",), 1, "another program"), ("window", (), 1, "another window of the same"),
    ("popup", ("then",), 2, "a new window of this program")])
def test_the_wheel_goes_on_below_a_tooltip_that_closes(kind, more, steps, why):
    r = played(WHEEL, kind, *more)
    assert r["steps"] == steps and (why in r["reason"] and r["status"] == "refused" if why else r["status"] != "refused"), r


def test_a_second_press_does_not_go_below_a_menu_that_closes():
    r = played(WHEEL, "popup", "click")
    assert r["status"] == "refused" and "1 of 2 clicks went out" in r["reason"], r
