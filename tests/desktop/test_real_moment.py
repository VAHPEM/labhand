"""A window of another program that opens in step with an input, on a session that plays the real one. The helper's code runs
from a copy in which that window comes up between the last question and the input, the moment that cannot be closed from
outside the shell. Each case runs a second time without the look after the input: there the answer names nothing."""
import json
import shutil
import subprocess
import time

import pytest
from client import ROOT, until
from real_kit import PYTHON, Rig, events

INPUT = ("key", "text", "press", "drag", "pasted", "clicked", "dropped")
FALSE_STOPS = 4
SCREEN = 1280, 800                         # of the hidden session
STEP = """

import json, os
import place
_sent = RealEngine._now


def _in_step(self, method, signature, values):
    "When ARM says so, the window `other` opens over the pressed one, has the keyboard, and only then the input is sent."
    if os.path.exists(ARM):
        with open(ARM) as f:
            arm = json.load(f)
        if method == arm["method"] and values[:len(arm["values"])] == tuple(arm["values"]) and (
                not arm["half"] or self.down and values[1] >= arm["half"]):
            os.unlink(ARM)
            if arm["after"]:                               # the window opens once this input has been sent
                _sent(self, method, signature, values)
            open(ARM + ".go", "w").close()
            g, end = self.judge, time.monotonic() + 10
            other = None
            while not other and time.monotonic() < end:
                other = next((w for w in g.screen.windows(end) if w["title"] == "other"), None)
            while time.monotonic() < end:
                now = g.screen.window(other["id"], end)
                if now["frame"] != arm["place"]:           # not taken while the window is being made
                    place.Screen.do(g.screen, other["id"], "place", end, tuple(arm["place"]))
                    time.sleep(0.1)
                elif not now["focused"]:
                    place.Screen.do(g.screen, other["id"], "focus", end)
                elif g.screen.at(*arm["over"], end)["window"] == other["id"]:
                    break
                time.sleep(0.01)
            time.sleep(0.1)
            if arm["after"]:
                return
    _sent(self, method, signature, values)


RealEngine._now = _in_step
_asked = RealEngine._send


def _between(self, method, signature=None, *values):
    "When ARM says so, a window of the same program opens after this input and all the looks that follow it."
    out = _asked(self, method, signature, *values)
    if os.path.exists(ARM):
        with open(ARM) as f:
            arm = json.load(f)
        if arm.get("own") == [method, *values[:2]]:
            os.unlink(ARM)
            g, end = self.judge, time.monotonic() + 10
            first = g.screen.at(*self.at, end)["window"]
            open(ARM + ".go", "w").close()
            while g.screen.at(*self.at, end)["window"] == first:
                time.sleep(0.01)
            time.sleep(0.2)
            open(ARM + ".hit", "w").close()
    return out


RealEngine._send = _between
_init = RealEngine.__init__


def _with_gaps(self, *args):
    _init(self, *args)
    allow, still = self.allow, self.still
    g = self.judge = allow.__self__

    def gap(name, point):
        "When ARM names this gap, the program's own window opens in it."
        if not (os.path.exists(ARM) and self.down and point):
            return
        with open(ARM) as f:
            arm = json.load(f)
        if arm.get("gap") != name or point[0] < arm["half"]:
            return
        os.unlink(ARM)
        end = time.monotonic() + 10
        first = g.screen.at(*point, end)["window"]
        open(ARM + ".go", "w").close()
        while g.screen.at(*point, end)["window"] == first:
            time.sleep(0.01)
        time.sleep(0.2)                                    # by now it takes a drop
        open(ARM + ".hit", "w").close()

    def allow_with_gap(method, values, point):
        screen, windows = g.screen, g.screen.windows

        def listed(end):
            there = windows(end)
            screen.windows = windows
            gap("list", point)
            return there
        if method == "NotifyPointerMotionAbsolute":
            screen.windows = listed
        allow(method, values, point)

    def still_with_gap():
        gap("still", g.judged and g.judged[1])
        still()
    self.allow, self.still = allow_with_gap, still_with_gap


RealEngine.__init__ = _with_gaps
"""
BLIND = ("\n\nRealGestures.landed = lambda self: None\nRealGestures.moves_on = lambda self, point, there: there\n"
         "RealGestures.may_drop = lambda self, goal: None\n"
         "RealGestures.meant = property(lambda self: None, lambda self, pid: None)\n")


@pytest.fixture(scope="module", params=[True, False], ids=["looks", "does-NOT-look"])
def rig(request, runtime, tmp_path_factory):
    folder = tmp_path_factory.mktemp("copy")
    code, arm = folder / "code", folder / "arm"
    shutil.copytree(ROOT / "labhand" / "desktop", code, ignore=shutil.ignore_patterns("__pycache__"))
    with open(code / "real_engine.py", "a") as f:
        f.write(STEP.replace("ARM", repr(str(arm))))
    if not request.param:
        with open(code / "real_gestures.py", "a") as f:
            f.write(BLIND)
    with Rig(runtime, code=str(code)) as r:
        r.looks, r.arm, r.pids = request.param, arm, []
        yield r


@pytest.fixture(autouse=True)
def ended(rig):
    yield
    for pid in rig.pids:
        rig.stage.end(pid)
    del rig.pids[:]


def opened(rig, tmp_path, *what, app="log_app.py"):
    """The program that is meant; its log, and a point in its empty part."""
    log = tmp_path / f"sheet-{len(rig.pids)}.jsonl"
    pid, window = rig.run(app, log, "sheet", *what)
    rig.pids.append(pid)
    assert rig.focused(pid)
    time.sleep(0.5)
    w = next(w for w in rig.windows() if w["id"] == window)
    return log, w, w["x"] + 200, w["y"] + w["height"] - 120


def in_step(rig, tmp_path, method, values, place, over, do, *what, half=0, after=False):
    """Do it while the other window opens at that input; the answer, and what the other one got."""
    for i in range(FALSE_STOPS):
        log = tmp_path / f"other-{i}.jsonl"
        go = rig.arm.with_name("arm.go")
        go.unlink(missing_ok=True)
        pid = rig.stage.run(PYTHON, ROOT / "tests/desktop/log_app.py", log, "other", "button", f"when={go}", *what)
        rig.pids.append(pid)
        time.sleep(0.8)
        rig.arm.write_text(json.dumps({"method": method, "values": values, "place": place, "over": over, "half": half,
                                       "after": after}))
        r = do()
        rig.arm.unlink(missing_ok=True)
        time.sleep(0.3)
        if "user active" not in r["reason"]:
            assert events(log, "open"), r
            got = events(log, *INPUT, "release", "up")
            print(f"looks {rig.looks}: {r['status']}, {r['reason']} | the other window got", [e[1:] for e in got])
            return r, got
        rig.stage.end(pid)                 # on a busy machine our own input can be taken for the user's
        assert until(lambda: not any(w["pid"] == pid for w in rig.windows()), 10)
    pytest.fail(f"always {r}")


def told(rig, r, *words):
    if rig.looks:
        assert r["status"] == "refused" and "another program" in r["reason"] and "'other'" not in r["reason"], r
        assert all(w in r["reason"] for w in words), r
    else:
        assert r["status"] in ("confirmed", "unverified"), r


@pytest.mark.parametrize("covered", [False, True], ids=["beside", "covered"])
@pytest.mark.parametrize("name", ["click", "drag"])
def test_a_press_in_step(rig, tmp_path, name, covered):
    log, w, x, y = opened(rig, tmp_path)
    place = [w["x"] - 20, w["y"] - 40, w["width"] + 60, w["height"] + 80] if covered else [x - 60, y - 60, 500, 400]
    args = ("", x, y) if name == "click" else (x, y, x + 150, y + 30)
    r, got = in_step(rig, tmp_path, "NotifyPointerButton", [272, True], place, [x, y], lambda: rig.act(name, *args))
    told(rig, r, "may have got the last input")
    assert not [e for e in got if e[1] == "clicked"]
    if rig.looks:      # the way back at most, or to the top bar, not the whole drag
        assert len([e for e in got if e[1] == "drag"]) <= 1, got


@pytest.mark.parametrize("covered", [False, True], ids=["beside", "covered"])
def test_a_drag_and_drop_drops_nothing_in_a_window_that_opens(rig, tmp_path, covered):
    log, w, x, y = opened(rig, tmp_path, "source")
    # it lies over the goal and comes half way; over the start and all of the first window too, or not
    place = [max(w["x"] - 20, 0), max(w["y"] - 40, 40), w["width"] + 60, w["height"] + 80] if covered else \
        [x + 60, y - 30, 500, 400]
    r, got = in_step(rig, tmp_path, "NotifyPointerMotionAbsolute", [], place, [x + 150, y + 30],
                     lambda: rig.act("drag", x, y, x + 200, y + 40), "drop", half=x + 100)
    assert events(log, "taken")
    told(rig, r, "while a button was held")
    assert "may have been dropped" not in r["reason"], r
    assert bool(dropped(got)) != rig.looks, got


def test_a_full_screen_window_leaves_no_free_place_and_the_answer_says_so(rig, tmp_path):
    log, w, x, y = opened(rig, tmp_path, "source")
    r, got = in_step(rig, tmp_path, "NotifyPointerMotionAbsolute", [], [0, 0, *SCREEN], [x + 150, y + 30],
                     lambda: rig.act("drag", x, y, x + 200, y + 40), "drop", "full", half=x + 100)
    print("dropped", dropped(got))
    assert events(log, "taken")
    told(rig, r, "something may have been dropped on a new window of another program")


def dropped(got):
    """Its field takes a drop itself, and then has the text."""
    return [e for e in got if e[1] == "dropped" or e[1] == "text" and e[2]]


@pytest.mark.parametrize("kind", ["window", "terminal"])
def test_a_window_that_opens_after_the_last_movement_gets_no_drop(rig, tmp_path, kind):
    """In the pause before the button is let go."""
    log, w, x, y = opened(rig, tmp_path, "source")
    r, got = in_step(rig, tmp_path, "NotifyPointerMotionAbsolute", [], [x + 60, y - 30, 500, 400], [x + 200, y + 40],
                     lambda: rig.act("drag", x, y, x + 200, y + 40), "drop", *["pty"] * (kind == "terminal"),
                     half=x + 199, after=True)
    assert events(log, "taken")
    told(rig, r, *["a terminal"] * (kind == "terminal"))
    assert bool(dropped(got)) != rig.looks, got


def test_a_window_that_opens_in_step_with_the_drop_is_told(rig, tmp_path):
    """After the last question: it cannot be kept from the drop, but the answer says so."""
    log, w, x, y = opened(rig, tmp_path, "source")
    r, got = in_step(rig, tmp_path, "NotifyPointerButton", [272, False], [x + 60, y - 30, 500, 400], [x + 200, y + 40],
                     lambda: rig.act("drag", x, y, x + 200, y + 40), "drop")
    assert events(log, "taken")
    told(rig, r, "may have got the last input")


def test_a_scroll_ends_at_the_step_that_another_window_got(rig, tmp_path):
    log, w, x, y = opened(rig, tmp_path)
    r, got = in_step(rig, tmp_path, "NotifyPointerAxisDiscrete", [], [x - 60, y - 60, 500, 400], [x, y],
                     lambda: rig.act("scroll", x=x, y=y, down=4))
    told(rig, r, "may have got the last input")
    # the wheel's first step can be lost to a window that has just come up
    assert len(events(tmp_path / "other-0.jsonl", "scroll")) <= (1 if rig.looks else 4)


def test_another_program_between_two_clicks_does_not_get_the_second(rig, tmp_path):
    for i in range(1 if rig.looks else 4):     # without the look: a click can be lost to a window that has just come up
        folder = tmp_path / str(i)
        folder.mkdir()
        log, w, x, y = opened(rig, folder)
        r, got = in_step(rig, folder, "NotifyPointerButton", [272, False], [x - 60, y - 60, 500, 400], [x, y],
                         lambda: rig.act("click", "", x, y, count=2), after=True)
        told(rig, r, "came to lie there", "1 of 2 clicks went out")
        assert len(events(log, "press")) == 1
        pressed = [e for e in got if e[1] == "press"]
        if pressed:
            break
        for pid in rig.pids:
            rig.stage.end(pid)
        del rig.pids[:]
    assert bool(pressed) != rig.looks, got


@pytest.mark.parametrize("what, args, sent, said", [
    ("click", {"count": 2}, ["NotifyPointerButton", 272, False], "1 of 2 clicks went out"),
    ("scroll", {"down": 4}, ["NotifyPointerAxisDiscrete", 0, 1], "1 of 4 wheel steps went out")])
@pytest.mark.parametrize("kind", ["window", "asks"])
def test_a_window_of_its_own_program_between_two_steps_gets_nothing(rig, tmp_path, what, args, sent, said, kind):
    """asks: it is a dialog."""
    if not rig.looks:
        pytest.skip("the rule for dialogs is another one")
    go, hit = (rig.arm.with_name("arm" + end) for end in (".go", ".hit"))
    for _ in range(FALSE_STOPS):
        go.unlink(missing_ok=True)
        hit.unlink(missing_ok=True)
        log, w, x, y = opened(rig, tmp_path, "opens", "first", "wide", kind, f"after={go}")
        rig.arm.write_text(json.dumps({"own": sent, "method": "", "values": []}))
        r = rig.act(what, "", x, y, **args)
        rig.arm.unlink(missing_ok=True)
        if "user active" not in r["reason"]:
            break
        rig.stage.end(rig.pids[-1])
    time.sleep(0.3)
    print(r["status"], r["reason"], [e[1:] for e in events(log)])
    assert r["status"] == "refused" and said in r["reason"] and hit.exists() and events(log, "own"), r
    assert ("dialog" if kind == "asks" else "another window of the same program") in r["reason"], r
    assert not events(log, "own press", "own scroll")


@pytest.mark.parametrize("size", ["small", "wide"])
def test_a_dialog_of_its_own_program_that_opens_in_a_drag_gets_no_drop(rig, tmp_path, size):
    """A wide one covers all of the program's window."""
    if not rig.looks:
        pytest.skip("the rule for dialogs is another one")
    go, hit = (rig.arm.with_name("arm" + end) for end in (".go", ".hit"))
    for _ in range(FALSE_STOPS):
        go.unlink(missing_ok=True)
        hit.unlink(missing_ok=True)
        log, w, x, y = opened(rig, tmp_path, "source", "opens", "asks", size, f"after={go}")
        rig.arm.write_text(json.dumps({"method": "", "gap": "still", "half": x + 50}))
        r = rig.act("drag", x, y, x + 200, y + 40)
        rig.arm.unlink(missing_ok=True)
        if "user active" not in r["reason"]:
            break
        rig.stage.end(rig.pids[-1])
    time.sleep(0.5)
    print(r["status"], r["reason"], [e[1:] for e in events(log)])
    assert r["status"] == "refused" and "dialog" in r["reason"] and hit.exists() and events(log, "own"), r
    assert not events(log, "dropped")


def test_one_key_in_step(rig, tmp_path):
    log, w, x, y = opened(rig, tmp_path)
    r, got = in_step(rig, tmp_path, "NotifyKeyboardKeysym", [0xff51, True], [w["x"], w["y"], 500, 400], [x, y],
                     lambda: rig.act("key", "Left"))
    told(rig, r, "may have got the last input")
    assert len([e for e in got if e[1] == "key"]) <= 1 and not [e for e in got if e[1] == "text"]


def test_typing_in_step(rig, tmp_path):
    """No character is sent as a key. Where text has to be pasted, Ctrl+V can arrive, not the text."""
    log, w, x, y = opened(rig, tmp_path, "bare")
    r, got = in_step(rig, tmp_path, "NotifyKeyboardKeysym", [ord("v"), True], [w["x"], w["y"], 500, 400], [x, y],
                     lambda: rig.act("type", "một hai ba " * 9))
    assert r["status"] == "refused", r     # without the look the text is held back when the other window asks for it
    assert ("may have got the last input" in r["reason"]) == rig.looks, r
    assert not [e for e in got if e[1] == "text" and e[2]] and not [e for e in got if e[1] == "pasted" and e[2]], got


HAS_QT = subprocess.run([PYTHON, "-c", "import PyQt6.QtWidgets"], capture_output=True, timeout=60).returncode == 0


@pytest.mark.parametrize("what", ["drag", "source"])
@pytest.mark.parametrize("app", ["log_app.py", pytest.param("qt_app.py", marks=pytest.mark.skipif(
    not HAS_QT, reason="no PyQt6 for the system's Python"))])
def test_a_drag_that_opens_a_window_of_its_own_program_goes_on(rig, tmp_path, app, what):
    if not rig.looks:
        pytest.skip("nothing is refused there")
    log, w, x, y = opened(rig, tmp_path, "opens", what, app=app)
    r = rig.act("drag", x, y, x + 200, y + 40)
    time.sleep(0.5)
    print(app, what, r["status"], r["reason"], [e[1:] for e in events(log)][-8:])
    if "user active" in r["reason"]:
        pytest.skip(r["reason"])
    assert events(log, "own") and r["status"] in ("confirmed", "unverified"), (r, events(log))
    if what == "source":
        assert events(log, "dropped"), events(log)


@pytest.mark.parametrize("gap", ["list", "still"])
def test_a_window_of_its_own_program_between_two_questions(rig, tmp_path, gap):
    """After the shell told its windows, and right before the last question: the drag goes on there too."""
    if not rig.looks:
        pytest.skip("nothing is refused there")
    go, hit = (rig.arm.with_name("arm" + end) for end in (".go", ".hit"))
    for _ in range(FALSE_STOPS):
        go.unlink(missing_ok=True)
        hit.unlink(missing_ok=True)
        log, w, x, y = opened(rig, tmp_path, "opens", f"after={go}")
        rig.arm.write_text(json.dumps({"method": "", "gap": gap, "half": x + 50}))
        r = rig.act("drag", x, y, x + 200, y + 40)
        rig.arm.unlink(missing_ok=True)
        if "user active" not in r["reason"]:
            break
        rig.stage.end(rig.pids[-1])
    time.sleep(0.3)
    print(gap, r["status"], r["reason"], [e[1:] for e in events(log)][-6:])
    assert hit.exists() and events(log, "own"), r
    assert r["status"] in ("confirmed", "unverified") and events(log, "drag")[-1][2:] == [200, 40], (r, events(log))
