"""GTK 4 test window. Prints every key, pointer move and press it gets."""
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

presses = 0


def activate(app):
    win = Gtk.ApplicationWindow(application=app, title="Lab GTK 4", default_width=420, default_height=300)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                  margin_start=12, margin_end=12)
    label = Gtk.Label(label="Pressed 0 times")
    button = Gtk.Button(label="Press me")
    entry = Gtk.Entry(placeholder_text="Type here")
    for w in (Gtk.Label(label="Tiếng Việt: Đường phố Hà Nội. 中文 日本語 한국어"), label, button, entry,
              Gtk.CheckButton(label="A check box")):
        box.append(w)

    def pressed(_):
        global presses
        presses += 1
        label.set_text(f"Pressed {presses} times")
        print("button", presses)
    button.connect("clicked", pressed)
    entry.connect("changed", lambda e: print("text", repr(e.get_text())))
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", lambda c, val, code, state: print(
        "key", Gtk.accelerator_name(val, 0), "code", code, "device", c.get_current_event_device().get_name()) and False)
    win.add_controller(keys)
    motion = Gtk.EventControllerMotion()
    motion.connect("motion", lambda c, x, y: print("pointer", round(x), round(y)))
    win.add_controller(motion)
    win.set_child(box)
    win.present()


app = Gtk.Application(application_id="lab.Gtk4")
app.connect("activate", activate)
app.run(None)
