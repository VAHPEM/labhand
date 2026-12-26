"""A click by ref hits its node and nothing else: small buttons in nested padding, in windows that were moved, that lie
over each other, in a popover, in a dialog and in windows that look the same. The programs count what they got."""
import collections
import os
import signal
import threading

import pytest

from client import received, until
from test_padding import CUT, SIZE, grid, outcome  # noqa: F401

again = set()                              # programs, new for each test, that refused a click once
NAMES = [f"{r}{c}" for r in range(3) for c in range(4)]


@pytest.fixture
def pair(shared, tmp_path):
    """Two programs with the same window, one over the other."""
    out = []
    for title in ("one", "two"):
        state = tmp_path / (title + ".json")
        out.append((*shared.open_input(state, title), state))
    yield shared, *out
    for pid, _, _ in out:
        os.kill(pid, signal.SIGKILL)
    assert until(lambda: not [w for w in shared.windows() if w["pid"] in (out[0][0], out[1][0])], 20)


def click(s, pid, name):
    """On a loaded machine a click is refused now and then (1 of about 500): once in a test this is tried again, as a
    model would. What was hit is counted by the program, so a wrong click is never made good."""
    r = s.call("ui_click", ref=s.ref("button", name, pid))
    if r["status"] == "refused" and pid not in again:
        print("refused once:", name, r["reason"])
        again.add(pid)
        r = s.call("ui_click", ref=s.ref("button", name, pid))
    assert r["ok"], (name, r)


def hits(state):
    return collections.Counter(received(state)["hits"])


@pytest.mark.parametrize("x, y", [(0, 32), (380, 136), (755, 230)])
def test_in_windows_that_lie_over_each_other(pair, x, y):
    """72 clicks in all: the two windows take turns and cover each other nearly whole."""
    s, one, two = pair
    want = {one[0]: collections.Counter(), two[0]: collections.Counter()}
    s.call("window_do", window=one[1], action="move", x=x, y=y)
    s.call("window_do", window=two[1], action="move", x=x + 5, y=y + 7)
    for name in NAMES:
        for pid, _, _ in (one, two):
            click(s, pid, "in " + name)
            want[pid]["in " + name] += 1
    for pid, _, state in (one, two):
        assert until(lambda: hits(state) == want[pid], 5), (hits(state), want[pid])


def test_in_other_sizes(pair):
    """24 clicks: maximised, then small enough that the list has no room."""
    s, one, two = pair
    assert s.call("window_do", window=one[1], action="maximize")["status"] == "confirmed"
    for name in NAMES:
        click(s, one[0], "in " + name)
    assert s.call("window_do", window=one[1], action="unmaximize")["status"] == "confirmed"
    s.call("window_do", window=one[1], action="resize", width=600, height=430)
    for name in NAMES:
        click(s, one[0], "in " + name)
    assert until(lambda: hits(one[2]) == {"in " + name: 2 for name in NAMES}, 5), hits(one[2])
    assert not hits(two[2])


@pytest.mark.parametrize("x, y", [(3, 40), (300, 100), (700, 200)])
def test_in_a_popover(pair, x, y):
    """36 clicks in all in a popover; the button under the popover is refused."""
    s, one, two = pair
    s.call("window_do", window=one[1], action="move", x=x, y=y)
    assert s.call("ui_click", ref=s.ref("toggle button", "Menu", one[0]))["ok"]
    assert until(lambda: s.call("ui_find", role="button", name="pop 00", app=str(one[0]))["nodes"], 5)
    for name in NAMES:
        click(s, one[0], "pop " + name)
    assert until(lambda: hits(one[2]) == {"pop " + name: 1 for name in NAMES}, 5), hits(one[2])
    r = s.call("ui_click", ref=s.ref("button", "in 01", one[0]))
    assert not r["ok"] and r["status"] == "refused" and "covers this button" in r["reason"], r
    s.call("ui_key", keys="Escape")
    assert hits(one[2]) == {"pop " + name: 1 for name in NAMES} and not hits(two[2])


@pytest.mark.parametrize("x, y", [(40, 40), (450, 300), (900, 60)])
def test_in_a_dialog(pair, x, y):
    """36 clicks in all in a modal dialog; the window below it is refused."""
    s, one, two = pair
    click(s, one[0], "Dialog")
    assert until(lambda: len(s.windows(one[0])) == 2, 5)
    dialog = next(w["id"] for w in s.windows(one[0]) if w["title"] == "one dialog")
    s.call("window_do", window=dialog, action="move", x=x, y=y)
    s.call("window_do", window=two[1], action="focus")
    for name in NAMES:
        click(s, one[0], "dialog " + name)
    assert until(lambda: hits(one[2]) == {"Dialog": 1, **{"dialog " + name: 1 for name in NAMES}}, 5), hits(one[2])
    s.call("window_do", window=one[1], action="move", x=300, y=100)
    s.call("window_do", window=dialog, action="move", x=380, y=250)
    r = s.call("ui_click", ref=s.ref("button", "in 03", one[0]))
    assert not r["ok"] and r["status"] == "refused" and "one dialog" in r["reason"], r
    assert hits(one[2])["in 03"] == 0 and not hits(two[2])


def test_what_is_drawn_over_a_node_inside_its_window(pair):
    s, one, _ = pair
    click(s, one[0], "Cover")
    assert until(lambda: s.call("ui_find", role="button", name="Veil", app=str(one[0]))["nodes"], 5)
    r = s.call("ui_click", ref=s.ref("button", "in 00", one[0]))
    assert not r["ok"] and r["status"] == "refused" and "'Veil' lies over" in r["reason"], r
    click(s, one[0], "Veil")
    click(s, one[0], "in 00")
    assert until(lambda: hits(one[2]) == {"Cover": 1, "Veil": 1, "in 00": 1}, 5)


@pytest.mark.parametrize("part", range(3))
def test_windows_that_look_the_same(shared, tmp_path, part):
    """24 clicks in all in two windows of one program with the same title and size: each ref stays with its window."""
    state = tmp_path / "twins.json"
    pid, _ = shared.open_input(state, "twin", windows=2)
    try:
        refs = [n["ref"] for n in shared.call("ui_find", role="button", name="in 11", app=str(pid))["nodes"]]
        assert len(refs) == 2
        mine = {}
        for i in range(8):
            before = hits(state)
            r = shared.call("ui_click", ref=refs[i % 2])
            if r["status"] == "refused" and pid not in again:       # as in click()
                print("refused once:", r["reason"])
                again.add(pid)
                r = shared.call("ui_click", ref=refs[i % 2])
            assert r["ok"], r
            assert until(lambda: hits(state) != before, 5)
            (got, times), = (hits(state) - before).items()
            assert times == 1 and mine.setdefault(refs[i % 2], got) == got
        assert set(mine.values()) == {"in 11", "in 11#1"} and hits(state).total() == 8
    finally:
        os.kill(pid, signal.SIGKILL)
        assert until(lambda: not shared.windows(pid), 20)


def layout(way, pad, count):
    return {"way": way, "gap": 0, "pads": [pad], "count": count}


def test_padding_as_large_as_the_spacing(grid):  # noqa: F811
    step = SIZE["column"][1]
    for pad in ([step, 0, 0, 0], [2 * step, 0, 0, 0], [step, 0, step, 0]):
        assert outcome(grid, layout("column", pad, 5)) == {"right": 3}, pad


def test_padding_on_one_side_only(grid):  # noqa: F811
    for pad in ([0, 0, 0, 36], [0, 36, 0, 0], [0, 0, 0, SIZE["row"][0]]):
        assert outcome(grid, layout("row", pad, 12)) == {"right": 3}, pad


def test_a_refused_click_leaves_the_focus(pair, tmp_path):
    """Refused before anything is raised where that can be known; else the focus goes back and the answer says so."""
    s, one, two = pair
    click(s, one[0], "Cover")
    assert until(lambda: s.call("ui_find", role="button", name="Veil", app=str(one[0]))["nodes"], 5)
    s.call("window_do", window=two[1], action="focus")
    r = s.call("ui_click", ref=s.ref("button", "in 00", one[0]))
    assert r["status"] == "refused" and "lies over" in r["reason"] and "was raised" not in r["reason"], r
    assert [w["id"] for w in s.windows() if w["focused"]] == [two[1]]
    code = ("import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk, GLib\n"
            "w = Gtk.Window(title='dull', default_width=300, default_height=300)\n"
            "b = Gtk.Box(); b.append(Gtk.Label(label='nothing answers', valign=1)); w.set_child(b); w.present()\n"
            "GLib.MainLoop().run()\n")
    pid = s.call("app_open", argv=["/usr/bin/python3", "-c", code], wait_s=60)["pid"]
    try:
        for action in ("focus", "minimize"):
            dull = s.windows(pid)[0]["id"]
            s.call("window_do", window=dull, action=action)
            s.call("window_do", window=two[1], action="focus")
            r = s.call("ui_click", ref=s.ref("label", "nothing answers", pid))
            assert r["status"] == "refused" and f"'dull' ({dull}) was raised" in r["reason"], r
            assert "'two'" in r["reason"] and "has it again" in r["reason"], r
            assert [w["id"] for w in s.windows() if w["focused"]] == [two[1]]
            assert s.window(dull)["state"] == ("minimized" if action == "minimize" else "normal")
        assert hits(one[2]) == {"Cover": 1} and not hits(two[2])
    finally:
        os.kill(pid, signal.SIGKILL)
        assert until(lambda: not s.windows(pid), 20)


def test_a_neighbour_that_is_partly_visible(grid):  # noqa: F811
    """Its visible part is as large as our button: cut by the edge of the screen, or by a layer over it."""
    for name in ("row pad 40 seen 0 edge", "row pad 40 seen 0 layer", "column pad 26 seen 0 layer"):
        got = outcome(grid, CUT[name])
        assert not got["wrong"] and got["right"], (name, got)


def column(pad, gap, *kids):
    return {"way": "column", "pad": pad, "gap": gap, "kids": kids}


GLOWS = {
    "B2": {"count": 4, "right": 105, "win": [200, 345], "glows": {"1": 4, "2": 4, "3": 4},
           "sizes": {"0": [26, 40], "1": [40, 40], "2": [26, 40], "3": [60, 40]},
           "root": {"way": "row", "pad": [0, 20, 20, 20], "kids": [
               column([0, 60, 60, 34], 12, 0, column([0, 0, 12, 0], 0, 1), 2, 3)]}},
    "B3": {"count": 7, "right": 168, "win": [700, 500], "glows": {"1": 12, "2": 12, "3": 12, "5": 12},
           "sizes": {"0": [100, 22], "1": [40, 22], "2": [40, 22], "3": [100, 22], "4": [60, 22], "5": [60, 22],
                     "6": [40, 40]},
           "root": column([0, 34, 12, 60], 6, column([20, 0, 0, 34], 0, 0, 1, column([0] * 4, 0, 2, 3, 4, 5), 6))}}
EDGE = {"count": 2, "win": [700, 500], "glows": {"0": 8}, "dull": [1], "sizes": {"0": [28, 30], "1": [80, 30]},
        "root": column([40, 0, 0, 60], 0, 0, column([0, 0, 40, 0], 20, 1))}


@pytest.mark.parametrize("name", GLOWS)
def test_a_neighbour_that_glows_and_is_cut(grid, name):  # noqa: F811
    """It lights up higher than it is, and narrower: the edge of the screen cuts it."""
    got = outcome(grid, {**layout("column", [0] * 4, 0), **GLOWS[name]}, [name])
    assert not got["wrong"], got


def test_a_button_lit_at_its_far_edge(grid):  # noqa: F811
    """GTK lights it also when the pointer is just behind its end; the larger one below it stays dark."""
    got = outcome(grid, {**layout("column", [0] * 4, 0), **EDGE}, ["B1"])
    assert not got["wrong"], got


def test_an_untold_thing_behind_the_only_button(grid):  # noqa: F811
    """The press on it does not give our button the focus, so it is not clicked."""
    for way, pad, size in (("row", [0, 26, 0, 0], [40, 26]), ("column", [4, 0, 20, 0], [60, 40])):
        got = outcome(grid, {"way": way, "gap": 12, "pads": [pad], "count": 2, "ghosts": [1],
                             "sizes": {"0": size, "1": size}})
        assert not got["wrong"], (way, got)


def test_a_program_that_stalls_is_not_clicked(grid):  # noqa: F811
    """It stops at some moment while the node is placed and goes on when a call has timed out. The bugs were a click at
    the told place, which is the neighbour's, and a node that was only not told of being taken for one that is gone."""
    s, pid, state, show = grid
    show(layout("row", [0, 0, 0, SIZE["row"][0]], 8))
    refs = until(lambda: s.call("ui_find", role="button", name="B4", app=str(pid))["nodes"], 10)
    stalled = 0
    for wait in (0.005, 0.02, 0.05, 0.4):
        before = received(state)["hits"]
        n = s.post("tools/call", {"name": "ui_click", "arguments": {"ref": refs[0]["ref"]}})
        timer = threading.Timer(3.4, os.kill, (pid, signal.SIGCONT))
        until(lambda: False, wait, 0.005)
        os.kill(pid, signal.SIGSTOP)
        timer.start()
        r = s.answer(n)
        timer.join()
        until(lambda: received(state)["hits"] != before, 0.5)
        new = received(state)["hits"][len(before):]
        assert new == ["B4"] if r["ok"] else not new, (wait, r, new)
        stalled += "did not answer in time" in r["reason"]
    assert stalled, "it never stopped at the right moment"
