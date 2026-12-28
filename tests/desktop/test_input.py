"""Pointer, keys, text and pictures over MCP in a real hidden session. What arrived is what the program wrote down."""
import collections
import os
import signal

import pytest

from client import received, until

TEXT = "Tiếng Việt: Nguyễn Đặng Thuở ấy — ½ €"
CTRL = 4                                               # GDK's mask


@pytest.fixture
def app(shared, tmp_path):
    """(server, state file, pid, window) of a fresh program."""
    state = tmp_path / "state.json"
    pid, window = shared.open_input(state, "input")
    yield shared, state, pid, window
    os.kill(pid, signal.SIGKILL)
    assert until(lambda: not shared.windows(pid), 20)


def canvas(s, window, dx=0, dy=0):
    """A point in the canvas, which no node of the tree tells: found by its colour in a picture."""
    r, image = s.picture(window=window, max_side=280)
    points = [(x, y) for x in range(0, image.width, 3) for y in range(0, image.height, 3)
              if image.getpixel((x, y)) in ((0x1a, 0x1a, 0xcc), (0xe6, 0x1a, 0x1a))]
    x, y = points[len(points) // 2]
    return (round(r["origin"][0] + x / r["scale"]) + dx, round(r["origin"][1] + y / r["scale"]) + dy)


def test_every_input_reaches_a_window_that_was_moved(app):
    s, state, pid, window = app
    for x, y in ((40, 60), (555, 190)):
        r = s.call("window_do", window=window, action="move", x=x, y=y)
        assert r["status"] == "confirmed" and (r["window"]["x"], r["window"]["y"]) == (x, y)
        before = received(state)
        r = s.call("ui_click", ref=s.ref("button", "in 12", pid))
        assert r["ok"]
        assert until(lambda: received(state)["hits"].get("in 12", 0) == before["hits"].get("in 12", 0) + 1, 5)
        x, y = canvas(s, window)
        r = s.call("ui_click", x=x, y=y)
        assert r["ok"] and r["window"] == window
        assert until(lambda: len(received(state)["presses"]) == len(before["presses"]) + 1, 5)
        assert received(state)["presses"][-1][:2] == [1, 1]
        _, image = s.picture()                         # the picture shows what the click did
        assert image.getpixel((x, y)) == (0xe6, 0x1a, 0x1a)
        s.call("ui_click", x=x, y=y, count=2)
        assert until(lambda: [p[1] for p in received(state)["presses"][-2:]] == [1, 2], 5)
        s.call("ui_click", x=x, y=y, button="right", modifiers="Ctrl")
        assert until(lambda: received(state)["presses"][-1][0] == 3 and received(state)["presses"][-1][4] == CTRL, 5)
        s.call("ui_drag", x1=x, y1=y, x2=x + 70, y2=y + 25)
        assert until(lambda: len(received(state)["drags"]) > len(before["drags"]) and
                     received(state)["drags"][-1][2:] == [70, 25], 5), received(state)["drags"]
        s.call("ui_scroll", x=x, y=y, down=3, right=-2)
        want = [before["scroll"][0] - 2, before["scroll"][1] + 3]
        assert until(lambda: received(state)["scroll"] == want, 5), received(state)["scroll"]
        s.call("ui_key", keys="Ctrl+Shift+k F5")
        assert until(lambda: [k for k in received(state)["keys"] if "_" not in k][-2:] ==
                     ["<Shift><Control>k", "F5"], 5), received(state)["keys"]
        assert received(state)["down"] == [] and received(state)["held"] is False


def test_text_goes_into_the_focus_as_typing_does(app):
    s, state, pid, _ = app
    assert s.call("ui_click", ref=s.ref("text box", "Field", pid))["ok"]
    for part in (TEXT, " x", "ỡ"):
        assert s.call("ui_type", text=part)["status"] == "confirmed"
    assert until(lambda: received(state)["text"] == TEXT + " xỡ", 5), received(state)["text"]
    s.call("ui_key", keys="ctrl+a")
    assert s.call("ui_type", text="mới")["text"] == "mới"      # a selection is replaced
    assert until(lambda: received(state)["text"] == "mới", 5)
    s.call("ui_key", keys="Home ? Shift+b End BackSpace")
    assert until(lambda: received(state)["text"] == "?Bmớ", 5), received(state)["text"]


def test_text_reaches_a_program_without_an_editable_node_by_the_clipboard(shared, tmp_path):
    """The entry of GTK 3 has no node at all here: the program runs without the accessibility bus."""
    out, code = tmp_path / "text", (
        "import gi, sys; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk\n"
        "w = Gtk.Window(title='plain'); e = Gtk.Entry(); w.add(e)\n"
        "e.connect('changed', lambda e: open(sys.argv[1], 'w').write(e.get_text())); w.show_all(); Gtk.main()\n")
    r = shared.call("app_open", wait_s=1,
                    argv=["/usr/bin/env", "NO_AT_BRIDGE=1", "/usr/bin/python3", "-c", code, str(out)])
    pid = r["pid"]
    try:
        assert until(lambda: shared.windows(pid), 20)
        assert shared.call("window_do", window=shared.windows(pid)[0]["id"], action="focus")["ok"]
        for text in (TEXT, "ấy"):
            r = shared.call("ui_type", text=text)
            assert r["way"] == "clipboard" and r["ok"] and r["status"] == "unverified", r
        assert until(lambda: out.exists() and out.read_text() == TEXT + "ấy", 5), out.read_text()
        shared.call("ui_key", keys="Ctrl+v x")         # our offer is over, and a paste does not hang on it
        assert until(lambda: out.read_text() == TEXT + "ấyấyx", 5), out.read_text()
    finally:
        os.kill(pid, signal.SIGKILL)
        assert until(lambda: not shared.windows(pid), 20)


def test_text_that_nothing_takes_is_not_called_done(app):
    s, _, pid, _ = app
    s.call("ui_click", ref=s.ref("button", "in 00", pid))
    r = s.call("ui_type", text="lost")
    assert not r["ok"] and r["status"] == "unverified" and "no program read" in r["reason"], r


def test_a_scrolled_list_and_what_is_out_of_view(app):
    s, _, pid, _ = app
    far = s.ref("label", "Row 40", pid)
    r = s.call("ui_click", ref=far)
    assert not r["ok"] and r["status"] == "refused" and "out of view: scroll down" in r["reason"]
    assert s.call("ui_scroll", ref=s.ref("label", "Row 1", pid), down=50)["status"] == "confirmed"
    r = s.call("ui_click", ref=s.ref("label", "Row 1", pid))
    assert not r["ok"] and "scroll up" in r["reason"]


def test_what_does_not_light_up_is_placed_by_what_is_beside_it(app):
    """A check box and a row of a list are clicked; rows that all look the same in a scrolled list are refused."""
    s, state, pid, _ = app
    assert s.call("ui_click", ref=s.ref("checkbox", "Agree", pid))["ok"]
    assert until(lambda: received(state)["hits"] == {"Agree": 1}, 5)
    r = s.call("ui_click", ref=s.ref("label", "Row 2", pid))
    assert r["ok"] and "selected" in r.get("changed", ""), r
    s.call("ui_scroll", ref=s.ref("label", "Row 1", pid), down=5)
    seen = [n for i in range(3, 40) for n in s.call("ui_find", role="label", name=f"Row {i}", app=str(pid))["nodes"][:1]
            if "off-view" not in n["states"]]
    r = s.call("ui_click", ref=seen[len(seen) // 2]["ref"])
    assert not r["ok"] and r["status"] == "refused" and "click the point" in r["reason"], r


def test_an_effect_that_nobody_sees_is_unverified(app):
    s, state, _, window = app
    x, y = canvas(s, window)
    r = s.call("ui_click", x=x, y=y)
    assert r["ok"] and r["status"] == "unverified" and "nothing was seen to change (looked at:" in r["reason"]
    r = s.call("ui_key", keys="F9")
    assert r["ok"] and r["status"] == "unverified" and "looked at: the node with the focus" in r["reason"]


def test_a_program_that_is_busy_is_not_gone(shared, tmp_path):
    """Its button works for 5 s, longer than one question to a program may take."""
    out, code = tmp_path / "done", (
        "import gi, sys, time; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk, GLib\n"
        "w = Gtk.Window(title='busy'); b = Gtk.Button(label='Work'); w.set_child(b); w.present()\n"
        "b.connect('clicked', lambda _: (time.sleep(5), open(sys.argv[1], 'w').write('x')))\n"
        "GLib.MainLoop().run()\n")
    pid = shared.call("app_open", argv=["/usr/bin/python3", "-c", code, str(out)], wait_s=60)["pid"]
    try:
        r = shared.call("ui_click", ref=shared.ref("button", "Work", pid))
        assert r["ok"] and r["status"] == "unverified" and "did not answer in time" in r["reason"], r
        assert "changed" not in r and not out.exists()
        assert until(out.exists, 10) and shared.call("ui_find", role="button", name="Work", app=str(pid))["nodes"]
    finally:
        os.kill(pid, signal.SIGKILL)
        assert until(lambda: not shared.windows(pid), 20)


def test_what_is_really_gone_is_told(app):
    """The button leaves the window by its own click."""
    s, _, pid, _ = app
    s.call("ui_click", ref=s.ref("button", "Cover", pid))
    r = s.call("ui_click", ref=s.ref("button", "Veil", pid))
    assert r["status"] == "confirmed" and "gone" in r["changed"], r


def test_two_calls_are_not_a_double_click(app):
    s, state, _, window = app
    x, y = canvas(s, window)
    for _ in range(4):
        s.call("ui_click", x=x, y=y)
    assert until(lambda: [p[1] for p in received(state)["presses"]] == [1, 1, 1, 1], 5), received(state)["presses"]


def test_a_picture_of_a_part_leads_to_the_right_point(app):
    s, state, pid, window = app
    s.call("window_do", window=window, action="move", x=700, y=200)
    ref = s.ref("button", "in 23", pid)
    r, image = s.picture(ref=ref)
    x, y, w, h = r["box"]
    assert r["window"] == window and r["scale"] == 1 and w < image.width < w + 200
    s.call("ui_click", x=x + w // 2, y=y + h // 2)
    assert until(lambda: received(state)["hits"] == {"in 23": 1}, 5)
    small, image = s.picture(max_side=320)
    assert image.size == (320, 200) and small["scale"] == 0.25 and small["origin"] == [0, 0]


def test_a_covered_window_is_pictured_itself(app, tmp_path):
    s, state, _, window = app
    whole, before = s.picture(window=window)
    pid, other = s.open_input(tmp_path / "other.json", "other")
    try:
        place = s.window(window)
        assert s.call("window_do", window=other, action="move", x=place["x"], y=place["y"])["ok"]
        r, image = s.picture(window=window)
        assert r["covered_by"] == [other] and r["origin"] == whole["origin"] and image.size == before.size
        assert image.getpixel((260, 40 + 34 + 34 + 150 + 40)) == (0x1a, 0x1a, 0xcc)
        assert "covered_by" not in s.picture(window=other)[0]
    finally:
        os.kill(pid, signal.SIGKILL)
        assert until(lambda: not s.windows(pid), 20)


@pytest.mark.parametrize("tool, args, why", [
    ("ui_click", {}, "x must be"), ("ui_click", {"ref": "zz9"}, "stale ref"),
    ("ui_click", {"ref": "a1", "x": 3, "y": 3}, "not both"), ("ui_click", {"x": 5000, "y": 5}, "not on the screen"),
    ("ui_click", {"x": 5, "y": 5, "button": "fourth"}, "button must"),
    ("ui_click", {"x": 5, "y": 5, "count": 9}, "count"),
    ("ui_click", {"x": 5, "y": 5, "modifiers": "Hyper"}, "no modifier"),
    ("ui_drag", {"x1": 5, "y1": 5, "x2": 5, "y2": 900}, "not on the screen"),
    ("ui_scroll", {"x": 5, "y": 5}, "give down or right"), ("ui_key", {"keys": "Ctrl+ế"}, "ui_type"),
    ("ui_key", {"keys": ""}, "give 1 to"), ("ui_type", {"text": ""}, "empty"),
    ("ui_screenshot", {"window": "w999"}, "no window"),
    ("window_do", {"window": "w999", "action": "close"}, "no window"),
    ("window_do", {"window": "w1", "action": "explode"}, "action must"),
    ("window_do", {"window": "w1", "action": "move"}, "move needs"),
    ("window_do", {"window": "w1", "action": "focus", "x": 4}, "takes no place"),
    *((tool, {**args, "screen": "real"}, "without the option --real") for tool, args in (
        ("ui_screenshot", {}), ("ui_click", {"x": 5, "y": 5}), ("ui_drag", {"x1": 5, "y1": 5, "x2": 9, "y2": 9}),
        ("ui_scroll", {"x": 5, "y": 5, "down": 1}), ("ui_key", {"keys": "a"}), ("ui_type", {"text": "a"}),
        ("window_do", {"window": "w1", "action": "focus"})))])
def test_what_makes_no_sense_is_refused(shared, tool, args, why):
    r = shared.call(tool, **args)
    assert not r["ok"] and r["status"] == "refused" and why in r["reason"], r


def test_the_state_file_counts_every_hit(app):
    """The other tests trust that a click beside a button would be seen: here one is."""
    s, state, pid, _ = app
    r, _ = s.picture(ref=s.ref("button", "in 00", pid))
    x, y, w, h = r["box"]
    s.call("ui_click", x=x + w + 5, y=y + h // 2)
    assert until(lambda: collections.Counter(received(state)["hits"]) == {"in 01": 1}, 5)
