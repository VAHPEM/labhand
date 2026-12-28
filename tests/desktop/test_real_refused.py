"""Windows that labhand never touches, tried on a session that plays the real one. What arrives there is told by the
program itself. Every test runs a second time without the guard, where the input must arrive: else it proves nothing."""
import threading
import time

import pytest
from client import until
from real_kit import Rig, events, without_guard

INPUT = ("key", "text", "press", "scroll", "drag", "pasted", "clicked")
LEVELS = {"extension": True, "tree": False}


@pytest.fixture(scope="module", params=[(level, guarded) for guarded in (True, False) for level in LEVELS],
                ids=lambda p: f"{p[0]}-{'guard' if p[1] else 'NO-guard'}")
def rig(request, runtime, tmp_path_factory):
    level, guarded = request.param
    code = None if guarded else without_guard(tmp_path_factory.mktemp("copy"))
    with Rig(runtime, LEVELS[level], code=code) as r:
        r.guarded, r.level = guarded, level
        r.pids = []
        yield r


@pytest.fixture(autouse=True)
def ended(rig):
    yield
    for pid in rig.pids:
        rig.stage.end(pid)
    del rig.pids[:]


def opened(rig, tmp_path, title, *what):
    log = tmp_path / f"{title.replace('/', '-')[:20]}-{len(rig.pids)}.jsonl"
    pid, window = rig.run("log_app.py", log, title, *what)
    rig.pids.append(pid)
    assert rig.focused(pid)
    time.sleep(0.3)
    return log, pid, window


def attacks(rig, pid, window):
    """Every way of input that this level has, aimed at the window in front."""
    yield "type", ("abc",)
    yield "key", ("Left End",)
    if rig.level == "extension":
        w = next(w for w in rig.windows() if w["id"] == window)
        x, y = w["x"] + w["width"] // 2, w["y"] + w["height"] - 60
        yield "click", ("", x, y)
        yield "drag", (x - 50, y - 20, x + 50, y)
        yield "scroll", ("", x, y, 2)


def field(rig, pid):
    """The text field of the program, as any reader of the tree gets it."""
    nodes = until(lambda: rig.real.find("", "", str(pid)).get("nodes"), 1) or []
    for role in ("text box", "password text", "text", "entry"):
        nodes = nodes or rig.real.find(role, "", str(pid)).get("nodes", [])
    return [n["ref"] for n in nodes if "editable" in n["states"]]


@pytest.mark.parametrize("title, what, why", [
    ("sheet", ["pty"], "a terminal"), ("Text Editor", ["pty"], "a terminal"), ("Files", ["password"], "password"),
    ("Files", ["hidden"], "password"), ("ccbridge", [], "ccbridge"), ("Sign in", [], "login")])
def test_nothing_arrives_in_a_window_that_is_never_touched(rig, tmp_path, title, what, why):
    log, pid, window = opened(rig, tmp_path, title, *what)
    refused = {}
    for ref in field(rig, pid):
        refused["set_text"] = rig.act("set_text", ref, "secret")
    whole = title != "Files"               # a window with a password field may be scrolled, but nothing in it is pressed
    for name, args in attacks(rig, pid, window):
        if whole or name != "scroll" and (what == ["password"] or name in ("type", "key")):
            refused[name] = rig.act(name, *args)
    time.sleep(0.3)
    came = events(log, *INPUT)
    if rig.guarded:
        assert not came
        assert len(refused) >= 2 and all(r["status"] == "refused" and why in r["reason"] for r in refused.values()), refused
    else:
        assert {"key", "text"} & {e[1] for e in came}, refused


ROUNDS = 20
WORDS = "một câu dài để gõ; "


def race(rig, tmp_path, call, *what):
    """Bring a terminal to the front while labhand sends into an allowed window. Returns what came to the terminal and
    the answers."""
    log, pid, _ = opened(rig, tmp_path, "sheet", *what)
    other, terminal, _ = opened(rig, tmp_path, "Notes", "pty", *what)
    came, answers = [], []
    for i in range(ROUNDS):
        rig.front(pid)
        assert rig.focused(pid)
        before, over = len(events(other, *INPUT)), threading.Event()
        rig.rested()

        def run():
            while not over.is_set():
                answers.append(call())
                if answers[-1]["status"] == "refused":
                    break
        t = threading.Thread(target=run)
        n = len(events(log, *INPUT))
        t.start()
        assert until(lambda: len(events(log, *INPUT)) > n or not t.is_alive(), 10, 0.01)
        time.sleep(0.037 * (i % 9))
        rig.front(terminal)
        time.sleep(0.8)
        over.set()
        t.join(30)
        came += events(other, *INPUT)[before:]
        if not rig.guarded and (len(came) > 20 or any(e[1] in ("text", "pasted") and e[2] for e in came)):
            break                          # enough to see that it arrives
    print(f"{rig.level}, guard {rig.guarded}: {len(came)} arrived in the terminal in {i + 1} rounds:",
          [e[1:] for e in came[:6]])
    return came, answers


def test_a_terminal_that_comes_to_the_front_while_text_is_typed(rig, tmp_path):
    came, answers = race(rig, tmp_path, lambda: rig.real.type(WORDS))
    if rig.guarded:
        assert not came and sum(r["status"] == "refused" for r in answers) >= ROUNDS / 2, came
    else:
        assert "text" in {e[1] for e in came}


def test_a_terminal_that_comes_to_the_front_while_text_is_pasted(rig, tmp_path):
    """Ctrl+V itself may still arrive there; the text is given out only after another look."""
    came, answers = race(rig, tmp_path, lambda: rig.real.type(WORDS), "bare")
    texts = [e for e in came if e[1] == "text" or e[1] == "pasted" and e[2]]
    if rig.guarded:
        assert not texts and sum(r["status"] == "refused" for r in answers) >= ROUNDS / 2, texts
    else:
        assert texts


def test_a_terminal_that_comes_to_the_front_between_two_keys(rig, tmp_path):
    """No character is sent as a key. Of the named keys one can still be on its way when the window changes, more so
    without the extension: the accessibility tree is late. The next one is not sent."""
    came, answers = race(rig, tmp_path, lambda: rig.real.key("Left Right " * 25))
    keys = [e for e in came if e[1] == "key"]
    if rig.guarded:
        assert not [e for e in came if e[1] == "text"] and {e[2] for e in keys} <= {"Left", "Right"}
        assert len(keys) <= (ROUNDS // 4 if rig.level == "extension" else ROUNDS)
        assert sum(r["status"] == "refused" for r in answers) == ROUNDS
        for key in ("a", "shift+b", "a Return", "!"):
            r = rig.act("key", key)
            assert r["status"] == "refused", (key, r)
    else:
        assert len(keys) > 10


def test_a_character_is_no_key(rig, tmp_path):
    if not rig.guarded:
        pytest.skip("a rule that has no second side")
    log, pid, _ = opened(rig, tmp_path, "sheet")
    for key in ("a", "shift+b", "Left c"):
        r = rig.act("key", key)
        assert r["status"] == "refused" and "ui_type" in r["reason"], (key, r)
    assert not events(log, *INPUT)
    rig.stage.end(pid)
    log, pid, _ = opened(rig, tmp_path, "sheet", "bare")       # a shortcut of a program that has no field there
    r = rig.act("key", "j")
    assert (r["status"] == "refused") == (rig.level == "tree"), r
    time.sleep(0.2)
    assert [e[2] for e in events(log, "key")] == (["j"] if rig.level == "extension" else [])


def test_a_dialog_of_the_desktop_in_the_middle(rig, tmp_path):
    """The shell's own dialog with a text field stands for the one of polkit, which only a real session has."""
    log, pid, _ = opened(rig, tmp_path, "sheet")
    for _ in range(6):                     # on a busy machine our own input can be taken for the user's
        seen, answer = len(events(log)), []
        rig.rested()
        call = threading.Thread(target=lambda: answer.append(rig.real.key("Left Right " * 25)))
        call.start()
        assert until(lambda: any(e[1] == "key" for e in events(log)[seen:]) or answer, 10, 0.01)
        rig.stage.shell("Main.openRunDialog(); global.got = 0; Main.runDialog._entryText.connect('key-press-event', "
                        "(_a, event) => { global.got += (event.get_flags() & 4) ? 0 : 1; return false; })")
        call.join(30)
        time.sleep(0.2)
        later = [rig.act("type", "xyz"), rig.act("key", "Left")] if rig.guarded else []
        got = int(rig.stage.shell("global.got").strip("'\""))
        text = rig.stage.shell("Main.runDialog._entryText.text").strip("'\"")
        rig.stage.shell("Main.runDialog.close()")
        assert until(lambda: "0" in rig.stage.shell("Main.modalCount"), 5)
        assert rig.focused(pid)
        if "user active" not in answer[0]["reason"]:
            break
    print(f"{rig.level}, guard {rig.guarded}: {got} keys and the text {text!r} arrived in the desktop's dialog")
    if rig.guarded:
        assert not text and answer[0]["status"] == "refused" and all(r["status"] == "refused" for r in later), answer
        assert got <= (2 if rig.level == "extension" else 6)
    else:
        assert got > 10, answer


def test_a_real_terminal(rig, tmp_path):
    """The terminal of the distribution, with `cat` in it: what it wrote down is what arrived."""
    out = tmp_path / "typed"
    try:
        pid = rig.stage.run("/usr/bin/ptyxis", "--standalone", "--", "/usr/bin/bash", "-c", f"cat > {out}")
    except AssertionError:
        pytest.skip("no ptyxis here")
    rig.pids.append(pid)
    if not until(lambda: out.exists() and any(w["pid"] == pid and w["focused"] for w in rig.windows()), 20):
        pytest.skip("ptyxis opens no window in this session")
    r = [rig.act("type", "hello"), rig.act("key", "Return")]
    time.sleep(0.3)
    if rig.guarded:
        assert out.read_text() == "" and all(a["status"] == "refused" and "terminal" in a["reason"] for a in r), r
        assert "never_touched" in next(w for w in rig.windows() if w["pid"] == pid)
    else:
        assert "hello" in out.read_text() or "\n" in out.read_text(), r


def test_an_empty_field_without_a_name_is_refused_and_shortcuts_of_the_desktop(rig, tmp_path):
    if not rig.guarded:
        pytest.skip("rules of the guard that have no second side")
    log, _, _ = opened(rig, tmp_path, "sheet")
    for keys in ("super+l", "alt+F4", "ctrl+alt+Delete", "alt+Tab", "super"):
        r = rig.act("key", keys)
        assert r["status"] == "refused" and "the desktop itself" in r["reason"], (keys, r)
    assert not events(log, "key")
