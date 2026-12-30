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
DAEMON = ("org.freedesktop.DBus", "/org/freedesktop/DBus")
CALL_MS = 3000                             # one call to one program; a loaded machine needs more than a moment
IN_FLIGHT = 100
MAX_READ = 4000                            # nodes looked at in one call
WHOLE_MAX, BATCH = 10000, 250              # the same for the guard of the real screen; so many between two looks at the clock
VIEW_S = 0.3                               # which stops so long before the end: then what is in view can still be read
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
SECRET_NUMBER = 40                         # its number, which GTK4 tells for a field that it names "text box"
# the role of each number, for a toolkit that tells no names (WebKitGTK)
ROLES = (
    "invalid,accelerator label,alert,animation,arrow,calendar,canvas,check box,check menu item,color chooser,"
    "column header,combo box,date editor,desktop icon,desktop frame,dial,dialog,directory pane,drawing area,"
    "file chooser,filler,focus traversable,font chooser,frame,glass pane,html container,icon,image,internal frame,"
    "label,layered pane,list,list item,menu,menu bar,menu item,option pane,page tab,page tab list,panel,"
    "password text,popup menu,progress bar,button,radio button,radio menu item,root pane,row header,scroll bar,"
    "scroll pane,separator,slider,spin button,split pane,status bar,table,table cell,table column header,"
    "table row header,tearoff menu item,terminal,text,toggle button,tool bar,tool tip,tree,tree table,unknown,"
    "viewport,window,extended,header,footer,paragraph,ruler,application,autocomplete,editbar,embedded,entry,chart,"
    "caption,document frame,heading,page,section,redundant object,form,link,input method window,table row,"
    "tree item,document spreadsheet,document presentation,document text,document web,document email,comment,"
    "list box,grouping,image map,notification,info bar,level bar,title bar,block quote,audio,video,definition,"
    "article,landmark,log,marquee,math,rating,timer,static,math fraction,math root,subscript,superscript,"
    "description list,description term,description value,footnote,content deletion,content insertion,mark,"
    "suggestion,push button menu,switch"
).split(",")
WEB = "/org/a11y/webkit/"                  # there the outermost node of a web page lies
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
        self.owners = {}                   # the connection behind a well-known name
        self.web = set()                   # the connections of web pages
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


def toolkit(bus, name, end):
    """(name, version) of the toolkit of a program, as it tells them; a program that does not answer is an error."""
    answers = bus.many([((name, ROOT), PROPS, "Get", "(ss)", A + "Application", p) for p in ("ToolkitName", "Version")],
                       end)
    if bad := next((a for a in answers if isinstance(a, Fail) and a.kind in ("slow", "gone")), None):
        raise bad
    return tuple("" if isinstance(a, Fail) else str(a[0]).strip() for a in answers)


def in_utf16(bus, name, end):
    """Whether a program counts positions and lengths of a text in units of UTF-16, as Qt does. The others count
    characters, and the length of a text to insert in bytes. A character outside the BMP is two such units."""
    return toolkit(bus, name, end)[0].casefold() == "qt"


def characters(text, at, wide):
    """How many characters of `text` lie before the program's position `at`; one that it halves is not counted. A position
    outside the text is its end."""
    if not wide:
        return at if 0 <= at <= len(text) else len(text)
    raw = text.encode("utf-16-le", "surrogatepass")
    return len(raw[:2 * at].decode("utf-16-le", "ignore")) if 0 <= 2 * at <= len(raw) else len(text)


def position(text, count, wide):
    """The program's position behind so many characters of `text`."""
    return len(text[:count].encode("utf-16-le", "surrogatepass")) // 2 if wide else count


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
        self.web = False                   # a part of a WebKitGTK page: its role is mostly told only as a number, GetActions never
        self.secret = False                # its role's number is that of a password field, whatever its role's name
        self.fail = None                   # why nothing could be read of it: the kind of the Fail
        self.untold = False                # its states, interfaces, children or role's number were not told


def _get(answer, default):
    return default if isinstance(answer, Fail) else answer[0]


def role_of(bus, key, end):
    """The role as `_read` tells it."""
    name = bus.one(end, key, A + "Accessible", "GetRoleName", None)
    return name or role_name(bus.one(end, key, A + "Accessible", "GetRole", None))


def role_name(number):
    return ROLES[number] if 0 < number < len(ROLES) else "unknown"


def actions_of(bus, nodes, end):
    """The names of the actions of each node, a Fail where they were not told."""
    action, out = A + "Action", {}
    asked = bus.many([(n.key, PROPS, "Get", "(ss)", action, "NActions") if n.web else (n.key, action, "GetActions", None)
                      for n in nodes], end)
    calls = []
    for n, answer in zip(nodes, asked):
        out[n.key] = answer if isinstance(answer, Fail) else [] if n.web else [str(a[0]) for a in answer[0]]
        calls += [(n, i) for i in range(min(answer[0], 20))] if n.web and not isinstance(answer, Fail) else []
    for (n, _), name in zip(calls, bus.many([(n.key, action, "GetName", "(i)", i) for n, i in calls], end)):
        out[n.key].append(str(_get(name, "")))
    return [out[n.key] for n in nodes]


def _one_name(bus, children, end):
    """The children with the unique name of their connection. A web page is told by a well-known name and its parts by
    the unique one: both are one program."""
    if new := list({k[0] for kids in children for k in kids} - bus.owners.keys()):
        new = [name for name in new if not name.startswith(":")]
        found = bus.many([(DAEMON, DAEMON[0], "GetNameOwner", "(s)", name) for name in new], end)
        bus.owners.update({name: o[0] for name, o in zip(new, found) if not isinstance(o, Fail)})
    out = [[(bus.owners.get(k[0], k[0]), k[1]) for k in kids] for kids in children]
    bus.web |= {k[0] for kids in out for k in kids if k[1].startswith(WEB)}
    return out


def extents(bus, key):
    """The call for the place of a node in its window. A web page tells that as the place on the screen, and as the one
    in the window the place in the page."""
    return key, A + "Component", "GetExtents", "(u)", 0 if key[0] in bus.web else 1


def _read(bus, nodes, end, lean=False):
    """Fill in the nodes; returns the children of each, as keys. `lean`: the place, text, actions and labels only of fields
    and of what has the focus, which is all that the guard of the real screen judges by."""
    a, calls = A + "Accessible", []
    for n in nodes:
        calls += [(n.key, a, "GetRoleName", None), (n.key, PROPS, "Get", "(ss)", a, "Name"),
                  (n.key, a, "GetState", None), (n.key, a, "GetInterfaces", None), (n.key, a, "GetChildren", None)]
    answers = bus.many(calls, end)
    children, more, nameless = [], [], []
    for i, n in enumerate(nodes):
        role, name, states, interfaces, kids = answers[5 * i:5 * i + 5]
        n.fail = role.kind if isinstance(role, Fail) else None
        n.role, n.name = _get(role, ""), " ".join(str(_get(name, "")).split())
        n.states = states_of(_get(states, [0]))
        n.interfaces = [x.rsplit(".", 1)[1] for x in _get(interfaces, [])]
        children.append(_get(kids, []))
        n.web = n.key[0] in bus.web
        n.untold = any(isinstance(answer, Fail) for answer in (states, interfaces, kids))
        if not n.role and not n.fail:
            nameless.append(n)
    for n, number in zip(nameless, bus.many([(n.key, a, "GetRole", None) for n in nameless], end)):
        n.web, n.role = True, role_name(_get(number, 0))
        n.untold = n.untold or isinstance(number, Fail)
    fields = [n for n in nodes if "EditableText" in n.interfaces and not n.web]
    for n, number in zip(fields, bus.many([(n.key, a, "GetRole", None) for n in fields], end)):
        n.secret = _get(number, 0) == SECRET_NUMBER
        n.untold = n.untold or isinstance(number, Fail)
    told = [n for n in nodes if n.states & {"editable", "focused"} or "EditableText" in n.interfaces] if lean else nodes
    acting = [n for n in told if "Action" in n.interfaces and n.role not in PLAIN]
    for n, names in zip(acting, actions_of(bus, acting, end)):
        n.actions = [] if isinstance(names, Fail) else names
    for n in told:
        if "Component" in n.interfaces:
            more.append((n, "extents", extents(bus, n.key)))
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
    for n in nodes:
        if n.web and n.text and not n.text.strip("\ufffc \n"):
            n.text = None                  # it only holds the places of its parts
    names = bus.many([(k, PROPS, "Get", "(ss)", a, "Name") for _, k in labels], end)
    texts = bus.many([(k, A + "Text", "GetText", "(ii)", 0, -1) for _, k in labels], end)   # GTK4 menu items: here only
    for (n, _), name, text in zip(labels, names, texts):
        n.name = " ".join([n.name, *(str(_get(name, "") or _get(text, "")).split())]).strip()
    return _one_name(bus, children, end)


def apps(bus, end):
    """[Node] of the programs on the accessibility bus."""
    keys = [tuple(k) for k in bus.one(end, REGISTRY, A + "Accessible", "GetChildren", None)]
    names = bus.many([(k, PROPS, "Get", "(ss)", A + "Accessible", "Name") for k in keys], end)
    pids = bus.many([(DAEMON, DAEMON[0], "GetConnectionUnixProcessID", "(s)", k[0]) for k in keys], end)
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


def walk(bus, roots, end, hidden=False, lean=False):
    """Read the trees below `roots`, level by level. Returns (nodes not in view, True when it was all read).
    What is not in view is not descended into, unless `hidden`. `lean`, with `hidden` only, reads more nodes and less of
    each: of them it is not told what is in view."""
    level, off, read = list(roots), 0, len(roots)
    most, batch, stop = (WHOLE_MAX, BATCH, end - VIEW_S) if lean else (MAX_READ, MAX_READ, end)
    first = bus.many([(n.key, A + "Accessible", "GetChildren", None) for n in level], end)
    first = _one_name(bus, [_get(kids, []) for kids in first], end)
    todo = [Node(tuple(k), n.app, n) for n, kids in zip(level, first) for k in kids]
    while todo:
        if read >= most or time.monotonic() > stop:
            return off, False
        size = min(batch, most - read)
        now, todo = todo[:size], todo[size:]
        read += len(now)
        below = []
        for n, kids in zip(now, _read(bus, now, end, lean)):
            around = n.parent.view
            # the widget that holds a web page, and the page's outermost box, say nothing of being shown
            n.visible = n.parent.visible and ("showing" in n.states or not n.states or n.web and n.role == "scroll pane")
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
