"""A GTK4 window with a few nodes of each kind, that writes down what each did and where it is.

  python3 press_app.py STATE.json [few]

With "few" there are two buttons and an expander only, whose title is lit under the pointer.

STATE.json is {"acts": [names, in order], "places": {name: [x, y, w, h] in the window}, "drops", "held", "focus"}.
The button "stall" stops the program when it is pressed, and "die" ends it.
"""
import json
import os
import signal
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

PATH = sys.argv[1]
state = {"acts": [], "places": {}, "drops": 0, "held": False, "focus": ""}
nodes = {}


def save():
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(PATH + ".tmp", PATH)


def act(name):
    state["acts"].append(name)
    save()


def made(kind, i):
    name = f"{kind} {i}"
    if kind == "link":
        w = Gtk.LinkButton(uri="about:blank", label=name)
        w.connect("activate-link", lambda _: act(name) or True)
    elif kind == "toggle":
        w = Gtk.ToggleButton(label=name)
        w.connect("toggled", lambda _: act(name))
    elif kind == "check":
        w = Gtk.CheckButton(label=name)
        w.connect("toggled", lambda _: act(name))
    elif kind == "switch":
        w = Gtk.Switch(halign=Gtk.Align.START, valign=Gtk.Align.START)
        w.update_property([Gtk.AccessibleProperty.LABEL], [name])
        w.connect("notify::active", lambda *_: act(name))
    elif kind == "expander":
        w = Gtk.Expander(label=name, halign=Gtk.Align.START, child=Gtk.Label(label="inside"))
        w.connect("notify::expanded", lambda *_: act(name))
    elif kind == "entry":
        w = Gtk.Entry()
        w.update_property([Gtk.AccessibleProperty.LABEL], [name])
    else:
        w = Gtk.Button(label=name)
        w.connect("clicked", lambda _: act(name))
        if kind == "untold":
            w = Gtk.Button(label=name, accessible_role=Gtk.AccessibleRole.PRESENTATION)
            w.connect("clicked", lambda _: act(name))
        elif kind == "dragged":
            source = Gtk.DragSource(content=Gdk.ContentProvider.new_for_value("dragged"))
            w.add_controller(source)
    nodes[name] = w
    return w


def on_press(name, do):
    press = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    press.connect("pressed", lambda *_: do())
    nodes[name].add_controller(press)


def activate(app):
    css = Gtk.CssProvider()
    css.load_from_string(".pad { padding: 70px; } .few { padding: 24px; } .few title:hover { background: #7ab; }")
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, 600)
    win = Gtk.ApplicationWindow(application=app, title="press", default_width=700, default_height=560)
    grid = Gtk.Grid(row_spacing=8, column_spacing=8, css_classes=["pad"])
    for r, kind in enumerate(("button", "toggle", "link", "check", "switch", "entry", "untold", "dragged")):
        for c in range(3):
            grid.attach(made(kind, c), c, r, 1, 1)
    for c, name in enumerate(("stall", "die")):
        nodes[name] = Gtk.Button(label=name)
        nodes[name].connect("clicked", lambda _, name=name: act(name))
        grid.attach(nodes[name], c, 8, 1, 1)
    grid.attach(made("expander", 0), 2, 8, 1, 1)
    rows = Gtk.ListBox(valign=Gtk.Align.START)
    for i in range(3):
        nodes[f"row {i}"] = Gtk.ListBoxRow(child=Gtk.Label(label=f"row {i}"))
        nodes[f"row {i}"].update_property([Gtk.AccessibleProperty.LABEL], [f"row {i}"])
        rows.append(nodes[f"row {i}"])
    rows.connect("row-activated", lambda _, row: act(f"row {row.get_index()}"))
    grid.attach(rows, 3, 0, 1, 4)
    on_press("stall", lambda: os.kill(os.getpid(), signal.SIGSTOP))
    on_press("die", lambda: os._exit(0))
    drop = Gtk.DropTarget.new(str, Gdk.DragAction.COPY)

    def dropped(*_):
        state["drops"] += 1
        save()
        return True
    drop.connect("drop", dropped)
    win.add_controller(drop)
    book = Gtk.Notebook()
    for i in range(2):
        nodes[f"tab {i}"] = Gtk.Label(label=f"tab {i}")
        book.append_page(Gtk.Label(label=f"page {i}"), nodes[f"tab {i}"])
    grid.attach(book, 3, 5, 1, 4)
    if sys.argv[2:] == ["few"]:
        nodes.clear()
        win.set_child(box := Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=["few"]))
        for kind, i in (("button", 0), ("button", 1), ("expander", 0)):
            made(kind, i).set_halign(Gtk.Align.START)
            box.append(nodes[f"{kind} {i}"])
    else:
        win.set_child(grid)
        book.connect("switch-page", lambda _, page, i: act(f"tab {i}"))

    def look():
        places = {}
        for name, w in nodes.items():
            ok, box = (w.get_label_widget() if isinstance(w, Gtk.Expander) else w).compute_bounds(win)
            places[name] = [box.get_x(), box.get_y(), box.get_width(), box.get_height()] if ok else None
        held = bool(win.get_display().get_default_seat().get_pointer().get_modifier_state()
                    & Gdk.ModifierType.BUTTON1_MASK)
        focus = next((name for name, w in nodes.items() if w.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN), "")
        if [places, held, focus] != [state["places"], state["held"], state["focus"]]:
            state.update(places=places, held=held, focus=focus)
            save()
        return True
    GLib.timeout_add(30, look)
    win.present()


app = Gtk.Application(application_id="org.labhand.TestPress", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
