"""A GTK4 window that writes what it received to a JSON file: the truth the tests compare with.

  python3 form_app.py STATE.json TITLE
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

PATH, TITLE = sys.argv[1:3]
state = {"clicks": 0, "text": "", "secret": "", "held": False}


def save(**now):
    state.update(now)
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(PATH + ".tmp", PATH)


def activate(app):
    win = Gtk.ApplicationWindow(application=app, title=TITLE, default_width=500, default_height=500)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    win.set_child(box)

    def button(label, do):
        b = Gtk.Button(label=label)
        b.connect("clicked", lambda _: do())
        box.append(b)
        return b

    def entry(widget, label, key):
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
        widget.connect("changed", lambda e: save(**{key: e.get_text()}))
        box.append(widget)

    pressed = button("Press me", lambda: save(clicks=state["clicks"] + 1))
    button("Remove it", lambda: box.remove(pressed))
    button("Hang", lambda: GLib.usleep(600 * 10**6))
    button("Quit", lambda: os._exit(3))
    button("Off", lambda: None).set_sensitive(False)
    entry(Gtk.Entry(), "Name field", "text")
    entry(Gtk.Entry(visibility=False), "Secret field", "secret")
    fixed = Gtk.Entry(text="fixed", editable=False)
    fixed.update_property([Gtk.AccessibleProperty.LABEL], ["Fixed field"])
    box.append(fixed)
    hold = Gtk.ToggleButton(label="Hold")
    hold.connect("toggled", lambda b: save(held=b.get_active()))
    box.append(hold)
    box.append(Gtk.CheckButton(label="Agree"))         # GTK4 gives it no accessibility action
    rows = Gtk.ListBox()
    for i in range(200):
        rows.append(Gtk.Label(label=f"Row {i}"))
    box.append(Gtk.ScrolledWindow(child=rows, vexpand=True))
    save()
    win.present()


app = Gtk.Application(application_id="org.labhand.TestForm", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
