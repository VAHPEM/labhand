"""AT-SPI over plain D-Bus calls, for the helper inside a hidden session (system Python, `gi`, nothing else).

Not libatspi: it finds the accessibility bus by itself, and the guard must see every address before it is used.
Calls are sent together and answered as they come, so a tree of some hundred nodes takes a fraction of a second.
"""
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

A = "org.a11y.atspi."
ROOT = "/org/a11y/atspi/accessible/root"
REGISTRY = (A + "Registry", ROOT)
PROPS = "org.freedesktop.DBus.Properties"
CALL_MS = 3000                             # one call to one program; a loaded machine needs more than a moment
IN_FLIGHT = 100
MAX_READ = 4000                            # nodes looked at in one call
STATES = {4: "checked", 5: "collapsed", 7: "editable", 8: "enabled", 9: "expandable", 10: "expanded", 11: "focusable",
          12: "focused", 20: "pressed", 23: "selected", 24: "sensitive", 25: "showing", 32: "indeterminate",
          36: "invalid", 41: "checkable", 43: "read-only"}
# these open a surface of their own: their position says nothing about what is around them
SURFACES = {"window", "frame", "dialog", "alert", "file chooser", "popup menu", "popover", "menu", "tool tip",
            "combo box"}
PLAIN = {"generic", "panel", "filler", "label", "static", "text", "paragraph", "list", "list item", "image",
         "separator", "scroll bar", "scroll pane", "viewport", "group", "grouping", "section", "redundant object",
         "tool bar", "table", "table row", "table cell", "window", "frame", "tab panel", "unknown"}
SECRET = "password text"
LABELLED_BY = 2                            # a relation: the label beside a widget that has no name of its own


class Fail(Exception):
    """kind: gone (the program ended), missing (it says that it has no such object), slow (it did not answer), error
    (it answered with another error)."""

    def __init__(self, kind, text=""):
        super().__init__(text)
        self.kind = kind


def _kind(error):
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
        return "slow"
    remote = Gio.DBusError.get_remote_error(error) or ""
    if remote.endswith((".ServiceUnknown", ".NameHasNoOwner", ".NoReply", ".Disconnected")):
        return "gone"
    if remote.endswith((".UnknownObject", ".UnknownMethod", ".UnknownInterface")):
        return "missing"
    return "gone" if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CLOSED) else "error"


def connect(address):
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    return Gio.DBusConnection.new_for_address_sync(address, flags, None, None)


class Bus:
    def __init__(self, connection):
        self.con = connection
        self.silent = set()                # programs that let a call time out in this request: not asked again

    def many(self, calls, end):
        """Make calls (node, interface, method, signature, *values). Returns a list of answers, a Fail for each that
        failed. A program that does not answer costs one time limit, not one per call."""
        out, context = [None] * len(calls), GLib.MainContext.default()
        pending, following = set(), 0

        def done(con, result, i):
            pending.discard(i)
            try:
                out[i] = con.call_finish(result).unpack()
            except GLib.Error as e:
                out[i] = Fail(_kind(e), e.message)
                if out[i].kind == "slow":
                    self.silent.add(calls[i][0][0])

        while following < len(calls) or pending:
            while following < len(calls) and len(pending) < IN_FLIGHT:
                i, following = following, following + 1
                (name, path), interface, method, signature, *values = calls[i]
                left = int(min(CALL_MS, (end - time.monotonic()) * 1000))
                if left <= 0 or name in self.silent:
                    out[i] = Fail("slow", "no answer in time")
                    continue
                pending.add(i)
                self.con.call(name, path, interface, method, GLib.Variant(signature, tuple(values)) if signature
                              else None, None, Gio.DBusCallFlags.NO_AUTO_START, left, None, done, i)
            if pending:
                context.iteration(True)
        return out

    def one(self, end, *call):
        answer = self.many([call], end)[0]
        if isinstance(answer, Fail):
            raise answer
        return answer[0] if len(answer) == 1 else answer


def states_of(words):
    bits = words[0] | (words[1] << 32 if len(words) > 1 else 0)
    return {name for bit, name in STATES.items() if bits >> bit & 1}


def _clip(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    return x, y, min(a[0] + a[2], b[0] + b[2]) - x, min(a[1] + a[3], b[1] + b[3]) - y


class Node:
    """One accessible object with what was read of it."""

    def __init__(self, key, app, parent=None):
        self.key, self.app, self.parent, self.children = key, app, parent, []
        self.role = self.name = ""
        self.states, self.interfaces, self.actions = set(), [], []
        self.text = self.value = self.view = None
        self.visible = True
        self.fail = None                   # why nothing could be read of it: the kind of the Fail


def _get(answer, default):
    return default if isinstance(answer, Fail) else answer[0]


def _read(bus, nodes, end):
    """Fill in the nodes; returns the children of each, as keys."""
    a, calls = A + "Accessible", []
    for n in nodes:
        calls += [(n.key, a, "GetRoleName", None), (n.key, PROPS, "Get", "(ss)", a, "Name"),
                  (n.key, a, "GetState", None), (n.key, a, "GetInterfaces", None), (n.key, a, "GetChildren", None)]
    answers = bus.many(calls, end)
    children, more = [], []
    for i, n in enumerate(nodes):
        role, name, states, interfaces, kids = answers[5 * i:5 * i + 5]
        n.fail = role.kind if isinstance(role, Fail) else None
        n.role, n.name = _get(role, ""), " ".join(str(_get(name, "")).split())
        n.states = states_of(_get(states, [0]))
        n.interfaces = [x.rsplit(".", 1)[1] for x in _get(interfaces, [])]
        children.append(_get(kids, []))
        if "Component" in n.interfaces:
            more.append((n, "extents", (n.key, A + "Component", "GetExtents", "(u)", 1)))      # 1: in the window
        if "Action" in n.interfaces and n.role not in PLAIN:
            more.append((n, "actions", (n.key, A + "Action", "GetActions", None)))
        if "Text" in n.interfaces and n.role != SECRET and ("EditableText" in n.interfaces or not n.name):
            more.append((n, "text", (n.key, A + "Text", "GetText", "(ii)", 0, -1)))
        if "Value" in n.interfaces:
            more.append((n, "value", (n.key, PROPS, "Get", "(ss)", A + "Value", "CurrentValue")))
        if not n.name and n.role not in PLAIN:
            more.append((n, "labels", (n.key, a, "GetRelationSet", None)))
    labels = []
    for (n, what, _), answer in zip(more, bus.many([m[2] for m in more], end)):
        if isinstance(answer, Fail):
            continue
        if what == "labels":
            labels += [(n, tuple(k)) for kind, keys in answer[0] if kind == LABELLED_BY for k in keys]
        else:
            setattr(n, "view" if what == "extents" else what, answer[0])
    names = bus.many([(k, PROPS, "Get", "(ss)", a, "Name") for _, k in labels], end)
    texts = bus.many([(k, A + "Text", "GetText", "(ii)", 0, -1) for _, k in labels], end)   # GTK4 menu items: here only
    for (n, _), name, text in zip(labels, names, texts):
        n.name = " ".join([n.name, *(str(_get(name, "") or _get(text, "")).split())]).strip()
    return children


def apps(bus, end):
    """[Node] of the programs on the accessibility bus."""
    keys = [tuple(k) for k in bus.one(end, REGISTRY, A + "Accessible", "GetChildren", None)]
    names = bus.many([(k, PROPS, "Get", "(ss)", A + "Accessible", "Name") for k in keys], end)
    daemon = ("org.freedesktop.DBus", "/org/freedesktop/DBus")
    pids = bus.many([(daemon, daemon[0], "GetConnectionUnixProcessID", "(s)", k[0]) for k in keys], end)
    out = []
    for key, name, pid in zip(keys, names, pids):
        n = Node(key, "")
        n.name = n.app = str(_get(name, "")) or f"pid {_get(pid, 0)}"
        n.pid, n.role = _get(pid, 0), "application"
        out.append(n)
    return out


def chosen(all_apps, wanted):
    """The programs whose name contains `wanted`, or whose process id it is; without it all but the shell itself."""
    if not wanted:
        return [a for a in all_apps if a.name != "gnome-shell"]
    want = wanted.casefold()
    return [a for a in all_apps if want in a.name.casefold() or want == str(a.pid)]


def walk(bus, roots, end, hidden=False):
    """Read the trees below `roots`, level by level. Returns (nodes not in view, True when it was all read).
    What is not in view is not descended into, unless `hidden`."""
    level, off, read = list(roots), 0, len(roots)
    first = bus.many([(n.key, A + "Accessible", "GetChildren", None) for n in level], end)
    todo = [Node(tuple(k), n.app, n) for n, kids in zip(level, first) for k in _get(kids, [])]
    while todo:
        if read >= MAX_READ or time.monotonic() > end:
            return off, False
        now, todo = todo[:MAX_READ - read], todo[MAX_READ - read:]
        read += len(now)
        below = []
        for n, kids in zip(now, _read(bus, now, end)):
            around = n.parent.view
            n.visible = n.parent.visible and "showing" in n.states
            if n.view and around and n.role not in SURFACES:
                seen = _clip(n.view, around)
                if n.view[2] > 0 and n.view[3] > 0:
                    n.visible = n.visible and seen[2] > 0 and seen[3] > 0
                    n.view = seen
                else:
                    n.view = around        # without a size of its own it says nothing about its children
            elif not n.view:
                n.view = around
            n.parent.children.append(n)
            if not n.visible:
                off += 1
            if n.visible or hidden:
                below += [Node(tuple(k), n.app, n) for k in kids]
        todo = below + todo
    return off, True
