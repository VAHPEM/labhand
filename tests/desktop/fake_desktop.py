"""Plays the shell and the accessibility bus of a desktop that a hidden session cannot show: a polkit dialog, the lock
screen, several monitors, a shell that gives no pointer, a slow accessibility bus, a window that nobody can identify.

  python3 fake_desktop.py STATE.json LOG.jsonl       (on a bus of the test's own, from the environment)

STATE is read anew for every question; LOG gets every input and every change of text. `after`: {"inputs": n, ...} is
laid over the state once n inputs have come.
"""
import json
import os
import sys

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

STATE, LOG = sys.argv[1:3]
ADDRESS = os.environ["DBUS_SESSION_BUS_ADDRESS"]
A, ROOT, RD, SC = "org.a11y.atspi.", "/org/a11y/atspi/accessible/root", "org.gnome.Mutter.RemoteDesktop", \
    "org.gnome.Mutter.ScreenCast"
SHOWING, ACTIVE, FOCUSED, EDITABLE, MODAL = 1 << 25 | 1 << 30 | 1 << 8, 1 << 1, 1 << 12, 1 << 7, 1 << 16
count, text, last = 0, "", 0


def state():
    with open(STATE) as f:
        now = json.load(f)
    after = now.get("after", {})
    return {**now, **after} if after and count >= after["inputs"] else now


def log(*what):
    with open(LOG, "a") as f:
        f.write(json.dumps(what) + "\n")


def connect():
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    return Gio.DBusConnection.new_for_address_sync(ADDRESS, flags, None, None)


def serve(con, path, interface, methods, properties=None):
    """methods: {name: (types in, types out, function)}; a function returns the values, None for an error, or
    ("later", ms, values)."""
    def args(types, way):
        return "".join(f'<arg type="{t}" direction="{way}"/>' for t in types)
    xml = "".join(f'<method name="{n}">{args(i, "in")}{args(o, "out")}</method>' for n, (i, o, _) in methods.items())
    xml += "".join(f'<property name="{n}" type="{t}" access="read"/>' for n, (t, _) in (properties or {}).items())
    info = Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{interface}">{xml}</interface></node>').interfaces[0]

    def called(_con, _sender, _path, _interface, name, body, invocation):
        out = methods[name][2](*body.unpack())
        types = "(" + "".join(methods[name][1]) + ")"
        if out is None:
            invocation.return_dbus_error("org.fake.No", "the shell says no")
        elif out[:1] == ("later",):
            if out[1] is not None:
                GLib.timeout_add(out[1], lambda: invocation.return_value(GLib.Variant(types, out[2])) and False)
        else:
            invocation.return_value(GLib.Variant(types, out))
    con.register_object(path, info, called, lambda _c, _s, _p, _i, name: GLib.Variant(*(
        properties[name][0], properties[name][1]())), None)


def shell(con):
    here = "/org/gnome/Mutter/RemoteDesktop"

    def sent(*what):
        global count, last
        count, last = count + 1, GLib.get_monotonic_time()
        log(*what)
        return ()
    ok = ([], [], lambda *a: ())
    serve(con, here, RD, {"CreateSession": ([], ["o"], lambda: None if state().get("fails") == "create"
                                            else (here + "/s1",))})
    serve(con, here + "/s1", RD + ".Session", {
        "Start": ([], [], lambda: None if state().get("fails") == "start" else ()), "Stop": ok,
        "NotifyKeyboardKeysym": (["u", "b"], [], lambda k, d: sent("key", k, d)),
        "NotifyPointerButton": (["i", "b"], [], lambda b, d: sent("button", b, d)),
        "NotifyPointerMotionAbsolute": (["s", "d", "d"], [], lambda *a: sent("move", *a[1:])),
        "NotifyPointerAxisDiscrete": (["u", "i"], [], lambda *a: sent("scroll", *a)),
        "EnableClipboard": (["a{sv}"], [], lambda o: ()), "SetSelection": (["a{sv}"], [], lambda o: ())},
        {"SessionId": ("s", lambda: "one")})
    serve(con, "/org/gnome/Mutter/ScreenCast", SC, {"CreateSession": (["a{sv}"], ["o"], lambda o: (
        "/org/gnome/Mutter/ScreenCast/c1",))})
    serve(con, "/org/gnome/Mutter/ScreenCast/c1", SC + ".Session", {"RecordMonitor": (["s", "a{sv}"], ["o"], lambda *a: (
        "/org/gnome/Mutter/ScreenCast/c1/s1",)), "Stop": ok})
    serve(con, "/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor", {"GetIdletime": (
        [], ["t"], lambda: ((GLib.get_monotonic_time() - last) // 1000,))})
    serve(con, "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", {"GetActive": ([], ["b"], lambda: (
        state().get("locked", False),))})

    def monitors():
        n = state().get("monitors", 1)
        there = [((f"V-{i}", "a", "b", "c"), [("m", 1280, 800, 60.0, 1.0, [1.0], {
            "is-current": GLib.Variant("b", True)})], {}) for i in range(n)]
        logical = [(1280 * i, 0, state().get("scale", 1.0), 0, i == 0, [(f"V-{i}", "a", "b", "c")], {}) for i in range(n)]
        return 1, there, logical, {}
    serve(con, "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig", {"GetCurrentState": (
        [], ["u", "a((ssss)a(siiddada{sv})a{sv})", "a(iiduba(ssss)a{sv})", "a{sv}"], monitors)})
    serve(con, "/org/a11y/bus", "org.a11y.Bus", {"GetAddress": ([], ["s"], lambda: (ADDRESS,))})
    if state().get("extension"):
        def windows():
            now = state()
            return (json.dumps([{"id": "w1", "title": "Notes", "name": "", "pid": now.get("pid", os.getpid()),
                                 "parent": "", "kind": "window", "focused": not now.get("modal"), "minimized": False,
                                 "maximized": False, "fullscreen": False, "frame": [0, 0, 1280, 800],
                                 "buffer": [0, 0, 1280, 800]}]),)

        def told():
            now = state()
            return (json.dumps({"locked": now.get("locked", False), "modal": now.get("modal", False), "overview": False,
                                "halt_key": True, "focus": "" if now.get("modal") or now.get("locked") else "w1"}),)
        serve(con, "/org/labhand/Hidden", "org.labhand.Hidden", {
            "Hello": (["s"], ["b"], lambda k: (True,)), "State": ([], ["s"], told), "Windows": ([], ["s"], windows),
            "At": (["i", "i"], ["s"], lambda x, y: (json.dumps({"window": "w1", "title": "Notes"}),)),
            "Do": (["s", "s", "(iiii)"], ["b"], lambda *a: log("do", *a[:2]) or (True,))})


def node(con, path, role, name, states, children, parent, more=()):
    """An accessible object; `states` and `children` are asked anew every time."""
    serve(con, path, A + "Accessible", {
        "GetRoleName": ([], ["s"], lambda: (role,)), "GetRole": ([], ["u"], lambda: (79 if role == "text box" else 0,)),
        "GetInterfaces": ([], ["as"], lambda: (
            [A + "Accessible", *more],)), "GetState": ([], ["au"], lambda: ([states(), 0],)),
        "GetChildren": ([], ["a(so)"], children), "GetRelationSet": ([], ["a(ua(so))"], lambda: ([],))},
        {"Name": ("s", lambda: name), "Parent": ("(so)", lambda: parent)})


def programs(registry, editor, desktop):
    me, its = editor.get_unique_name(), desktop.get_unique_name()

    def roots():
        out, slow = ([(me, ROOT), (its, ROOT)],), state().get("slow", 0)
        return ("later", slow, out) if slow or slow is None else out
    node(registry, ROOT, "desktop frame", "main", lambda: SHOWING, roots, ("", "/"))
    front = lambda: 0 if state().get("modal") or state().get("locked") else ACTIVE     # noqa: E731
    node(editor, ROOT, "application", "editor", lambda: SHOWING, lambda: ([(me, "/w")],), ("", "/"))
    node(editor, "/w", "frame", "Notes", lambda: SHOWING | front(), lambda: ([(me, "/w/f")],), (me, ROOT))
    node(editor, "/w/f", "text box", "Field", lambda: SHOWING | EDITABLE | (FOCUSED if front() else 0), lambda: ([],),
         (me, "/w"), (A + "Text", A + "EditableText"))

    def put(new):
        global text
        text = new
        log("text", new)
        return (True,)
    serve(editor, "/w/f", A + "Text", {
        "GetText": (["i", "i"], ["s"], lambda a, b: (text[a:None if b < 0 else b],)),
        "GetNSelections": ([], ["i"], lambda: (0,)), "GetSelection": (["i"], ["i", "i"], lambda n: (0, 0)),
        "SetCaretOffset": (["i"], ["b"], lambda n: (True,))}, {
        "CaretOffset": ("i", lambda: len(text)), "CharacterCount": ("i", lambda: len(text))})
    serve(editor, "/w/f", A + "EditableText", {
        "InsertText": (["i", "s", "i"], ["b"], lambda at, s, n: put(text[:at] + s + text[at:])),
        "SetTextContents": (["s"], ["b"], put), "DeleteText": (["i", "i"], ["b"], lambda a, b: put(text[:a] + text[b:]))})
    node(desktop, ROOT, "application", "gnome-shell", lambda: SHOWING, lambda: ([(its, "/s")],), ("", "/"))
    node(desktop, "/s", "window", "Main stage", lambda: SHOWING, lambda: ([(its, "/s/p")],), (its, ROOT))
    node(desktop, "/s/p", "panel", "", lambda: SHOWING, lambda: ([(its, "/s/p/d")] if state().get("modal") else [],),
         (its, "/s"))
    node(desktop, "/s/p/d", "dialog", "Authentication Required", lambda: SHOWING | MODAL, lambda: ([],), (its, "/s/p"))


main_con, registry, editor_con, desktop_con = connect(), connect(), connect(), connect()      # one that nobody holds closes
shell(main_con)
programs(registry, editor_con, desktop_con)
DAEMON = "org.freedesktop.DBus"
for con, names in ((main_con, ("org.gnome.Shell", RD, SC, "org.gnome.Mutter.IdleMonitor", "org.gnome.Mutter.DisplayConfig",
                               "org.gnome.ScreenSaver", "org.a11y.Bus")), (registry, (A + "Registry",))):
    for name in names:
        con.call_sync(DAEMON, "/org/freedesktop/DBus", DAEMON, "RequestName", GLib.Variant("(su)", (name, 4)), None, 0,
                      5000, None)
print("ready", flush=True)
GLib.MainLoop().run()
