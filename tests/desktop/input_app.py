"""A GTK4 window that records every input it gets: the program's own word, which the tests compare with.

  python3 input_app.py STATE.json TITLE [NUMBER OF WINDOWS]

Some of it is hard to hit on purpose: small buttons in nested padding, a popover, a dialog, a cover inside the window, a
canvas without a node, several windows that look the same (what the second one gets is written as `name#1`).
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, Gtk  # noqa: E402

PATH, TITLE = sys.argv[1:3]
WINDOWS = int((sys.argv[3:] or [1])[0])
CSS = """.pad { padding: 11px 13px; border: 2px solid gray; }
button.small { min-height: 0; min-width: 0; padding: 1px 4px; }
.canvas { background: #1a1acc; }
.canvas.hit { background: #e61a1a; }"""
state = {"hits": {}, "presses": [], "drags": [], "scroll": [0, 0], "keys": [], "down": [], "text": "",
         "held": False, "closed": 0, "size": [], "maximized": False, "active": False}


def save(**now):
    state.update(now)
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(PATH + ".tmp", PATH)


def hit(name, widget=None):
    number = getattr(widget and widget.get_root(), "number", 0)
    name = f"{name}#{number}" if number else name
    state["hits"][name] = state["hits"].get(name, 0) + 1
    save()


def button(label, box, *classes):
    b = Gtk.Button(label=label, css_classes=[*classes])
    b.connect("clicked", lambda _: hit(label, b))
    box.append(b)
    return b


def padded(box, prefix):
    """Small buttons side by side and below each other, three paddings deep."""
    for _ in range(3):
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["pad"])
        box.append(inner)
        box = inner
    for r in range(3):
        row = Gtk.Box()
        box.append(row)
        for c in range(4):
            button(f"{prefix}{r}{c}", row, "small")


def canvas(box):
    area = Gtk.Box(height_request=120, css_classes=["canvas"], accessible_role=Gtk.AccessibleRole.PRESENTATION)
    press = Gtk.GestureClick(button=0)

    def down(g, n, x, y):
        state["presses"].append([g.get_current_button(), n, round(x), round(y),
                                 int(g.get_current_event_state() & Gtk.accelerator_get_default_mod_mask())])
        area.set_css_classes(["canvas", "hit"])
        save(held=True)
    press.connect("pressed", down)
    press.connect("released", lambda *_: save(held=False))
    press.connect("cancel", lambda *_: save(held=False))
    drag = Gtk.GestureDrag()
    drag.connect("drag-end", lambda g, dx, dy: (state["drags"].append(
        [round(v) for v in (*g.get_start_point()[1:], dx, dy)]), save()))
    wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
    wheel.connect("scroll", lambda _c, dx, dy: save(scroll=[state["scroll"][0] + dx, state["scroll"][1] + dy]) or True)
    for controller in (press, drag, wheel):
        area.add_controller(controller)
    box.append(area)


def dialog(parent):
    d = Gtk.Window(title=TITLE + " dialog", transient_for=parent, modal=True, default_width=260)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["pad"])
    d.set_child(box)
    padded(box, "dialog ")
    button("Close it", box).connect("clicked", lambda _: d.close())
    d.present()


def veil(over):
    b = Gtk.Button(label="Veil")
    b.connect("clicked", lambda _: (hit("Veil"), over.remove_overlay(b)))
    over.add_overlay(b)


def activate(app):
    for number in range(WINDOWS):
        window(app, number)


def window(app, number):
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, 600)
    win = Gtk.ApplicationWindow(application=app, title=TITLE, default_width=520, default_height=560)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    win.number = number
    win.connect("close-request", lambda _: save(closed=state["closed"] + 1))

    def told(*_):
        save(size=list(win.get_default_size()), maximized=win.is_maximized(), active=win.is_active())
    for name in ("default-width", "default-height", "maximized", "is-active"):
        win.connect("notify::" + name, told)
    over = Gtk.Overlay(child=box)
    win.set_child(over)
    top = Gtk.Box()
    box.append(top)
    button("Dialog", top).connect("clicked", lambda _: dialog(win))
    inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    padded(inside, "pop ")
    top.append(Gtk.MenuButton(label="Menu", popover=Gtk.Popover(child=inside)))
    button("Cover", top).connect("clicked", lambda _: veil(over))
    agree = Gtk.CheckButton(label="Agree")             # GTK4 gives it no accessibility action
    agree.connect("toggled", lambda b: hit("Agree"))
    top.append(agree)
    entry = Gtk.Entry()
    entry.update_property([Gtk.AccessibleProperty.LABEL], ["Field"])
    entry.connect("changed", lambda e: save(text=e.get_text()))
    box.append(entry)
    padded(box, "in ")
    canvas(box)
    rows = Gtk.ListBox()
    for i in range(60):
        rows.append(Gtk.Label(label=f"Row {i}"))
    box.append(Gtk.ScrolledWindow(child=rows, vexpand=True))
    typed = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

    def pressed(_c, value, _code, mods):
        name = Gtk.accelerator_name(value, mods & Gtk.accelerator_get_default_mod_mask())
        state["keys"].append(name)
        state["down"].append(Gdk.keyval_name(value))
        save()

    def released(_c, value, _code, _mods):
        name = Gdk.keyval_name(value)
        state["down"] = [k for k in state["down"] if k.casefold() != name.casefold()]
        save()
    typed.connect("key-pressed", pressed)
    typed.connect("key-released", released)
    win.add_controller(typed)
    save()
    win.present()


app = Gtk.Application(application_id="org.labhand.TestInput", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
