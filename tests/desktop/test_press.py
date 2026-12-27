"""The program has the last word on a click by ref: here the pictures are made wrong on purpose and lead to a neighbour.
The server runs from a copy of the tree in which proof.py's answer is read from a file; all else is the real thing.
The program counts what was clicked."""
import json
import os
import shutil
import signal
import threading

import pytest

from client import ROOT, Server, received, until

APP = ROOT / "tests/desktop/press_app.py"
ROLE = {"button": "button", "toggle": "toggle button", "link": "link", "check": "checkbox", "switch": "switch",
        "entry": "text box", "dragged": "button", "stall": "button", "die": "button", "row": "list item",
        "expander": "button", "tab": "tab"}
STUB = "\n\nProof.point = lambda self: tuple(__import__('json').load(open({!r})))\n"


@pytest.fixture(scope="module")
def misled(runtime, tmp_path_factory):
    folder = tmp_path_factory.mktemp("misled")
    shutil.copytree(ROOT / "labhand", folder / "labhand", ignore=shutil.ignore_patterns("__pycache__", "macos"))
    with open(folder / "labhand/desktop/proof.py", "a", encoding="utf-8") as f:
        f.write(STUB.format(str(folder / "point.json")))
    with Server(runtime, root=folder, PYTHONPATH=str(folder)) as s:
        assert s.call("desktop_start")["status"] == "confirmed"
        yield s, folder


class Program:
    def __init__(self, s, folder, state, *more):
        self.s, self.folder, self.state = s, folder, state
        r = s.call("app_open", argv=["/usr/bin/python3", str(APP), str(state), *more], wait_s=60)
        assert r["status"] == "confirmed", r
        self.pid = r["pid"]
        assert until(lambda: (received(state).get("places") or {}).get("expander 0"), 20)
        self.refs = {}

    def ref(self, name):
        if name not in self.refs:
            self.refs[name] = self.s.ref(ROLE[name.split()[0]], name, self.pid)
        return self.refs[name]

    def aim(self, name):
        """From now on the pictures "prove" the middle of this node."""
        w = self.s.windows(self.pid)[0]
        x, y, width, height = received(self.state)["places"][name]
        at = [int(w["x"] + x + width / 2), int(w["y"] + y + height / 2)]
        (self.folder / "point.json").write_text(json.dumps(at))
        return at

    def click(self, ref, at, **more):
        """(the answer, what the program did for it)."""
        point, before = self.aim(at), received(self.state)["acts"]
        r = self.s.call("ui_click", ref=self.ref(ref), **more)
        assert not r["ok"] or r["at"] == point, r      # the stub was asked
        until(lambda: received(self.state)["acts"] != before, 2 if r["ok"] else 0.25)
        assert until(lambda: not received(self.state)["held"], 3)
        return r, received(self.state)["acts"][len(before):]


@pytest.fixture
def program(misled, tmp_path):
    p = Program(*misled, tmp_path / "state.json")
    yield p
    try:
        os.kill(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    assert until(lambda: not p.s.windows(p.pid), 20)


@pytest.mark.parametrize("kind", ["button", "toggle", "link"])
def test_wrong_pictures_click_nothing(program, kind):
    """20 of 20 for each kind: refused, with the name of what was there; and the right point is still clicked."""
    others = [f"{kind} 1", f"{kind} 2", *(f"{k} 0" for k in ("button", "toggle", "link", "check") if k != kind)]
    for i in range(20):
        there = others[i % len(others)]
        r, did = program.click(f"{kind} 0", there)
        assert did == [] and r["status"] == "refused" and not r["ok"], (there, r, did)
        assert f"'{there}'" in r["reason"] and "taken back" in r["reason"], r
        assert "no effect was seen" in r["reason"] and "nothing was clicked" not in r["reason"], r
        if i % 4 == 0:                     # so our node has had the focus in some of the rounds
            r, did = program.click(f"{kind} 0", f"{kind} 0")
            assert r["ok"] and did == [f"{kind} 0"], (r, did)


@pytest.mark.parametrize("there", ["switch 0", "untold 1", "entry 1", "dragged 1", "row 1"])
def test_a_neighbour_of_another_kind(program, there):
    """One that takes no focus, that is not told, that takes text, that can be dragged. Our node had the focus before:
    it is the first of the window, and later it was clicked."""
    r, did = program.click("button 0", there)
    assert did == [] and r["status"] == "refused", (r, did)
    assert received(program.state)["drops"] == 0
    assert received(program.state)["focus"] != "button 0"
    assert program.click("button 0", "button 0")[1] == ["button 0"]
    r, did = program.click("button 0", there)
    assert did == [] and r["status"] == "refused", (r, did)
    assert program.click("button 2", "button 2")[1] == ["button 2"]       # nothing hangs on


def test_an_expander_is_not_refused_after_it_opened(runtime, tmp_path):
    """With real pictures. It is told as a button, but takes no focus on the press and acts on every release."""
    with Server(runtime) as s:
        assert s.call("desktop_start")["status"] == "confirmed"
        state = tmp_path / "state.json"
        p = Program(s, tmp_path, state, "few")
        for _ in range(4):                 # a loaded machine may refuse for lack of time, before any press
            r = s.call("ui_click", ref=p.ref("expander 0"))
            if r["ok"] or "time was too short" not in r["reason"]:
                break
        assert r["status"] == "confirmed" and "expanded" in r["changed"], r
        assert received(state)["acts"] == ["expander 0"], r


def test_the_right_expander_is_clicked(program):
    for _ in range(4):
        r, did = program.click("expander 0", "expander 0")
        assert r["status"] == "confirmed" and "expanded" in r["changed"] and did == ["expander 0"], (r, did)


@pytest.mark.parametrize("there", ["expander 0", "tab 1"])
def test_what_acts_all_the_same_is_told(program, there):
    """Leaving does not cancel these. So the answer may not say that nothing was clicked, but what changed."""
    r, did = program.click("button 1", there)
    assert until(lambda: there in received(program.state)["acts"], 2), (r, did)
    assert not r["ok"] and r["status"] == "unverified", r
    assert "taken back" in r["reason"] and "something changed" in r["reason"], r
    assert "before you click again" in r["reason"] and "nothing was clicked" not in r["reason"], r


@pytest.mark.parametrize("name", ["switch 0", "row 0", "check 0"])
def test_what_takes_no_focus_is_still_clicked_and_guarded(program, name):
    r, did = program.click(name, name)
    assert r["ok"] and did == [name], (r, did)
    r, did = program.click(name, "button 1")
    assert did == [] and r["status"] == "refused" and "'button 1'" in r["reason"], (r, did)


def test_a_field_gets_the_focus(program):
    r, _ = program.click("entry 0", "entry 0")
    assert r["ok"] and received(program.state)["focus"] == "entry 0", r
    r, _ = program.click("entry 1", "entry 2")
    assert r["status"] == "refused" and "'entry 2'" in r["reason"] and "got the click" in r["reason"], r


@pytest.mark.parametrize("more", [{"count": 2}, {"modifiers": "Ctrl"}, {"count": 2, "modifiers": "Shift"}])
def test_double_clicks_and_modifiers_are_guarded_too(program, more):
    r, did = program.click("button 0", "button 1", **more)
    assert did == [] and r["status"] == "refused" and "'button 1'" in r["reason"], (r, did)
    r, _ = program.click("button 0", "button 0", **more)
    assert r["ok"], r
    assert until(lambda: received(program.state)["acts"] == ["button 0"] * more.get("count", 1), 3)


def test_a_program_that_stops_at_the_press(program):
    """Silence is no answer: the click is taken back, also for the program when it goes on."""
    program.ref("stall")
    timer = threading.Timer(4, os.kill, (program.pid, signal.SIGCONT))
    timer.start()
    r, did = program.click("stall", "stall")
    timer.join()
    assert not r["ok"] and r["status"] == "unverified" and "did not answer in time" in r["reason"], r
    assert not until(lambda: received(program.state)["acts"], 1) and did == []


def test_a_program_that_ends_at_the_press(program, misled, tmp_path):
    program.ref("die")
    program.aim("die")
    r = program.s.call("ui_click", ref=program.ref("die"))
    assert not r["ok"] and r["status"] == "unverified" and "ended" in r["reason"], r
    again = Program(*misled, tmp_path / "again.json")      # and the button is not held
    try:
        assert again.click("button 0", "button 0")[1] == ["button 0"]
    finally:
        os.kill(again.pid, signal.SIGKILL)
