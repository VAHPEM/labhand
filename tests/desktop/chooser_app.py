"""A program that does as the file manager of GNOME 50: it shows the file chooser of the desktop portal as well.

  python3 chooser_app.py SWITCH LOG.jsonl TITLE [what log_app.py takes ...]

It has the file manager's name on the session bus and the window of log_app.py. While the file SWITCH is there, it has an
object for an open dialog on the bus, as the file manager has; at first the path above it is empty.
"""
import os
import runpy
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib  # noqa: E402

PATH = "/org/freedesktop/portal/desktop/request/1_1/t"
NODE = Gio.DBusNodeInfo.new_for_xml('<node><interface name="org.freedesktop.impl.portal.Request">'
                                    '<method name="Close"/></interface></node>')
SWITCH, there = sys.argv[1], []
con = Gio.bus_get_sync(Gio.BusType.SESSION)


def look():
    if os.path.exists(SWITCH) and not there:
        there.append(con.register_object(PATH, NODE.interfaces[0], None, None, None))
    elif there and not os.path.exists(SWITCH):
        con.unregister_object(there.pop())
    return True


Gio.bus_own_name_on_connection(con, "org.gnome.Nautilus", Gio.BusNameOwnerFlags.NONE, None, None)
look()
GLib.timeout_add(20, look)
app = os.path.join(os.path.dirname(os.path.abspath(__file__)), "log_app.py")
sys.argv = [app, *sys.argv[2:]]
runpy.run_path(app, run_name="__main__")
