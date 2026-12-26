"""Windows are placed, sized and closed over MCP, and each answer is what the shell and the program say afterwards."""
import os
import signal

import pytest

from client import received, until

STUBBORN = """import gi, sys; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk
def show(app):
    w = Gtk.ApplicationWindow(application=app, title='stubborn', default_width=300, default_height=200, resizable=False)
    w.connect('close-request', lambda _: True)
    w.present()
app = Gtk.Application(application_id='org.labhand.Stubborn'); app.connect('activate', show); app.run([])
"""


@pytest.fixture
def app(shared, tmp_path):
    state = tmp_path / "state.json"
    pid, window = shared.open_input(state, "placed")
    yield shared, state, pid, window
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass                                           # its last window was closed
    assert until(lambda: not shared.windows(pid), 20)


def listed(s, window):
    """The window as desktop_status lists it, without the name of its program."""
    return {k: v for k, v in s.window(window).items() if k != "app"}


def done(s, window, action, **place):
    """The window as window_do read it back; desktop_status says the same."""
    r = s.call("window_do", window=window, action=action, **place)
    assert r["status"] == "confirmed" and r["window"] == listed(s, window), (r, listed(s, window))
    return r["window"]


def frame(w):
    return w["x"], w["y"], w["width"], w["height"]


def test_move_and_resize(app):
    s, state, _, window = app
    for x, y in ((0, 32), (333, 77), (740, 230)):
        now = done(s, window, "move", x=x, y=y)
        assert (now["x"], now["y"]) == (x, y)
    before = frame(now)
    assert frame(done(s, window, "move", x=100)) == (100, *before[1:])       # what is not given stays
    now = frame(done(s, window, "resize", width=640, height=500))
    assert now == (100, before[1], 640, 500)
    assert until(lambda: received(state)["size"] == [640, 500], 5), received(state)["size"]


def test_maximize_and_back(app):
    s, state, _, window = app
    before = frame(done(s, window, "move", x=200, y=100))
    now = done(s, window, "maximize")
    assert now["state"] == "maximized" and now["width"] == 1280 and until(lambda: received(state)["maximized"], 5)
    r = s.call("window_do", window=window, action="move", x=10, y=50)
    assert not r["ok"] and r["status"] == "refused" and "is maximized" in r["reason"]
    now = done(s, window, "unmaximize")
    assert now["state"] == "normal" and until(lambda: not received(state)["maximized"], 5)
    assert until(lambda: frame(s.window(window)) == before, 5), (s.window(window), before)


def test_minimize_and_focus(app, tmp_path):
    s, state, pid, window = app
    other_pid, other = s.open_input(tmp_path / "other.json", "other")
    try:
        assert done(s, window, "focus")["focused"] and not s.window(other)["focused"]
        assert until(lambda: received(state)["active"] and not received(tmp_path / "other.json")["active"], 5)
        now = done(s, window, "minimize")
        assert now["state"] == "minimized" and not now["focused"] and until(lambda: not received(state)["active"], 5)
        r = s.call("ui_screenshot", window=window)
        assert not r["ok"] and r["status"] == "refused" and "minimized" in r["reason"]
        assert done(s, window, "focus")["state"] == "normal"
        done(s, window, "minimize")
        assert s.call("ui_click", ref=s.ref("button", "in 00", pid))["ok"]   # a click by ref brings it back
        assert until(lambda: received(state)["hits"] == {"in 00": 1}, 5) and s.window(window)["state"] == "normal"
    finally:
        os.kill(other_pid, signal.SIGKILL)
        assert until(lambda: not s.windows(other_pid), 20)


def test_close(app):
    s, state, pid, window = app
    r = s.call("window_do", window=window, action="close")
    assert r["status"] == "confirmed" and "window" not in r and not s.window(window)
    assert received(state)["closed"] == 1 and not s.windows(pid)
    r = s.call("window_do", window=window, action="focus")
    assert not r["ok"] and r["status"] == "refused" and "no window" in r["reason"]


def test_what_the_window_does_not_take_is_unverified(app):
    s, _, pid, window = app
    r = s.call("window_do", window=window, action="resize", width=60, height=60)
    assert not r["ok"] and r["status"] == "unverified" and "did not take it as asked" in r["reason"]
    assert r["window"]["width"] > 60 and until(lambda: listed(s, window) == r["window"], 5)
    assert s.call("ui_click", ref=s.ref("button", "Dialog", pid))["ok"]
    assert until(lambda: len(s.windows(pid)) == 2, 10)
    dialog = next(w["id"] for w in s.windows(pid) if w["id"] != window)
    r = s.call("window_do", window=window, action="focus")                   # the modal dialog keeps the focus
    assert not r["ok"] and r["status"] == "unverified" and f"'placed dialog' ({dialog})" in r["reason"], r


def test_a_window_that_refuses(shared):
    r = shared.call("app_open", argv=["/usr/bin/python3", "-c", STUBBORN], wait_s=30)
    try:
        window = shared.windows(r["pid"])[0]["id"]
        done(shared, window, "move", x=50, y=60)
        r2 = shared.call("window_do", window=window, action="resize", width=500)
        assert not r2["ok"] and r2["status"] == "refused" and "does not allow" in r2["reason"], r2
        r2 = shared.call("window_do", window=window, action="close")
        assert not r2["ok"] and r2["status"] == "unverified" and "still open" in r2["reason"] and shared.window(window)
    finally:
        os.kill(r["pid"], signal.SIGKILL)
        assert until(lambda: not shared.windows(r["pid"]), 20)
