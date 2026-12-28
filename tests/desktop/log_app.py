"""A GTK4 window that writes down every event with its time: the program's own word.

  python3 log_app.py LOG.jsonl TITLE [password | hidden | pty | bare | button | dialog | away | filled | name=PIN ...]

It has a field with a name. password: one for passwords; hidden: a plain entry that shows dots; bare: no field, and
Ctrl+V is written down; button: a button too; pty: the program holds a pseudo-terminal like every terminal; dialog: F6
opens a modal dialog 0.1 s later; away: 1 s after the start the field is scrolled out of view, and keeps the keyboard;
filled: the field has a text; name=: what a label beside the field calls it.
"""
import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

PATH, TITLE, WHAT = sys.argv[1], sys.argv[2], sys.argv[3:]
log = open(PATH, "a", buffering=1, encoding="utf-8")


def note(what, *more):
    log.write(json.dumps([time.monotonic(), what, *more]) + "\n")


def later(win):
    d = Gtk.Window(title=TITLE + " question", transient_for=win, modal=True, default_width=200)
    d.set_child(Gtk.Button(label="Yes"))
    listen(d, "dialog ")
    d.present()
    note("dialog")


def listen(win, prefix=""):
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

    def pressed(_c, value, _code, mods):
        note(prefix + "key", Gdk.keyval_name(value))
        if value == Gdk.KEY_v and mods & Gdk.ModifierType.CONTROL_MASK and "bare" in WHAT:
            win.get_clipboard().read_text_async(None, lambda c, r: note("pasted", c.read_text_finish(r)))
        if value == Gdk.KEY_F6 and "dialog" in WHAT:
            GLib.timeout_add(100, later, win)
    keys.connect("key-pressed", pressed)
    keys.connect("key-released", lambda _c, value, *_: note(prefix + "up", Gdk.keyval_name(value)))
    win.add_controller(keys)


def activate(app):
    win = Gtk.ApplicationWindow(application=app, title=TITLE, default_width=500, default_height=400)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    if "away" in WHAT:
        scroll = Gtk.ScrolledWindow(child=box)
        win.set_child(scroll)
        GLib.timeout_add(1000, lambda: scroll.get_vadjustment().set_value(700) or note("away"))
    else:
        win.set_child(box)
    if "bare" not in WHAT:
        entry = Gtk.PasswordEntry() if "password" in WHAT else Gtk.Entry(visibility="hidden" not in WHAT)
        if "password" not in WHAT and "hidden" not in WHAT:
            entry.update_property([Gtk.AccessibleProperty.LABEL], ["Field"])
        for name in (w[5:] for w in WHAT if w.startswith("name=")):
            label = Gtk.Label(label=name)
            entry.reset_property(Gtk.AccessibleProperty.LABEL)
            entry.update_relation([Gtk.AccessibleRelation.LABELLED_BY], [Gtk.AccessibleList.new_from_list([label])])
            box.append(label)
        if "filled" in WHAT:
            entry.set_text("hunter2")
        entry.connect("changed", lambda e: note("text", e.get_text()))
        box.append(entry)
    if "button" in WHAT:
        button = Gtk.Button(label="Count")
        button.connect("clicked", lambda _: note("clicked"))
        box.append(button)
    for i in range(60 if "away" in WHAT else 0):
        box.append(Gtk.Label(label=f"line {i}"))
    area = Gtk.Box(vexpand=True)
    press = Gtk.GestureClick(button=0)
    press.connect("pressed", lambda g, n, x, y: note("press", g.get_current_button(), n))
    press.connect("released", lambda g, *_: note("release"))
    press.connect("cancel", lambda *_: note("release"))
    drag = Gtk.GestureDrag()
    drag.connect("drag-update", lambda g, dx, dy: note("drag", dx, dy))
    wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
    wheel.connect("scroll", lambda *_: note("scroll") or True)
    for one in (press, drag, wheel):
        area.add_controller(one)
    box.append(area)
    listen(win)
    win.connect("notify::is-active", lambda w, _: note("active", w.is_active()))
    win.present()
    if "bare" not in WHAT:
        entry.grab_focus()
    note("open")


if "pty" in WHAT:
    PTY = os.openpty()
app = Gtk.Application(application_id="org.labhand.TestLog", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
