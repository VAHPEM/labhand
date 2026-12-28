"""What is on the real screen, on two levels. Runs in the helper.

With our extension the shell itself tells the windows, what lies at a point, and whether the desktop holds the keyboard
(a system dialog, the lock screen, the overview). Without it only the accessibility tree is there: it says which window
is active, and nothing of places, so that nothing can be proven about a point.
"""
import contextlib
import json
import time

from gi.repository import Gio, GLib

from atspi import A, REGISTRY, Fail, Node, _read, apps
from place import SHELL, Screen
from windows import Refuse

LEVEL = "org.labhand.Hidden"
HOW = ("without labhand's shell extension it cannot be proven which window lies there: the user can install it with "
       "`labhand-desktop-real install` and a new login")
ACTIVE, MODAL = 1, 16                      # AT-SPI states
SLOW_S = 0.5


class ShellScreen(Screen):
    """With the extension. Every question goes to the shell; `watch` is asked before a window is touched."""
    extension, halt_key = True, False

    def __init__(self, bus, size, watch, key):
        super().__init__(bus, *size)
        self.watch, self.key = watch, key

    def hello(self, end):
        """The extension answers only to a program that can read the user's private files."""
        with open(self.key) as f:
            return self.bus.one(end, SHELL, LEVEL, "Hello", "(s)", f.read().strip())

    def desktop(self, end):
        """Why the desktop itself has the keyboard now, or ""."""
        now = self.state = json.loads(self.bus.one(end, SHELL, LEVEL, "State", None))
        self.halt_key = now["halt_key"]
        if now["locked"]:
            return "the screen is locked"
        return "a dialog or a menu of the desktop itself is open" if now["modal"] else \
            "the overview of the desktop is open" if now["overview"] else ""

    def still(self, window, point, end):
        """Whether an input still goes to this window: the last and short question before it. `point` for the pointer."""
        if point:
            return self.at(*point, end)["window"] == window["id"]
        return not self.desktop(end) and self.state["focus"] == window["id"]

    def do(self, name, action, end, place=(0, 0, 0, 0)):
        with self.watch.mutex:
            try:
                self.watch.look()
            except Refuse as e:
                raise Fail("error", str(e)) from None
            return super().do(name, action, end, place)


class TreeScreen:
    """Without the extension: the windows as the accessibility tree tells them."""
    extension, halt_key = False, False

    def __init__(self, bus, size):
        self.bus, self.size, self.names = bus, size, {}

    def windows(self, end):
        roots = apps(self.bus, end)
        kids = self.bus.many([(a.key, A + "Accessible", "GetChildren", None) for a in roots], end)
        found = [(a, Node(tuple(k), a.app)) for a, r in zip(roots, kids) if not isinstance(r, Fail) for k in r[0]]
        _read(self.bus, [n for _, n in found], end)
        states = self.bus.many([(n.key, A + "Accessible", "GetState", None) for _, n in found], end)
        out = []
        for (a, n), state in zip(found, states):
            bits = 0 if isinstance(state, Fail) else state[0][0]
            if "showing" in n.states and a.name != "gnome-shell":
                name = self.names.setdefault(n.key, f"a{len(self.names) + 1}")
                out.append({"id": name, "key": n.key, "title": n.name, "name": a.name, "pid": a.pid, "parent": "",
                            "kind": "dialog" if n.role in ("dialog", "alert") or bits >> MODAL & 1 else "window",
                            "focused": bool(bits >> ACTIVE & 1), "minimized": False, "frame": [0, 0, 0, 0]})
        if len([w for w in out if w["focused"]]) > 1:      # one of them does not tell the truth
            for w in out:
                w["focused"] = False
        return out

    def window(self, name, end):
        return next((w for w in self.windows(end) if w["id"] == name), None)

    def still(self, window, _, end):
        return bool(self.bus.one(end, window["key"], A + "Accessible", "GetState", None)[0] >> ACTIVE & 1)

    def at(self, *_):
        raise Refuse(HOW)

    do = at

    def desktop(self, end):
        """The shell's own dialogs are in the accessibility tree too."""
        for a in apps(self.bus, end):
            if a.name != "gnome-shell":
                continue
            level, seen = [a], 0
            while level and seen < 600:
                kids = self.bus.many([(n.key, A + "Accessible", "GetChildren", None) for n in level], end)
                level = [Node(tuple(k), a.app) for r in kids if not isinstance(r, Fail) for k in r[0]]
                seen += len(level)
                roles = self.bus.many([(n.key, A + "Accessible", "GetRoleName", None) for n in level], end)
                asked = [n for n, r in zip(level, roles) if not isinstance(r, Fail) and r[0] in ("dialog", "alert")]
                _read(self.bus, asked, end)
                if any("showing" in n.states for n in asked):
                    return "a dialog of the desktop itself is open"
                level = [n for n, r in zip(level, roles) if not isinstance(r, Fail) and r[0] in (
                    "window", "panel", "filler", "generic", "")]
        return ""


def monitors(session, end):
    """[(x, y, width, height, scale)] of the monitors, the first one first."""
    _, there, logical, _ = session.one(end, ("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig"),
                                       "org.gnome.Mutter.DisplayConfig", "GetCurrentState", None)
    sizes = {m[0][0]: mode[1:3] for m in there for mode in m[1] if mode[6].get("is-current")}
    out = []
    for x, y, scale, turn, first, names, _ in logical:
        width, height = sizes[names[0][0]]
        if turn % 2:
            width, height = height, width
        out.append((not first, (x, y, round(width / scale), round(height / scale), scale)))
    return [m for _, m in sorted(out)]


def locked(con):
    """Whether the lock screen is on; what cannot be told counts as locked."""
    name = "org.gnome.ScreenSaver"
    try:
        return con.call_sync(name, "/org/gnome/ScreenSaver", name, "GetActive", None, None, Gio.DBusCallFlags.NONE, 3000,
                             None).unpack()[0]
    except GLib.Error as e:
        return "ScreenShield was not provided" not in e.message        # said by a shell that has no lock screen


def slowness(bus, end):
    """How long the accessibility bus takes for one short question; None when it does not answer."""
    start = time.monotonic()
    with contextlib.suppress(Fail):
        bus.one(min(end, start + 3), REGISTRY, A + "Accessible", "GetChildren", None)
        return time.monotonic() - start
    return None
