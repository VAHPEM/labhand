"""A small customer book in GTK4 that writes down what was done in it: the truth the workflow tests compare with.

  python3 flow_app.py RECORD.json
RECORD.json.how, when it is there, holds words that change it: missing, renamed, doubled, late, slow, reordered, wide,
alone (only the row of Ann is left; with `right`, that of Bob).
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

PATH = sys.argv[1]
HOW = open(PATH + ".how").read().split() if os.path.exists(PATH + ".how") else []
record = {"customer": "", "note": "", "secret": "", "agree": False, "saved": [], "deleted": [], "wrong": 0}


def write():
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(record, f)
    os.replace(PATH + ".tmp", PATH)


def put(key, value):
    record[key] = value
    write()


def add(key, value):
    put(key, record[key] + value)


def activate(app):
    if "slow" in HOW:
        GLib.usleep(2 * 10**6)
    win = Gtk.ApplicationWindow(application=app, title="Customers", default_width=600, default_height=560)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    win.set_child(box)

    def button(label, do, into=box):
        b = Gtk.Button(label=label)
        b.connect("clicked", lambda _: do())
        into.append(b)
        return b

    def entry(label, key, **more):
        e = Gtk.Entry(**more)
        e.update_property([Gtk.AccessibleProperty.LABEL], [label])
        e.connect("changed", lambda e: put(key, e.get_text()))
        box.append(e)

    done = Gtk.Label(label="nothing saved")
    entry("Customer", "customer")
    entry("Note", "note")
    entry("Code word", "secret", visibility=False)
    check = Gtk.CheckButton(label="Agree")
    check.connect("toggled", lambda b: put("agree", b.get_active()))
    box.append(check)
    button("Discard", lambda: add("wrong", 1))

    def save():
        if "slow" in HOW:
            GLib.usleep(10**6)
        add("saved", [[record["customer"], record["note"], record["agree"]]])
        done.set_label(f"saved {record['customer']}")

    def save_button():
        button("Keep it" if "renamed" in HOW else "Save", save)
        if "doubled" in HOW:
            button("Save", lambda: add("wrong", 1))
        return False
    if "late" in HOW:
        GLib.timeout_add(2500, save_button)
    elif "missing" not in HOW:
        save_button()
    box.append(done)
    names = ["Row Ann", "Row Bob", "Row Cid"]
    if "alone" in HOW:                     # one row is left; the name of Bob stands elsewhere in the window too
        last = Gtk.Box(spacing=8)
        for text in "Last viewed", "Row Bob":
            last.append(Gtk.Label(label=text))
        box.append(last)
        names = names[1:2] if "right" in HOW else names[:1]
    for name in names[1:] + names[:1] if "reordered" in HOW else names:
        row = Gtk.Box(spacing=8)
        row.append(Gtk.Label(label=name))
        button("Delete", lambda name=name: add("deleted", [name]), row)
        box.append(row)
    button("Second window", lambda: Gtk.Window(title="More", application=app, default_width=300,
                                               default_height=200, child=Gtk.Label(label="more")).present())
    write()
    win.present()
    if "wide" in HOW:
        win.set_default_size(700, 600)


app = Gtk.Application(application_id="org.labhand.TestFlow", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
