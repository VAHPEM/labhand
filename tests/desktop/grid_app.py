"""A GTK4 window that shows one layout after the other, and writes down which button was clicked.

  python3 grid_app.py STATE.json ORDERS.json

ORDERS.json is {"number", "way": row or column, "count", "size": [w, h], "gap", "pads": [[top, right, bottom, left],
...] from the outside in, "fill": the buttons' parent takes all room, "off": the number of a button that is insensitive,
"field": a text field stands before them, "scroll": they are in a scrolled part of the window, "more": [pad, count] of a
second group of such buttons behind them, named C0..., "sizes": {number: [w, h]} of buttons with another size, "layer":
[x, y, w, h] of something drawn over all this, "untold": the layer is kept from the accessibility tree,
"dull": numbers of buttons that do not light up, "ghosts": of buttons that are kept from the accessibility tree,
"glows": {number: pixels} of buttons that get a shadow of this width when they are lit, "win": [w, h] of the
window, "root": the boxes instead of all of those above, {"way", "gap", "pad", "kids": [number of a button or a box]}}.
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

PATH, ORDERS = sys.argv[1:3]
state = {"number": 0, "hits": []}


def save():
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(PATH + ".tmp", PATH)


def hit(name):
    state["hits"].append(name)
    save()


def build(win, css, o):
    pads = [*o["pads"], o.get("more", [[0] * 4])[0]]
    rules = ["button.s { min-width: 0; min-height: 0; padding: 0; margin: 0; }",
             "button.dull, button.dull:hover { background: #ccc; box-shadow: none; }",
             ".layer { background: #234; color: #fff; }"]
    rules += [f".p{i} {{ padding: {t}px {r}px {b}px {l}px; }}" for i, (t, r, b, l) in enumerate(pads)]
    rules += [f"button.g{i}:hover {{ box-shadow: 0 0 0 {n}px #f80; background: #f80; }}"
              for i, n in o.get("glows", {}).items()]
    ways, made = {"row": Gtk.Orientation.HORIZONTAL, "column": Gtk.Orientation.VERTICAL}, []
    way = ways[o["way"]]
    top = box = Gtk.Box(orientation=way)
    for i in range(len(o["pads"])):
        last = i == len(o["pads"]) - 1
        inner = Gtk.Box(orientation=way, spacing=o["gap"] if last else 0, css_classes=[f"p{i}"],
                        hexpand=o.get("fill", False), vexpand=o.get("fill", False))
        box.append(inner)
        box = inner
    if o.get("field"):
        box.append(Gtk.Entry())
    more, others = o.get("more", [[0, 0, 0, 0], 0])
    second = Gtk.Box(orientation=way, css_classes=[f"p{len(o['pads'])}"])
    if others:
        top.append(second)
    for name, box in [(f"B{i}", box) for i in range(o["count"])] + [(f"C{i}", second) for i in range(others)]:
        width, height = o.get("sizes", {}).get(name[1:], o["size"])
        role = Gtk.AccessibleRole.PRESENTATION if int(name[1:]) in o.get("ghosts", []) else Gtk.AccessibleRole.BUTTON
        b = Gtk.Button(label=name, css_classes=["s", "dull"] if int(name[1:]) in o.get("dull", []) else ["s"],
                       width_request=width, height_request=height, accessible_role=role,
                       halign=Gtk.Align.START, valign=Gtk.Align.START)
        b.connect("clicked", lambda _, name=name: hit(name))
        b.set_sensitive(name != f"B{o.get('off')}")
        if name[1:] in o.get("glows", {}):
            b.add_css_class("g" + name[1:])
        box.append(b)
        made.append(b)

    def boxed(part):
        pad = "padding: {}px {}px {}px {}px;".format(*part.get("pad", [0] * 4))
        rules.append(f".r{len(rules)} {{ {pad} }}")
        out = Gtk.Box(orientation=ways[part["way"]], spacing=part.get("gap", 0), css_classes=[f"r{len(rules) - 1}"])
        for kid in part["kids"]:
            if isinstance(kid, int):
                made[kid].unparent()
            out.append(made[kid] if isinstance(kid, int) else boxed(kid))
        return out
    if o.get("root"):
        top = boxed(o["root"])
    css.load_from_string("\n".join(rules))
    win.set_default_size(*o.get("win", [640, 480]))
    top = Gtk.ScrolledWindow(child=top) if o.get("scroll") else top
    if o.get("layer"):
        x, y, width, height = o["layer"]
        role = Gtk.AccessibleRole.PRESENTATION if o.get("untold") else Gtk.AccessibleRole.LABEL
        over = Gtk.Overlay(child=top)
        over.add_overlay(Gtk.Label(label="Saved", css_classes=["layer"], halign=Gtk.Align.START, accessible_role=role,
                                   valign=Gtk.Align.START, margin_start=x, margin_top=y, width_request=width,
                                   height_request=height))
        top = over
    win.set_child(top)


def drawn(win):
    state["top"] = win.get_height() - win.get_child().get_height()     # the window's own bar
    save()


def activate(app):
    css = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, 600)
    win = Gtk.ApplicationWindow(application=app, title="grid", default_width=640, default_height=480)

    def look():
        try:
            with open(ORDERS, encoding="utf-8") as f:
                o = json.load(f)
        except (OSError, ValueError):
            return True
        if o["number"] != state["number"]:
            build(win, css, o)
            state.update(number=o["number"], hits=[])
            GLib.timeout_add(60, lambda: drawn(win))
        return True
    GLib.timeout_add(20, look)
    save()
    win.present()


app = Gtk.Application(application_id="org.labhand.TestGrid", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
