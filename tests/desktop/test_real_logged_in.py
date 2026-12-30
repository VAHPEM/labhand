"""What was found in a really logged-in session (GNOME 50, Qt 6.10, Electron 45), replayed without one: the file manager
that shows the portal's file chooser, Electron's command line, Qt's lengths and borders, and a lock during an action."""
import os
import subprocess
import time

import pytest
from client import ROOT, until
from real_kit import PYTHON, Rig, events
from test_real_round2 import judged, named

INPUT = ("key", "text", "press", "scroll", "drag", "pasted", "clicked")


def helpers(code, *args):
    """Run a piece of the helper's code in the system's Python; returns what it printed."""
    done = subprocess.run([PYTHON, "-c", "import sys\nsys.path.insert(0, sys.argv[1])\n" + code,
                           str(ROOT / "labhand/desktop"), *args], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


# --- Electron writes its command line again, as one word

@pytest.mark.parametrize("line, why", [
    ("--force-renderer-accessibility {}/notes", ""), ("{}/notes --user-data-dir=/x y", ""), ("{}/my notes", ""),
    ("{}/notes/app.asar", ""), ("{}/bitwarden", "password manager"),
    ("{}/keepassxc desktop/app.asar", "password manager"), ("{}/ccbridge/app", "ccbridge"), ("{}/tabby/app.asar", "terminal"),
    ("--enable-x {}/hyper --no-sandbox", "terminal"),
    ("{}/not there", "cannot be identified"), ("notes", "cannot be identified"), ("--enable-x", "cannot be identified"),
    ("-e {}/notes", "cannot be identified"),
    # each can be read in two ways
    ("{}/bitwarden desktop/app.asar", "cannot be identified"), ("{}/two words", "cannot be identified"),
    ("notes {}/notes", "cannot be identified"), ("{}/gone {}/notes", "cannot be identified"),
    ("--user-data-dir=/x y {}/notes", "cannot be identified")])
def test_the_command_line_of_electron(tmp_path, line, why):
    for name in ("notes", "my notes", "bitwarden", "bitwarden desktop", "ccbridge/app", "keepassxc desktop", "tabby", "hyper",
                 "two", "two words"):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "app.asar").touch()
    exe = named(tmp_path, "electron")
    # one word with spaces, and Python under that name waits for its script on the pipe
    p = subprocess.Popen([f"{exe} {line.replace('{}', str(tmp_path))}"], executable=exe, stdin=subprocess.PIPE)
    try:
        assert until(lambda: os.readlink(f"/proc/{p.pid}/exe") == exe, 10)
        said = judged(p.pid)
        assert why in said if why else said == "", said
    finally:
        p.kill()
        p.wait()
        p.stdin.close()


@pytest.mark.parametrize("words, shows", [
    (["electron --type=renderer --crashpad"], True), (["electron", "--type=renderer"], True),
    (["electron --type=gpu-process --x"], False), (["electron /x/--type=renderer-notes"], False)])
def test_a_process_that_shows_web_pages_is_known_by_its_line(words, shows):
    p = subprocess.Popen(words, executable=os.path.realpath(PYTHON), stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) \
        if len(words) == 1 else subprocess.Popen(["bash", "-c", 'exec -a "$1" sleep 30', "x", " ".join(words)])
    try:
        code = "import os, real_guard, procs\nprocs.descendants = lambda pid: [pid]\n" \
               "print(real_guard.Programs.browses(int(sys.argv[2])))"
        assert until(lambda: helpers(code, str(p.pid)) == str(shows), 5)
    finally:
        p.kill()
        p.wait()


# --- a page of many parts

LARGE = """
import atspi, real_guard, real_window, time
n, slow, clock = int(sys.argv[2]), float(sys.argv[3]), [0]
time.monotonic = lambda: clock[0]          # only the bus takes time, whatever else this machine does
class Bus:
    "A page of n paragraphs in 90 sections; what follows the last one, out of view, is a password field."
    silent, owners, web = set(), {}, set()
    def many(self, calls, end):
        clock[0] += slow * len(calls)
        return [self.answer(*c) for c in calls]
    def answer(self, key, interface, method, _sig, *v):
        path = key[1]
        if method == "GetChildren":
            kids = {"/w": ["/d"], "/d": [f"/s{i}" for i in range(90)]}.get(path, [])
            if path.startswith("/s"):
                kids = [f"/p{path[2:]}.{i}" for i in range(n // 90)] + ["/hidden"] * (path == "/s89")
            return ([(":1.1", k) for k in kids],)
        out = path == "/hidden" or path[:2] in ("/s", "/p") and int(path[2:].split(".")[0]) > 0
        role = "password text" if path == "/hidden" else {"/w": "frame", "/d": "document web"}.get(path, "paragraph")
        states = (1 << 8 if out else 1 << 25) | (1 << 7 if path == "/hidden" else 0)
        return {"GetRoleName": (role,), "GetState": ([states, 0],), "GetInterfaces": ([],), "Get": ("x",)}[method]
look = real_window.Whole(Bus(), [atspi.Node((":1.1", "/w"), "app")], 4)
print(look.complete, look.seen, bool(look.login_at(real_guard.secret_field)), clock[0] < 4)
"""


@pytest.mark.parametrize("parts, slow, said", [
    (3000, 0, "True True True True"), (9500, 0, "True True True True"),
    (10500, 0, "False True False True"),   # not whole: nothing is pressed
    (9500, 0.0001, "False True False True")])  # the time is over first, and what is in view is still read
def test_a_password_field_out_of_view_in_a_large_page(parts, slow, said):
    assert helpers(LARGE, str(parts), str(slow)) == said


# --- the first question to the accessibility bus

def test_programs_are_asked_to_tell_their_active_window(rig):
    """Chromium and Electron do so only then."""
    assert rig.real.status()["ok"]
    said = helpers("""import atspi, time
bus = atspi.Bus(atspi.connect(sys.argv[2]))
address = bus.one(time.monotonic() + 9, ("org.a11y.Bus", "/org/a11y/bus"), "org.a11y.Bus", "GetAddress", None)
bus = atspi.Bus(atspi.connect(address))
print(bus.one(time.monotonic() + 9, (atspi.REGISTRY[0], "/org/a11y/atspi/registry"), atspi.REGISTRY[0],
              "GetRegisteredEvents", None))""", rig.target.bus)
    assert "window:activate" in said.casefold(), said


# --- Qt

INSERT = """
import helper, atspi, types
class Bus:
    "A field that holds 'ab|cd', of a toolkit that takes the length as Qt does, or as GTK does."
    silent, held = set(), "abcd"
    def __init__(self, qt): self.qt = qt
    def many(self, calls, end): return [self.answer(*c) for c in calls]
    def one(self, end, *call): return self.answer(*call)[0]
    def answer(self, key, interface, method, _sig, *v):
        if method == "InsertText":
            at, text, size = v
            raw = text.encode("utf-16-le" if self.qt else "utf-8")
            size *= 2 if self.qt else 1
            got = raw[:size].decode("utf-16-le" if self.qt else "utf-8", "replace") + "#" * max(0, size - len(raw))
            self.held = self.held[:at] + got + self.held[at:]
            return (True,)
        return {"ToolkitName": ("Qt" if self.qt else "GTK",), "Version": ("6",), "CaretOffset": (2,)}[v[-1]]
for qt in (True, False):
    h = helper.Helper.__new__(helper.Helper)
    h.bus = bus = Bus(qt)
    node = atspi.Node((":1.1", "/f"), "app")
    node.role, node.interfaces, node.states = "text", ["EditableText"], {"editable", "enabled"}
    h.node, h.read_text = lambda *_: node, lambda *_: bus.held
    out = h.set_text({"ref": "r1", "text": sys.argv[2], "mode": "insert"}, 9e9)
    print(bus.held == "ab" + sys.argv[2] + "cd", out.get("status", "good"))
"""


@pytest.mark.parametrize("text", ["plain", "Tiếng Việt: đường phố Nguyễn Huệ", "a 🙂 b"])
def test_text_is_inserted_whole_whatever_the_toolkit_counts(text):
    assert helpers(INSERT, text) == "True good\nTrue good"


TYPED = """
import types
import atspi, gestures, helper
class Bus:
    "A field whose positions are units of UTF-16, as in Qt, or characters. Setting the caret inside a character fails."
    silent = set()
    def __init__(self, qt, held, caret, chosen):
        self.qt, self.code, self.unit = qt, *(("utf-16-le", 2) if qt else ("utf-32-le", 4))
        self.held, self.caret, self.chosen = held.encode(self.code), caret, chosen
    def many(self, calls, end): return [self.answer(*c) for c in calls]
    def one(self, end, *call): return self.answer(*call)[0]
    def text(self, end=None): return self.held[:end].decode(self.code)
    def cut(self, first, last, new=b""):
        self.held = self.held[:first * self.unit] + new + self.held[last * self.unit:]
        self.text()
    def answer(self, key, interface, method, _sig=None, *v):
        if method == "InsertText":
            at, text, size = v
            self.cut(at, at, text.encode(self.code)[:size * 2] if self.qt else text.encode()[:size].decode().encode(self.code))
        elif method == "DeleteText":
            self.cut(*v)
            self.chosen = ()
        elif method == "SetCaretOffset":
            self.text(v[0] * self.unit)
            self.caret = v[0]
        elif method == "GetNSelections":
            return (int(bool(self.chosen)),)
        elif method == "GetSelection":
            return self.chosen or (0, 0)
        elif method == "Get":
            return {"ToolkitName": ("Qt" if self.qt else "GTK",), "Version": ("6",), "CaretOffset": (self.caret,)}[v[-1]]
        return (True,)
for qt, held, caret, chosen, texts, wanted in (
        (0, "", 0, (), ("a 🙂 b", "cd"), "a 🙂 bcd"), (1, "", 0, (), ("a ệ b", "cd"), "a ệ bcd"),
        (1, "", 0, (), ("a 🙂 b", "cd"), "a 🙂 bcd"), (1, "🙂🙂 x", 4, (), ("một 𝒳", "🙂", "."), "🙂🙂một 𝒳🙂. x"),
        (1, "🙂abc🙂", 5, (2, 5), ("đ", "e"), "🙂đe🙂"), (1, "a🙂b", 2, (), ("x", "y"), "axy🙂b"),   # between the halves
        (1, "🙂ab", 1, (1, 3), ("x", "y"), "xyb"), (1, "🙂", 99, (), ("x",), "🙂x")):
    bus = Bus(qt, held, caret, chosen)
    h = helper.Helper.__new__(helper.Helper)
    node = atspi.Node((":1.1", "/f"), "app")
    node.role, node.interfaces, node.states = "text", ["EditableText", "Text"], {"editable", "enabled"}
    h.bus, h.node, h.read_text, h.ref = bus, lambda *_: node, lambda *_: bus.text(), lambda n: "r1"
    g = gestures.Gestures.__new__(gestures.Gestures)
    g.helper, g.bus = h, bus
    said = [g._insert(node, t, 9e9).get("status", "good") for t in texts]
    print(bus.text() == wanted and set(said) == {"good"} or (qt, held, ascii(bus.text()), said))
"""


def test_text_goes_where_the_caret_is_behind_characters_outside_the_bmp():
    """Several calls in a row, a selection, and a caret that a program put between the two halves of a character."""
    assert helpers(TYPED).splitlines() == ["True"] * 8


def test_the_inside_of_a_window_that_qt_decorates():
    """Told size of the inside, the shell's frame, where the inside begins; the first pair was measured."""
    said = helpers("""import place
for told, frame in (((0, 0, 500, 400), (422, 196, 502, 440)), ((0, 0, 500, 400), (10, 20, 500, 438)),
                    ((0, 0, 500, 400), (0, 0, 503, 440)), ((0, 0, 500, 400), (0, 0, 502, 400)),
                    ((0, 0, 500, 400), (0, 0, 560, 440)), ((0, 0, 500, 400), (0, 0, 502, 700)),
                    ((0, 0, 510, 400), (0, 0, 500, 440))):
    print(place.in_border(told, frame))""")
    assert said.splitlines() == ["[423, 235]", "[10, 58]", "None", "None", "None", "None", "None"]


# --- a window opens in the very moment of a press

MOMENT = """
import contextlib, threading, types
import engine, real_engine, real_gestures
opens, kind, pid, clock, seen, slow = sys.argv[2], sys.argv[3], int(sys.argv[4]), [100.0], [], [float(sys.argv[5])]
real_engine.time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None)
form = {"id": "w1", "title": "Form", "name": "f", "kind": "window", "pid": 1, "frame": [0, 0, 50, 50]}
new = {"id": "w2", "title": "Report", "name": "l", "kind": kind, "pid": pid, "frame": [0, 0, 50, 50]}
there = lambda: [form, new] if opens in seen else [form]

def look():
    seen.append("look")

def at(*_):
    if "press" not in seen:
        seen.append("still")
        clock[0] += slow.pop() if slow else 0
    return {"window": there()[-1]["id"]}

def send(self, method, signature=None, *values):
    seen.append("press" if values[1] else "release")
engine.Engine._send = send
nothing = lambda *_: None
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
g.refused = lambda pid: ""
g.programs = types.SimpleNamespace(refused=lambda pid: "")
g.screen = types.SimpleNamespace(at=at, windows=lambda end: there(), size=(99, 99))
g.screen.still = lambda window, point, end: at()["window"] == window["id"]
watch = types.SimpleNamespace(own=0, mutex=threading.RLock(), look=look, settle=nothing, sent=nothing)
e = real_engine.RealEngine(types.SimpleNamespace(signal_subscribe=nothing), 9, 9, watch,
                           lambda *_: vars(g).update(judged=(form, (5, 5)), pressed=(form, (5, 5))), g.still)
g.engine, e.landed, e.session, e.at = e, g.landed, "s", (5, 5)
g.start(0, {"w1"})
said = "sent"
try:
    with e.holding([engine.BUTTONS["left"]], "button"):
        pass
except real_gestures.Refuse as why:
    said = str(why)
print(" ".join(seen), "|", said)
"""


@pytest.mark.parametrize("opens, kind, pid, slow, asked, said", [
    ("never", "window", 2, 0, "look still press look release", "sent"),
    ("never", "window", 2, 0.05, "look still look still press look release", "sent"),   # the first look is old by then
    # while the user's input was looked for; then it is asked again which window that is, and nothing is pressed
    ("look", "window", 2, 0, "look still still", "is no longer the one"),
    ("press", "window", 2, 0, "look still press look release", "may have got the last input"),
    ("press", "window", 1, 0, "look still press look release", "may have got the last input"),
    ("press", "popup", 1, 0, "look still press look release", "sent"),         # the menu of the button that was pressed
    ("press", "popup", 2, 0, "look still press look release", "may have got the last input")])
def test_a_window_that_opens_in_the_moment_of_a_press(opens, kind, pid, slow, asked, said):
    order, _, answer = helpers(MOMENT, opens, kind, str(pid), str(slow)).partition(" | ")
    assert order == asked and said in answer, (order, answer)


# --- the lock screen comes during an action

LOCKED = """
import real_helper, types
h = real_helper.RealHelper.__new__(real_helper.RealHelper)
h.target = types.SimpleNamespace(halted=lambda: False)
h.session = types.SimpleNamespace(con=types.SimpleNamespace(is_closed=lambda: False))
h.watch = types.SimpleNamespace(why="")
raw = {"ok": False, "status": "unverified", "reason": "GDBus.Error: No such interface"}
for locked, count in ((True, 3), (True, 0), (False, 3)):
    real_helper.real_screen.locked = lambda con: locked
    out = h._ended(raw, types.SimpleNamespace(count=count, cut=False, partly="", dropped=""))
    print(out["status"], out["reason"])
"""


def test_an_action_that_the_lock_ended_says_so():
    cut, before, other = helpers(LOCKED).splitlines()
    assert cut.startswith("refused the screen is locked: the action ended there; 3 inputs had been sent"), cut
    assert before == other == "unverified GDBus.Error: No such interface"


# --- the file manager, which shows the portal's file chooser too

@pytest.fixture(scope="module", params=[True, False], ids=["extension", "tree"])
def rig(request, runtime):
    with Rig(runtime, extension=request.param) as r:
        r.extension = request.param
        yield r


def test_nothing_is_done_in_the_file_manager_while_it_shows_the_file_chooser(rig, tmp_path):
    switch, log = tmp_path / "open", tmp_path / "log.jsonl"
    pid, window = rig.run("chooser_app.py", switch, log, "files", "button")
    try:
        assert rig.focused(pid)
        time.sleep(0.3)
        field, button = rig.ref("text box", "Field", pid), rig.ref("button", "Count", pid)
        w = next(w for w in rig.windows() if w["id"] == window)
        assert "never_touched" not in w
        assert rig.act("type", "abc")["status"] == "confirmed" and events(log, "text")
        switch.touch()
        time.sleep(0.2)
        assert "file chooser" in next(w for w in rig.windows() if w["id"] == window)["never_touched"]
        before = len(events(log, *INPUT))
        tries = [("type", ("xyz",)), ("key", ("Return",)), ("set_text", (field, "xyz")), ("act", (button,))]
        if rig.extension:
            tries += [("click", ("", w["x"] + 250, w["y"] + 300)), ("click", (button,)),
                      ("drag", (w["x"] + 200, w["y"] + 280, w["x"] + 260, w["y"] + 300))]
        for name, args in tries:
            r = rig.act(name, *args)
            assert r["status"] == "refused" and "file chooser" in r["reason"], (name, r)
        time.sleep(0.3)
        assert len(events(log, *INPUT)) == before
        switch.unlink()
        time.sleep(0.2)
        assert rig.act("type", "d")["status"] == "confirmed" and len(events(log, *INPUT)) > before
    finally:
        rig.stage.end(pid)
