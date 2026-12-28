"""Held keys and buttons are let go on every way out, and pictures and input leave nothing behind. The live tests ask
the program what it still holds; the others give the engine a connection that writes down what it is asked."""
import json
import os
import signal
import subprocess

import pytest

from client import ROOT, family, received, until
from test_ends import nothing_stays, part_of
from test_helper_guard import hidden, nobody_came, real, run  # noqa: F401 - fixtures

DESKTOP = ROOT / "labhand/desktop"
# the engine with a connection that writes down each request, and fails at the one with the number FAIL
RECORDED = """
import json, sys
sys.path.insert(0, sys.argv[1])
import engine
from gi.repository import GLib
class Con:
    sent, fail = [], None
    def call_sync(self, _name, _path, _interface, method, body, *_):
        self.sent.append([method, *(body.unpack() if body else ())])
        if self.fail and self.fail(self.sent):
            raise GLib.Error("no")
e, how = engine.Engine(Con(), 1280, 800), sys.argv[2]
e.session = e.stream = "/s"
end, said = engine.time.monotonic() + 9, ""
def stop(*_):
    raise KeyboardInterrupt
try:
    if how == "late":
        e.drag((1, 1), (50, 50), engine.time.monotonic() + 0.1, lambda: None)
    elif how == "stopped":
        e.drag((1, 1), (50, 50), end, stop)
    elif how == "move fails":
        e.con.fail = lambda sent: sent[-1][0].startswith("NotifyPointerMotion") and len(sent) > 5
        e.drag((1, 1), (50, 50), end, lambda: None)
    elif how == "press fails":             # nobody knows whether it went down
        e.con.fail = lambda sent: sent[-1] == ["NotifyKeyboardKeysym", 0x73, True]
        e.press([engine.CTRL, engine.SHIFT], 0x73)
    elif how == "release fails":
        e.con.fail = lambda sent: sent[-1] == ["NotifyKeyboardKeysym", engine.CTRL, False]
        e.press([engine.CTRL, engine.SHIFT], 0x73)
except BaseException as x:
    said = type(x).__name__
print(json.dumps({"said": said, "sent": e.con.sent, "session": e.session}))
"""


@pytest.mark.parametrize("how, said", [("late", "Late"), ("stopped", "KeyboardInterrupt"), ("move fails", "Error"),
                                       ("press fails", "Error"), ("release fails", "")])
def test_whatever_goes_wrong_what_went_down_comes_up(_gi, how, said):
    out = subprocess.run(["/usr/bin/python3", "-c", RECORDED, str(DESKTOP), how], capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    events = [s for s in r["sent"] if s[0] in ("NotifyKeyboardKeysym", "NotifyPointerButton")]
    down, up = [e[1] for e in events if e[2]], [e[1] for e in events if not e[2]]
    assert r["said"] == said and down and up == down[::-1], r
    # when a release itself fails, only the end of the devices is sure to let go
    assert (r["sent"][-1] == ["Stop"] and r["session"] is None) == (how == "release fails"), r


@pytest.fixture
def app(server, tmp_path):
    assert server.call("desktop_start")["status"] == "confirmed"
    state = tmp_path / "state.json"
    pid, window = server.open_input(state, "held")
    x, y = canvas_of(server, window)
    server.call("ui_click", x=x, y=y)
    return server, state, window, (x, y)


def canvas_of(s, window):
    r, image = s.picture(window=window)
    points = [(x, y) for y in range(0, image.height, 5) for x in range(0, image.width, 5)
              if image.getpixel((x, y)) == (0x1a, 0x1a, 0xcc)]
    x, y = points[len(points) // 2]
    return r["origin"][0] + x, r["origin"][1] + y


def drag(s, state, point):
    """A drag that is under way: the program holds the button."""
    n = s.post("tools/call", {"name": "ui_drag", "arguments": {"x1": point[0], "y1": point[1], "x2": point[0] + 60,
                                                              "y2": point[1] + 20}})
    assert until(lambda: received(state)["held"], 10, 0.002)
    return n


def test_a_helper_killed_in_a_drag_and_in_keys_lets_go(app):
    s, state, window, point = app
    n = drag(s, state, point)
    os.kill(part_of(s, b"helper.py"), signal.SIGKILL)
    r = s.answer(n)
    assert not r["ok"] and r["status"] == "unverified" and "helper in the session ended" in r["reason"]
    assert until(lambda: not received(state)["held"], 5)
    assert [60, 20] not in [d[2:] for d in received(state)["drags"]]      # it was cut off, not finished
    n = s.post("tools/call", {"name": "ui_key", "arguments": {"keys": " ".join(["Ctrl+Shift+k"] * 50)}})
    assert until(lambda: "Shift_L" in received(state)["down"], 10, 0.002)
    os.kill(part_of(s, b"helper.py"), signal.SIGKILL)
    assert not s.answer(n)["ok"]
    assert until(lambda: received(state)["down"] == [], 5), received(state)["down"]
    presses = len(received(state)["presses"])          # and the next input is a plain one
    assert s.call("ui_click", x=point[0], y=point[1])["ok"]
    assert until(lambda: len(received(state)["presses"]) == presses + 1, 5)
    assert received(state)["presses"][-1][::4] == [1, 0]


@pytest.mark.parametrize("way", ["stop", "input closes", "killed"])
def test_an_end_in_the_middle_of_a_drag_leaves_nothing(app, way):
    s, state, _, point = app
    seen = family(s.p.pid)
    drag(s, state, point)
    if way == "stop":
        del seen[s.p.pid]
        assert s.call("desktop_stop")["status"] == "confirmed"
        assert not received(state)["held"]             # the call under way came to its end first
    elif way == "input closes":
        s.close()
    else:
        s.p.kill()
        s.p.wait(20)
    nothing_stays(s, seen)


def inside(s):
    """What the session's own PipeWire and shell have open, and the files in its folder."""
    base = s.folder / s.sessions()[0]
    env = {"PATH": "/usr/bin", "XDG_RUNTIME_DIR": str(base / "run"),
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={base}/run/bus"}
    dump = json.loads(subprocess.run(["/usr/bin/pw-dump"], env=env, capture_output=True, timeout=20).stdout)
    casts = subprocess.run(["/usr/bin/gdbus", "introspect", "--session", "--recurse", "--only-properties", "--dest",
                            "org.gnome.Mutter.ScreenCast", "--object-path", "/org/gnome/Mutter/ScreenCast"], env=env,
                           capture_output=True, text=True, timeout=20).stdout
    assert "Mutter/ScreenCast" in casts
    names = [o["info"]["props"].get("node.name") for o in dump if o["type"].endswith(":Node")]
    files = {str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()}
    return sorted(map(str, names)), casts.count("ScreenCast/Stream/"), files


def test_a_picture_leaves_no_cast_no_node_and_no_file(server, tmp_path):
    s = server
    assert s.call("desktop_start")["status"] == "confirmed"
    _, window = s.open_input(tmp_path / "state.json", "pictured")
    s.call("ui_key", keys="F9")                        # the stream of the pointer stays as long as the helper
    before = inside(s)                                 # before the first picture
    for arguments in ({}, {"window": window}, {"max_side": 300}):
        s.picture(**arguments)
    assert until(lambda: inside(s)[:2] == before[:2], 10), (inside(s), before)
    new = inside(s)[2] - before[2]
    assert not [f for f in new if not f.startswith("home/.cache/gstreamer")], new


# the helper's own requests, with an environment that changed after the start
LED_ASTRAY = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
import gestures, guard, helper, picture
made = []
picture.take = picture.screen = lambda *a: made.append("picture") or {}
class Screen:
    size = 1280, 800
    def windows(self, end): return []
h = helper.Helper.__new__(helper.Helper)
g = gestures.Gestures.__new__(gestures.Gestures)
h.state = g.state = json.loads(sys.argv[2])
g.screen, g.helper = Screen(), h
for ask in (lambda: g.screenshot({"ref": "", "window": "", "max_side": 100}, 9e9), lambda: g.shot(9e9)):
    os.environ.update(json.loads(sys.argv[3]))
    try:
        ask()
        print(json.dumps({"refused": "", "made": made}))
    except guard.Refused as e:
        print(json.dumps({"refused": str(e), "made": made}))
"""


# the boxes that got another colour between two pictures of 60x40, and what is told as lit at (20, 15)
WHAT_IS_LIT = """
import json, sys
sys.path.insert(0, sys.argv[1])
import picture
def draw(boxes):
    data = bytearray(60 * 40 * 3)
    for x, y, w, h in boxes:
        for r in range(y, y + h):
            data[(r * 60 + x) * 3:(r * 60 + x + w) * 3] = b"x" * 3 * w
    return bytes(data), 180
print(json.dumps(picture.lit(draw([]), draw(json.loads(sys.argv[2])), 20, 15)))
"""
NODE = [10, 10, 20, 10]


@pytest.mark.parametrize("boxes, told", [
    ([NODE], NODE), ([NODE, [36, 10, 20, 10]], NODE), ([[36, 10, 20, 10]], None), ([], None),
    ([[0, 0, 60, 40]], [0, 0, 60, 40]), ([NODE, [30, 10, 20, 10]], [10, 10, 40, 10])])
def test_only_what_is_lit_at_the_pointer_counts(_gi, boxes, told):
    out = subprocess.run(["/usr/bin/python3", "-c", WHAT_IS_LIT, str(DESKTOP), json.dumps(boxes)],
                         capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout) == told, out.stderr


@pytest.mark.parametrize("a, b, told", [
    ((0, 15), (35, 15), True), ((15, 5), (15, 25), True), ((0, 15), (15, 25), True),      # both sides; left and below
    ((0, 15), (5, 15), False), ((0, 15), (5, 25), False), ((0, 25), (35, 25), False),     # one side; a corner; below
    ((0, 15), (15, 15), False), ((0, 10), (35, 10), False)])       # one is in the box; at the edge of it
def test_dark_points_that_one_layer_cannot_hide(a, b, told):
    code = "import sys; sys.path.insert(0, sys.argv[1]); from boxes import around; print(around(*eval(sys.argv[2])))"
    for pair in ((NODE, a, b), (NODE, b, a)):
        out = subprocess.run(["/usr/bin/python3", "-B", "-c", code, str(DESKTOP), repr(pair)], capture_output=True,
                             text=True, timeout=30)
        assert out.stdout.strip() == str(told), out.stderr


def test_a_picture_that_does_not_come_is_told(_gi):
    """The place cannot be proven then: refused with that reason, not with a guess at another one."""
    code = """import sys; sys.path.insert(0, sys.argv[1])
import gestures, picture, proof
def fails(*_): raise picture.NoPicture("the screen cast gave no frame")
proof.Proof = fails
try: print(gestures.Gestures.__new__(gestures.Gestures)._prove({}, 0))
except gestures.Refuse as e: print("refused:", e)"""
    out = subprocess.run(["/usr/bin/python3", "-B", "-c", code, str(DESKTOP)], capture_output=True, text=True, timeout=30)
    assert out.stdout.startswith("refused:") and "gave no frame" in out.stdout, out.stderr


TIME_IS_UP = """import sys, time, types; sys.path.insert(0, sys.argv[1])
import picture, proof
from atspi import Fail, Node
def shell(answer):
    def call(*a):
        time.sleep(0.1)
        if time.monotonic() >= a[-1]: raise Fail("slow", "no answer in time")
        return answer
    return call
picture.lit = lambda *_: None
p, n, up = proof.Proof.__new__(proof.Proof), Node(("a", "b"), "app"), Node(("a", "c"), "app")
n.view, n.role, up.view, up.children, n.parent = [0, 0, 20, 20], "button", [0, 0, 90, 90], [n], up
up.room, up.over, n.shown, up.shown = [70, 70], [False, False], True, True
screen = types.SimpleNamespace(size=(900, 900), at=shell({"window": "w"}), windows=shell([{"id": "w"}]))
p.g = types.SimpleNamespace(screen=screen, shot=shell(b""), engine=types.SimpleNamespace(move=lambda *_: None))
p.node, p.nodes, p.above, p.most, p.gaps = n, [n], [up], [70, 70], []
p.origin, p.window, p.looked, p.found, p.dark_at = [0, 0], "w", [], [], []
p._relate(n)
p.last = time.monotonic() + 9; p.end = time.monotonic() + 1
try: print(p.point())
except proof.Refuse as e: print("refused:", e)"""


def test_a_proof_that_takes_too_long_is_not_blamed_on_the_program(_gi):
    """The bug: the search's own limit was given to the shell's calls, and their failure was told as the program's."""
    out = subprocess.run(["/usr/bin/python3", "-B", "-c", TIME_IS_UP, str(DESKTOP)], capture_output=True, text=True,
                         timeout=30)
    assert out.stdout.startswith("refused:") and "time was too short" in out.stdout, out.stderr[-900:]


@pytest.mark.parametrize("name", ["PIPEWIRE_REMOTE", "XDG_RUNTIME_DIR"])
def test_no_picture_is_taken_when_the_environment_leads_elsewhere(real, hidden, name):  # noqa: F811
    listener, path = real
    state, env = hidden
    said, err = run(["-c", LED_ASTRAY, str(DESKTOP), json.dumps(state), json.dumps({name: os.path.dirname(path)})],
                    env)
    assert len(said) == 2 and all(r["refused"] and r["made"] == [] for r in said), (said, err)
    nobody_came(listener)
