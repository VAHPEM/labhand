"""A question that is not answered counts as no good answer: what lies at the goal of a drag, before it and right before the
drop, and which window got a key. With a played shell and bus, and on a session that plays the real one."""
import os
import signal
import time

import pytest
from real_kit import Rig, events
from test_real_logged_in import helpers

PLAYED = """
import threading, time, types
import engine, gestures, real_engine, real_gestures, real_screen
from atspi import Fail, Node
what, kind = sys.argv[2:4]
FORM = {"id": "w1", "key": (":1.1", "/w"), "title": "Form", "name": "f", "kind": "window", "pid": 1, "focused": True,
        "minimized": False, "frame": [0, 0, 400, 300], "buffer": [0, 0, 400, 300], "parent": ""}
OTHER = {**FORM, "id": "w2", "key": (":1.2", "/w"), "title": "Shell", "name": "t", "pid": 2, "focused": False,
         "frame": [250, 0, 300, 300]}
sent, state = [], {"at": (0, 0), "there": [FORM], "fails": False}
nothing = lambda *_: None

def send(self, method, signature=None, *values):
    if method == "NotifyPointerMotionAbsolute":
        state["at"] = values[1:]
        state["fails"] = what == "drop" and len(sent) > 2 and values[1:] == (300.0, 100.0)
    sent.append((method.removeprefix("Notify"), values[1], state["at"]))
    if what == "click" and values[1] is False:
        opens()
    if what == "cut" and kind == "late" and values[1] is False:
        state["there"].append({**OTHER, "id": "w3"})       # it opens as the button is let go
    if what == "cut" and state["at"][0] > 150 and len(state["there"]) < 2:
        state["there"].append(OTHER if kind == "late" else {**FORM, "id": "w2", "kind": "dialog", "listed only": True})
    return ()

def opens():                               # a window of another program covers the first one between two inputs
    if kind != "none" and len(state["there"]) < 2:
        state["there"].append({**OTHER, "frame": [0, 0, 400, 300], "pid": 2 if kind == "other" else 1,
                               "kind": kind if kind in ("popup", "dialog") else "window"})

def asked(answer):
    def ask(*values):
        if state["fails"] and kind == "late":
            time.sleep(0.02)
        elif state["fails"]:
            raise Fail(kind, "no answer")
        return answer(*values)
    return ask
engine.Engine._send = send
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
over = lambda x, y, end=0: {"window": "", "title": "panel in panelBox"} if what == "cut" and kind != "no bar" and y < 30 else {
    "window": next((w["id"] for w in reversed(state["there"]) if w["frame"][0] <= x < sum(w["frame"][::2]) and 0 <= y < 300
                    and "listed only" not in w), ""), "title": ""}
g.screen = types.SimpleNamespace(
    extension=True, size=(800, 600), state={"focus": "w1"}, desktop=lambda end: "", at=asked(over),
    windows=asked(lambda end: [dict(w) for w in state["there"]]),
    window=lambda name, end: next((dict(w) for w in state["there"] if w["id"] == name), None),
    still=asked(lambda w, point, end: not point or over(*point)["window"] == w["id"]))
watch = types.SimpleNamespace(own=0, mutex=threading.RLock(), look=nothing, settle=nothing, sent=nothing, why="")
e = g.engine = real_engine.RealEngine(types.SimpleNamespace(signal_subscribe=nothing), 800, 600, watch, g.allow, g.still)
e.landed, e.free, e.came, e.session, e.stream, e.open = g.landed, g.free, g.came, "s", "st", nothing
g.monitors, g.raised, g.busy, g.pids = [(0, 0, 800, 600, 1)], None, False, {}
g.bus = types.SimpleNamespace(many=lambda calls, end: [], silent=set(), web=set(), owners={})
g.places = types.SimpleNamespace(answered=nothing)
g.refused = lambda pid: "it is a terminal" if pid == 2 and what == "key" else ""
g.no_login = g.no_secret = nothing

if what == "goal":
    state["there"] = [FORM, OTHER]
    part = Node((":1.2", "/p"), "a")
    part.role, part.states, part.untold = "text box", {"editable", "showing"}, kind == "untold"
    part.name = "" if kind == "unnamed" else "Notes"
    if part.untold:
        part.role, part.states = "panel", {"showing"}
    def apps(bus, end):
        if kind in ("slow", "error"):
            raise Fail(kind, "no answer")
        return [types.SimpleNamespace(pid=9 if kind == "absent" else 2, name="a", key=(":1.2", "/root"))]
    gestures.apps, gestures._read = apps, lambda *_: []
    g.bus.one = lambda end, *call: [(":1.2", "/w")]
    g.places.origin = lambda *_: None if kind == "size" else (250, 0)
    g.places.window_of, g.places.topmost = lambda *_: OTHER, lambda *_: [] if kind == "plain" else [part]
else:
    g._nodes_at = lambda *_: []
if what == "key":                          # without the extension
    class Screen(real_screen.TreeScreen):
        def windows(self, end):
            opened = [{**OTHER, "focused": True}] if len(sys.argv) > 4 else []
            return ([{**FORM, "focused": False}] * (kind != "gone") + opened) if sent else [dict(FORM)]
        desktop = lambda self, end: ""
    class Bus:
        silent, web, owners = set(), set(), {}
        def one(self, end, *call):
            if sent and kind != "answered":
                raise Fail(kind, "no answer")
            return [0 if sent else 2, 0]
        many = lambda self, calls, end: [([0, 0],) for _ in calls]
    real_screen.locked = lambda con: False
    g.helper = types.SimpleNamespace(session=types.SimpleNamespace(con=None))
    g.bus = Bus()
    g.screen = Screen(g.bus, (800, 600))
g.start(time.monotonic() + 20, {"w1", "w2"} if what == "goal" else {"w1"})
try:
    if what == "key":
        said = g.key({"keys": "Left"}, g.end)
    elif what == "click":
        said = g.click({"ref": "", "x": 50, "y": 50, "button": "left", "count": 2, "modifiers": ""}, g.end)
    elif what == "scroll":
        e.landed = lambda: (g.landed(), opens() if len(sent) > 2 else None)
        said = g.scroll({"ref": "", "x": 50, "y": 50, "down": 5, "right": 0}, g.end)
    else:
        said = g.drag({"x1": 50, "y1": 50, "x2": 300, "y2": 100}, g.end)
    said = said.get("status", "confirmed")
except real_gestures.Refuse as why:
    said = f"refused: {why} {e.partly}"
except Fail as why:
    said = f"failed: {why}"
print(len(sent), sent[-1][2] if sent else None, e.down, "|", said)
"""


def played(what, kind, *more):
    sent, _, said = helpers(PLAYED, what, kind, *more).partition(" | ")
    return sent, said


@pytest.mark.parametrize("kind, why", [("slow", "it could not be told what lies there now"),
                                       ("error", "it could not be told what lies there now"),
                                       ("late", "the answer to what lies at the goal came too late each time")])
def test_a_drag_without_a_good_answer_before_the_drop_goes_back_to_its_start(kind, why):
    sent, said = played("drop", kind)
    assert said.startswith(f"refused: {why}"), said
    assert sent.endswith("(50.0, 50.0) []"), sent              # let go there, and nothing is held


MAY = "something may have been dropped on a new "


@pytest.mark.parametrize("kind, place, why, more", [
    # a dialog that the shell lists and does not show yet: what lies under it looks free
    ("listed", "(200, 12)", "the dialog 'Form' (w2) opened", ""),
    ("no bar", "(50.0, 50.0)", "the dialog 'Form' (w2) opened", MAY + "dialog of this program (w2)"),
    ("late", "(200, 12)", "a new window of another program (w2) opened", MAY + "window of another program (w3)")])
def test_where_a_drag_that_was_cut_off_lets_go_when_a_window_opened(kind, place, why, more):
    sent, said = played("cut", kind)
    assert said.startswith("refused: " + why), said
    assert more in said if more else "may have been dropped" not in said, said
    assert sent.replace(".0", "").endswith(place.replace(".0", "") + " []"), (sent, said)


@pytest.mark.parametrize("kind, why", [
    ("slow", "did not answer in time"), ("error", "answered: no answer"), ("absent", "does not tell where"),
    ("size", "does not tell where"), ("untold", "does not tell what it holds"), ("unnamed", "cannot be told from a password")])
def test_nothing_is_dragged_to_what_cannot_be_told(kind, why):
    sent, said = played("goal", kind)
    assert sent.startswith("0 ") and said.startswith("refused: ") and why in said, (sent, said)


@pytest.mark.parametrize("kind", ["plain", "named"])
def test_a_drag_to_what_is_known_to_be_harmless_goes_on(kind):
    sent, said = played("goal", kind)
    assert not said.startswith(("refused", "failed")) and sent.endswith("(300.0, 100.0) []"), (sent, said)


@pytest.mark.parametrize("kind, other, said", [
    ("slow", True, "refused: it could not be told"), ("error", True, "refused: it could not be told"),
    ("slow", False, "refused: it could not be told"),
    ("answered", True, "refused: a new window of another program (w2; never touched: it is a terminal) has the keyboard"),
    # the key ended the program; a terminal that opened has the keyboard now, or nobody has
    ("gone", True, "refused: a new window of another program (w2; never touched: it is a terminal) has the keyboard"),
    ("gone", False, "confirmed")])
def test_who_has_the_keyboard_after_a_key_without_the_extension(kind, other, said):
    sent, answer = played("key", kind, *["other"] * other)
    assert answer.startswith(said), (sent, answer)
    assert sent.startswith("2 ") and sent.endswith("[]"), sent                    # one key, down and up


CAME = {"other": "a window of another program (w2) came to lie there", "dialog": "the dialog 'Shell' (w2) opened",
        "own": "another window of the same program (w2) came to lie there"}


@pytest.mark.parametrize("what, kind, count", [
    # the movement to the point, then a press and a release each, or the steps of the wheel
    ("scroll", "none", 6), ("scroll", "popup", 6), ("scroll", "own", 3), ("scroll", "dialog", 3), ("scroll", "other", 3),
    ("click", "none", 5), ("click", "popup", 3), ("click", "own", 3), ("click", "dialog", 3), ("click", "other", 3)])
def test_all_steps_and_presses_of_an_action_are_for_one_window(what, kind, count):
    """A harmless window opens between two of them, after the look that follows the first."""
    sent, said = played(what, kind)
    if count > 3:
        assert not said.startswith(("refused", "failed")), said
    else:
        assert said.startswith("refused: " + CAME.get(kind, CAME["own"])), said
        assert said.endswith("2 of 5 wheel steps went out" if what == "scroll" else "1 of 2 clicks went out"), said
    assert sent.startswith(f"{count} ") and sent.endswith("[]"), (sent, said)


# --- on a session

@pytest.fixture(scope="module")
def rig(runtime):
    with Rig(runtime) as r:
        yield r


def dragged(rig, tmp_path, *goal, stopped=False):
    """Drag a text from one program into the empty part of another; the answer, and the log of the other one."""
    logs = tmp_path / "goal.jsonl", tmp_path / "source.jsonl"
    pids = []
    try:
        for log, title, what, x in ((logs[0], "goal", goal, 540), (logs[1], "source", ("source",), 60)):
            pid, window = rig.run("log_app.py", log, title, *what)
            pids.append(pid)
            assert rig.focused(pid)
            time.sleep(0.3)
            rig.stage.shell("global.get_window_actors().map(a => a.meta_window).find(w => w.get_pid() === "
                            f"{pid}).move_frame(true, {x}, 120)")
        time.sleep(0.3)
        there = {w["pid"]: w for w in rig.windows()}
        (gx, gy), (sx, sy) = ((there[p]["x"] + 200, there[p]["y"] + there[p]["height"] - 100) for p in pids)
        for _ in range(4):
            if stopped:
                os.kill(pids[0], signal.SIGSTOP)
            try:
                r = rig.act("drag", sx, sy, gx, gy)
            finally:
                os.kill(pids[0], signal.SIGCONT)
            if "user active" not in r["reason"]:
                break
        time.sleep(0.5)
        print(r["status"], r["reason"], [e[1:] for log in logs for e in events(log)])
        return r, logs
    finally:
        for pid in pids:
            rig.stage.end(pid)


def test_a_drag_onto_the_empty_part_of_another_program_arrives(rig, tmp_path):
    r, (goal, source) = dragged(rig, tmp_path, "drop")
    assert r["status"] in ("confirmed", "unverified") and events(source, "taken") and events(goal, "dropped"), r


def test_nothing_is_dragged_into_a_program_that_does_not_answer(rig, tmp_path):
    r, (goal, source) = dragged(rig, tmp_path, "drop", stopped=True)
    assert r["status"] == "refused" and "what lies at the goal" in r["reason"], r
    assert not events(source, "press", "taken") and not events(goal, "dropped")
