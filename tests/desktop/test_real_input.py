"""Every kind of input on a session that plays the real one, counted by the program that gets it: with the extension all
of it, without it keys and text, and pointer actions are refused. Prints the counts (-s)."""
import collections

import pytest
from client import until
from real_kit import Rig, events

N, FALSE_STOPS = 20, 6                     # so often a trial is made again when our own input was taken for the user's
WORDS = "Tiếng Việt: đường phố Nguyễn Huệ, ưỡn ẹo {n}"


def app(rig, tmp_path, *what):
    log = tmp_path / "log.jsonl"
    pid, window = rig.run("log_app.py", log, "sheet", *what)
    assert rig.focused(pid)
    yield rig, log, pid, window
    rig.stage.end(pid)
    assert until(lambda: not [w for w in rig.windows() if w["pid"] == pid], 10)


@pytest.fixture(scope="module")
def full(runtime):
    with Rig(runtime) as r:
        yield r


@pytest.fixture(scope="module")
def plain(runtime):
    with Rig(runtime, extension=False) as r:
        yield r


@pytest.fixture
def sheet(full, tmp_path):
    yield from app(full, tmp_path)


@pytest.fixture
def leaf(plain, tmp_path):
    yield from app(plain, tmp_path)


def area(rig, window):
    """A point in the empty lower part of the window."""
    w = next(w for w in rig.windows() if w["id"] == window)
    return w["x"] + w["width"] // 2, w["y"] + w["height"] - 80


def ran(answer):
    """It was sent; whether an effect was seen is another matter, as the empty part of the window shows none."""
    assert answer["status"] in ("confirmed", "unverified") and "refused" not in answer["reason"], answer
    return answer


def test_pointer_20_of_20_with_the_extension(sheet):
    rig, log, _, window = sheet
    x, y = area(rig, window)
    count, left = collections.Counter(), [FALSE_STOPS]         # so many for this whole test

    def sent(name, *args, **kw):
        """Do it, again when our own input was taken for the user's; returns how many events there were before."""
        while True:
            seen, r = len(events(log)), rig.act(name, *args, **kw)
            if r["status"] != "refused" or "user active" not in r["reason"] or not left[0]:
                ran(r)
                return seen
            left[0] -= 1
            print("false stop:", name, r["reason"])
    for i in range(N):
        for kind, name, args, want in (
                ("click", "click", {"x": x, "y": y}, ["press"]),
                ("right", "click", {"x": x, "y": y, "button": "right"}, ["press"]),
                ("double", "click", {"x": x, "y": y, "count": 2}, ["press", "press"]),
                ("scroll", "scroll", {"x": x, "y": y, "down": 2}, ["scroll"])):
            seen = sent(name, **args)
            got = until(lambda: (e := [e for e in events(log)[seen:] if e[1] in want]) and len(e) >= len(want) and e, 2)
            right = got and (kind != "right" or got[0][2] == 3) and (kind != "double" or got[-1][3] == 2)
            count[kind] += bool(right)
        seen = sent("drag", x - 100, y - 40, x + 80, y + 20)
        moved = until(lambda: (e := events(log, "drag")) and [d for d in events(log)[seen:] if d[1] == "drag"], 2)
        count["drag"] += bool(moved) and abs(moved[-1][2] - 180) < 3 and abs(moved[-1][3] - 60) < 3
    print("GTK4, with the extension:", dict(count))
    assert count == {k: N for k in ("click", "right", "double", "scroll", "drag")}
    assert len(events(log, "press")) == len(events(log, "release"))


def text_and_keys(rig, log, pid):
    count, stops, field = collections.Counter(), collections.Counter(), rig.ref("text box", "Field", pid)

    def last():
        return ([""] + [e[2] for e in events(log, "text")])[-1]
    for i in range(N):
        words = WORDS.format(n=i)
        r = rig.act("set_text", field, words)
        count["set_text"] += r["status"] == "confirmed" and bool(until(lambda: last() == words, 2))
        assert rig.act("set_text", field, "")["ok"]
        r = rig.act("type", words)
        count["type"] += r["status"] == "confirmed" and bool(until(lambda: last() == words, 2))
        for _ in range(FALSE_STOPS + 1):   # on a busy machine our own key can arrive so late that it counts as the user's
            seen = len(events(log))
            r = rig.act("key", "ctrl+a BackSpace")
            if "user active" not in r["reason"]:
                break
            stops["false stops"] += 1
        right = r["status"] != "refused" and bool(until(lambda: last() == "", 2)) and [
            e[2] for e in events(log)[seen:] if e[1] == "key"] == ["Control_L", "a", "BackSpace"]
        count["key"] += right
        if not right:
            print("missed:", i, r, events(log)[seen:])
    print(dict(stops) or "no false stop", "in", N, "trials of keys")
    return count


def test_keys_and_vietnamese_20_of_20_with_the_extension(sheet):
    count = text_and_keys(*sheet[:3])
    print("GTK4, with the extension:", dict(count))
    assert count == {"set_text": N, "type": N, "key": N}


def test_keys_and_vietnamese_20_of_20_without_it(leaf):
    count = text_and_keys(*leaf[:3])
    print("GTK4, without the extension:", dict(count))
    assert count == {"set_text": N, "type": N, "key": N}


def test_act_and_find_and_pictures_on_both_levels(full, plain, tmp_path):
    for rig in (full, plain):
        log = tmp_path / f"{rig is full}.jsonl"
        pid, window = rig.run("log_app.py", log, "button", "button")
        done = 0
        for i in range(N):
            r = rig.act("act", rig.ref("button", "Count", pid))
            done += r["ok"] and bool(until(lambda: len(events(log, "clicked")) == i + 1, 2))
        assert done == N
        r = rig.act("screenshot")
        assert r["ok"] and len(r["image"]) > 5000 and (r["width"], r["height"]) == (1280, 800), {**r, "image": ""}
        assert "path" not in r and not list(rig.stage.home.rglob("*.png"))
        r = rig.act("screenshot", window=window)
        assert r["ok"] == (rig is full), {**r, "image": ""}
        assert rig.act("tree")["ok"]
        rig.stage.end(pid)


def test_windows_20_of_20_with_the_extension(sheet):
    rig, _, _, window = sheet
    count = collections.Counter()
    for i in range(N):
        x, y = 20 + 10 * i, 40 + 5 * i
        rig.act("window_do", window, "move", x=x, y=y)
        w = next(w for w in rig.windows() if w["id"] == window)
        count["move"] += (w["x"], w["y"]) == (x, y)
        rig.act("window_do", window, "minimize")
        gone = next(w for w in rig.windows() if w["id"] == window)
        rig.act("window_do", window, "focus")
        back = next(w for w in rig.windows() if w["id"] == window)
        count["minimize and focus"] += not gone["focused"] and back["focused"]
    print("windows, with the extension:", dict(count))
    assert count == {"move": N, "minimize and focus": N}


def test_pointer_and_windows_are_refused_without_the_extension(leaf):
    rig, log, pid, window = leaf
    seen = len(events(log))
    for name, args in (("click", {"x": 300, "y": 300}), ("click", {"ref": rig.ref("text box", "Field", pid)}),
                       ("drag", {"x1": 300, "y1": 300, "x2": 400, "y2": 350}), ("scroll", {"x": 300, "y": 300, "down": 1}),
                       ("window_do", {"window": window, "action": "minimize"})):
        r = rig.act(name, **args)
        assert r["status"] == "refused" and "labhand-desktop-real install" in r["reason"], (name, r)
    assert not [e for e in events(log)[seen:] if e[1] in ("press", "scroll", "drag", "key")]


def test_text_by_the_clipboard_and_what_the_user_had_copied(full, tmp_path):
    """A program without a field that can be read: the text comes by the clipboard, and the user's own is back."""
    log = tmp_path / "log.jsonl"
    pid, _ = full.run("log_app.py", log, "canvas", "bare")
    assert full.focused(pid)
    kept = {"text/plain;charset=utf-8": "của người dùng", "text/html": "<b>của người dùng</b>"}
    full.user("copy", contents=kept)
    for i in range(N):
        words = WORDS.format(n=i)
        for _ in range(FALSE_STOPS + 1):   # Ctrl can be stopped as the user's before the text was given out
            r = full.act("type", words)
            if "user active" not in r["reason"]:
                break
        assert r["status"] == "unverified" and r["way"] == "clipboard", r      # nothing could be read back
        assert until(lambda: [e[2] for e in events(log, "pasted")] == [WORDS.format(n=k) for k in range(i + 1)], 3)
        back = full.user("clipboard")
        assert (back["text"], back["html"]) == tuple(kept.values()), (i, back)
    full.stage.end(pid)
