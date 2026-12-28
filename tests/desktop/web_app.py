"""A window whose content is a web page (WebKitGTK), as ccbridge's own is: the page belongs to a process of its own.

  python3 web_app.py LOG.jsonl TITLE [pty | login | blind | long | deep | secret | tab | end ...]

It has a button and a field. pty: the program holds a pseudo-terminal like every terminal; login: also a form with a
password field; blind: the page tells the accessibility bus nothing. long: more parts than are read at once lie before that form;
deep: the same, but less than that when what is out of view is left out; secret: a password field at the end has the
keyboard, with `long` it stays in view; tab: that field is the first that Tab goes to; end: scrolled to its end.
"""
import json
import os
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gtk, WebKit2  # noqa: E402

PATH, TITLE, WHAT = sys.argv[1], sys.argv[2], sys.argv[3:]
if "pty" in WHAT:
    PTY = os.openpty()


def note(what, *more):
    with open(PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps([time.monotonic(), what, *more]) + "\n")


SAY = "document.title=(++n)+' '+"
PAGE = f"""<title>t</title><script>let n=0</script>
<button onclick="{SAY}'pressed'">Stop all</button>
<input aria-label="Command" {"" if "tab" in WHAT or "secret" in WHAT else "autofocus"} onkeydown="{SAY}'key '+event.key" oninput="{SAY}'text '+this.value">
<div contenteditable="true" role="none" onkeydown="{SAY}'key '+event.key"></div>"""
if "long" in WHAT or "deep" in WHAT:
    PAGE += ("<p>x</p><p>y</p>" if "long" in WHAT else "<p><button>b</button></p>") * 2100
if "secret" in WHAT or "tab" in WHAT:
    PAGE += f"""<input type="password" id="p" aria-label="Code" {'tabindex="1"' if "tab" in WHAT else ""}
style="{'position:fixed;left:0;top:0' if "long" in WHAT else ''}" onkeydown="{SAY}'secret key'"
oninput="{SAY}'secret '+this.value"><script>{'p.focus()' if "secret" in WHAT else ''}</script>"""
if "login" in WHAT:
    PAGE += f"""<form aria-label="Login" onsubmit="{SAY}'sent';return false">
<input aria-label="User"><input type="password" aria-label="Code" value="hunter2" oninput="{SAY}'secret '+this.value">
<button style="{'position:fixed;left:0;bottom:0;width:100%;height:120px' if "end" in WHAT else ''}">Connect</button></form>"""
if "secret" in WHAT or "end" in WHAT:
    PAGE += f"<script>setTimeout(()=>window.scrollTo(0,{99999999 if 'end' in WHAT else 0}),300)</script>"
win = Gtk.Window(title=TITLE)
win.set_default_size(600, 400)
view = WebKit2.WebView()
view.connect("notify::title", lambda *_: note("page", view.get_title()))
view.connect("load-changed", lambda _v, e: e == WebKit2.LoadEvent.FINISHED and note("open"))
view.load_html(PAGE, None)
win.add(view)
if "blind" in WHAT:
    view.get_accessible().set_name("page")
win.show_all()
view.grab_focus()
win.connect("destroy", Gtk.main_quit)
Gtk.main()
