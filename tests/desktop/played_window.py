"""How a window is read and judged, with a played accessibility bus: what a busy machine or a very long page would only show
by chance. Each function runs the helper's code in the system's Python."""
import subprocess

from client import ROOT
from real_kit import PYTHON

BEGIN = """import sys, time, types
sys.path.insert(0, sys.argv[1])
import atspi, real_gestures, real_guard, real_window
from atspi import Fail, Node
what = sys.argv[2:]
"""

# a window with two children; a bus that answers as told
LOOK = BEGIN + """
waits = "slow" in what                     # the last answer comes when the time is over
class Bus:
    silent, owners, web = set(), {}, set()
    def many(self, calls, end):
        return [self.answer(*c) if time.monotonic() < end else Fail("slow") for c in calls]
    def answer(self, key, interface, method, *_):
        if key[1] == "/b" and method in what:
            return Fail("error")
        if method == "GetChildren":
            if waits and key[1] == "/b":
                time.sleep(0.5)
            if "failed" in what:
                return Fail("error")
            return ([(":1.1", "/a"), (":1.1", "/b")] if key[1] == "/w" and "empty" not in what else [],)
        name, kinds = "" if key[1] == "/b" and "nameless" in what else "button", ["x.EditableText"] if "field" in what else []
        return {"GetRoleName": (name,), "GetRole": (43,), "Get": ("Go",), "GetState": ([1 << 25, 0],),
                "GetInterfaces": (kinds,)}.get(method, Fail("error"))
look = real_window.Whole(Bus(), [Node((":1.1", "/w"), "app")], time.monotonic() + (-1 if "late" in what else 0.4 if waits else 9))
print(look.seen, look.complete)
"""

# what may be typed or pressed, by what a look at the window found
RULE = BEGIN + """
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
window = {"id": "w1", "title": "Notes", "kind": "window", "focused": True, "pid": 1}
g.screen = types.SimpleNamespace(windows=lambda end: [window])
g.end, g.before, g.holder, g.owners_refused = 0, {"w1"}, None, lambda *_: ""
node = Node((":1.1", "/f"), "app")
node.role, node.name, node.states = what[1], "Note", {"focused", *what[2].split("+")}
if what[3:]:                               # the field is read from a bus; this is its role's number, or "error"
    def answer(key, interface, method, *_):
        return {"GetRoleName": (what[1],), "Get": ("Code",), "GetState": ([1 << 7 | 1 << 12, 0],), "GetChildren": ([],),
                "GetInterfaces": (["x.EditableText"],),
                "GetRole": Fail("error") if what[3] == "error" else (int(what[3]),)}.get(method, Fail("error"))
    atspi._read(types.SimpleNamespace(many=lambda calls, end: [answer(*c) for c in calls], web=set(), owners={}),
                [node], 0)
    assert {"focused", "editable"} <= node.states, node.states
look = real_window.Whole.__new__(real_window.Whole)
look.nodes, look.seen, look.complete = [node], what[0] != "unread", what[0] == "whole"
g.whole = lambda *_: look
for ask in (lambda: g.no_secret(window), lambda: g.no_login(window, 0)):
    try:
        ask()
        print("allowed")
    except real_gestures.Refuse as e:
        print("refused:", e)
"""

# the page had the keyboard at the last look; since then it went to a password field in it, and the page still says so
MOVED = BEGIN + """
def read(bus, nodes, end):
    for n in nodes:
        n.role, n.states = "document web", {"focused"}
real_gestures._read = read
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
window = {"id": "w1", "title": "Notes", "kind": "window", "focused": True, "pid": 1}
g.screen = types.SimpleNamespace(windows=lambda end: [window])
g.bus, g.end, g.before, g.owners_refused = None, 0, {"w1"}, lambda *_: ""
page, field = Node((":1.1", "/p"), "app"), Node((":1.1", "/f"), "app")
read(None, [page], 0)
field.parent, field.role, field.states = page, "password text", {"focused", "editable"}
g.holder = "w1", page, {":1.1"}
look = real_window.Whole.__new__(real_window.Whole)
look.nodes, look.seen, look.complete = [page, field], True, True
g.whole = lambda *_: look
try:
    g.no_secret(window)
    print("allowed")
except real_gestures.Refuse as e:
    print("refused:", e)
"""

NAME = BEGIN + """
for name in sys.stdin.read().splitlines():
    n = Node((":1.1", "/x"), "")
    n.role, n.states, n.name = "text box", {"editable"}, name
    print(bool(real_guard.secret_field(n)))
"""


# a combination of keys, or a click with Ctrl, through the real engine and guard; only what is sent stays here
HELD = BEGIN + """
import contextlib, threading
import engine, keys, real_engine
sent, reads = [], []
engine.Engine._send = lambda self, method, signature=None, *values: sent.append(values)
e = real_engine.RealEngine.__new__(real_engine.RealEngine)
nothing = lambda *_: None
e.watch = types.SimpleNamespace(own=0, mutex=threading.RLock(), look=nothing, settle=nothing, sent=nothing)
e.mutex, e.down, e.session, e.opening, e.at, e.count, e.coming = e.watch.mutex, [], "s", False, (5, 5), 0, None
window = {"id": "w1", "title": "Notes", "name": "n", "kind": "window", "focused": True, "pid": 1}
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
g.engine, g.bus, g.monitors, g.pids = e, None, [(0, 0, 9, 9, 1)], {}
g.programs = types.SimpleNamespace(refused=lambda pid: "")
g.screen = types.SimpleNamespace(extension=True, desktop=lambda end: "", windows=lambda end: [window],
                                 at=lambda *_: {"window": "w1"}, still=lambda *_: True)
g.start(time.monotonic() + 20, {"w1"})
g.owners_refused, g._nodes_at = lambda *_: "", lambda *_: []
e.allow, e.still = g.allow, g.still

def tell(n):
    n.role, n.states = "document web", {"focused"}
    if "moves" in what and e.down:
        n.states = set()

def read(bus, nodes, end):
    for n in nodes:
        tell(n)

class Look:
    seen = complete = True
    def __init__(self, *_):
        reads.append(list(e.down))
        page, button = Node((":1.1", "/p"), "app"), Node((":1.1", "/b"), "app")
        tell(page)
        button.role = "password text" if "secret" in what else "button"
        self.nodes = [page, button]
    owners, focused = lambda self: {":1.1"}, lambda self: self.nodes[:1]
    login_at = lambda self, secret_field, keys=(): next((why for n in self.nodes if (why := secret_field(n))), "")
real_gestures._read, real_window.Whole, real_window.frames_of = read, Look, lambda *_: [1]
said = "sent"
try:
    if what[0] == "click":
        with e.holding(keys.modifiers("ctrl")):
            e.click(5, 5, "left", 1)
    else:
        e.press(*keys.combination(what[0]))
except real_gestures.Refuse as why:
    said = f"refused: {why}"
print(len(sent), sum(map(bool, reads)), len(e.down), said)
"""


def _run(code, *args, text=None):
    done = subprocess.run([PYTHON, "-X", "utf8", "-c", code, str(ROOT / "labhand/desktop"), *args], input=text,
                          capture_output=True, encoding="utf-8", timeout=30)
    assert not done.returncode, done.stderr
    return done.stdout.strip()


def looked(*what):
    """`seen` and `complete` of a window that is read: late, slow, failed, empty, or as it should be."""
    return _run(LOOK, *what)


def combined(what, *more):
    """(inputs that were sent, reads of the whole window while something was held, what is held at the end, the answer)
    of a combination. `secret`: the window holds a password field; `moves`: the focus moves after the modifier."""
    sent, reads, held, said = _run(HELD, what, *more).split(" ", 3)
    return int(sent), int(reads), int(held), said


def allowed(read, role, states="", *number):
    """The answers for typing and for pressing, when a window was read whole, in view only (`view`), or not (`unread`).
    `number`: the field is read from a bus that answers so when it is asked for the role's number."""
    return _run(RULE, read, role, states, *number).splitlines()


def after_a_move():
    """The answer for a key when the keyboard went to a password field within a web page since the last one."""
    return _run(MOVED)


def secret_names(names):
    """Those of the names that say that a field is one for a password."""
    said = _run(NAME, text="\n".join(names)).splitlines()
    return [name for name, yes in zip(names, said, strict=True) if yes == "True"]
