"""A GTK4 window that is one picture without a node for its texts, and writes down where it was pressed.

  python3 draw_app.py STATE.json ORDERS.json [TITLE]

ORDERS.json is {"number", "texts": [{"text", "x", "y", "size", "font", "back": colour or null, "ink"}, ...], "page"}. It
is read again when it changes. STATE.json is {"number": drawn, "hits": [text or null, ...], "boxes": {text: [x, y, w,
h]}}, places in the window. A press on a text changes nothing in the picture.
With "blink": seconds, a square changes its colour that often, and "frames" counts how often it was drawn.
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk, Pango  # noqa: E402

PATH, ORDERS = sys.argv[1:3]
TITLE = (sys.argv[3:] or ["drawn"])[0]
state = {"number": 0, "hits": [], "boxes": {}, "frames": 0, "size": []}
order = {"number": 0, "texts": []}
PAD = 6


def save():
    with open(PATH + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(PATH + ".tmp", PATH)


def colour(name):
    c = Gdk.RGBA()
    c.parse(name)
    return c


def filled(snapshot, name, *box):
    snapshot.append_color(colour(name), Graphene.Rect().init(*box))


class Drawn(Gtk.Widget):
    """Draws without cairo, whose binding a system may lack."""

    def do_snapshot(self, snapshot):
        width, height, boxes = self.get_width(), self.get_height(), {}
        filled(snapshot, order.get("page", "#ffffff"), 0, 0, width, height)
        for t in order["texts"]:
            layout = self.create_pango_layout(t["text"])
            layout.set_font_description(Pango.FontDescription(f"{t.get('font', 'DejaVu Sans')} {t['size']}px"))
            wide, high = layout.get_pixel_size()
            box = [t["x"], t["y"], wide + 2 * PAD, high + 2 * PAD]
            if t.get("back"):
                filled(snapshot, t["back"], *box)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(t["x"] + PAD, t["y"] + PAD))
            snapshot.append_layout(layout, colour(t.get("ink", "#222222")))
            snapshot.restore()
            boxes[t["text"]] = box
        if order.get("blink"):
            filled(snapshot, "#d01010" if state["frames"] % 2 else "#1010d0", width - 130, height - 130, 120, 120)
        state["frames"] += 1
        state.update(number=order["number"], boxes=boxes, size=[width, height])
        save()


def look(area):
    try:
        with open(ORDERS, encoding="utf-8") as f:
            new = json.load(f)
    except (OSError, ValueError):
        return True
    if new["number"] != order["number"]:
        order.clear()
        order.update(new)
        state["hits"] = []
        area.queue_draw()
        if new.get("blink"):
            GLib.timeout_add(int(new["blink"] * 1000), lambda: area.queue_draw() or bool(order.get("blink")))
    return True


def pressed(_gesture, _count, x, y):
    state["hits"].append(next((t for t, (a, b, w, h) in state["boxes"].items() if a <= x < a + w and b <= y < b + h),
                              None))
    save()


def activate(app):
    win = Gtk.ApplicationWindow(application=app, title=TITLE, default_width=700, default_height=520)
    area = Drawn(accessible_role=Gtk.AccessibleRole.PRESENTATION)
    press = Gtk.GestureClick()
    press.connect("pressed", pressed)
    area.add_controller(press)
    win.set_child(area)
    GLib.timeout_add(20, look, area)
    win.present()


app = Gtk.Application(application_id="org.labhand.TestDrawn", flags=Gio.ApplicationFlags.NON_UNIQUE)
app.connect("activate", activate)
app.run([])
