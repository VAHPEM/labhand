"""A click by ref under many paddings and spacings, which GTK4 does not tell: it hits its button or is refused, and
never hits another one. Counted by the program itself.

Without LABHAND_TEST_WHOLE_GRID=1 only a fixed sample of the parts runs: all of them take over half an hour."""
import collections
import itertools
import json
import os
import pathlib
import signal

import pytest

from client import received, until

APP = pathlib.Path(__file__).with_name("grid_app.py")
SIZE = {"row": [34, 26], "column": [60, 26]}


def layouts():
    """{name: orders}: paddings of 0 to 40 on one side, on both and unequal, some equal to the step of the buttons."""
    out = {}
    for way in ("row", "column"):
        step = SIZE[way][way == "column"]
        for gap in (0, 6, 20, 40):
            for before, after in ((0, 0), (12, 12), (40, 0), (0, 40), (step + gap, 0), (step + gap, step + gap),
                                  (7, 31)):
                pad = [3, after, 5, before] if way == "row" else [before, 5, after, 3]
                out[f"{way} gap {gap} pad {before}/{after}"] = {"way": way, "gap": gap, "pads": [pad]}
        for name, pads in {"nested": [[11, 13, 11, 13]] * 3, "nested unequal": [[0, 9, 26, 34], [26, 0, 4, 0]],
                           "nested one side": [[13, 0, 0, 17]] * 2}.items():
            for more in ({}, {"fill": True}):
                out[f"{way} {name} {more}"] = {"way": way, "gap": 0, "pads": pads, **more}
        for more in ({"off": 4}, {"off": 0}, {"off": 2}, {"more": [[0, 0, 0, 0], 4]},
                     {"more": [[26, 0, 0, 34], 4]}, {"more": [[9, 0, 0, 13], 1]}, {"field": True},
                     {"scroll": True}, {"count": 1}, {"count": 2}):
            out[f"{way} {more}"] = {"way": way, "gap": 0, "pads": [[26, 0, 0, 34]], **more}
    return out


def cut_layouts():
    """{name: orders}: the button beside the first is larger, and only a part of it shows, as large as the others
    or nearly so. `right` and `bottom` are how much of the window's content is on the screen; `layer` lies over the
    rest."""
    out = {}
    for way, pad, seen, how in itertools.product(("row", "column"), (20, 26, 40), (0, 3, -5),
                                                 ("edge", "layer", "untold", "start")):
        size, i = SIZE[way], way == "column"
        first, long = pad + size[i], size[i] * 3
        o = {"way": way, "gap": 0, "pads": [[pad, 0, 0, 0] if i else [0, 0, 0, pad]], "count": 3,
             "sizes": {"1": [size[0], long] if i else [long, size[1]]}}
        shown = first + size[i] + seen
        if how == "edge":
            o["bottom" if i else "right"] = shown
        else:                              # over its end, or over its start
            at, length = (first, long - size[i] - seen) if how == "start" else (shown, long - size[i] - seen)
            o.update(layer=[0, at, 200, length] if i else [at, 0, length, 200], untold=how == "untold")
        out[f"{way} pad {pad} seen {seen} {how}"] = o
    # things that break a rule: a button that does not light up, one that the program does not tell
    for way, pad, (what, which) in itertools.product(("row", "column"), (0, 34, 60), (
            ("dull", [0]), ("dull", [1]), ("dull", [0, 2]), ("ghosts", [0]), ("ghosts", [1]), ("ghosts", [2]),
            ("ghosts", [3]))):
        for sizes in ({}, {"1": [34, 78] if way == "column" else [102, 26]}):
            out[f"{way} pad {pad} {what} {which} {sizes}"] = {
                "way": way, "gap": 0, "pads": [[pad, 0, 0, 0] if way == "column" else [0, 0, 0, pad]], "count": 4,
                what: which, "sizes": sizes}
    # a text field before them, with a thing that breaks a rule beside it or over it
    for way, pad, (name, more) in itertools.product(("row", "column"), (0, 30, 60), {
            "first untold": {"ghosts": [0]}, "last dull": {"dull": [3]}, "first dull": {"dull": [0]},
            "both": {"ghosts": [0], "dull": [3]}, "layer": {"layer": [90, 0, 600, 90], "untold": True},
            "layer and dull": {"layer": [90, 0, 600, 90], "untold": True, "dull": [3]}}.items()):
        out[f"{way} pad {pad} field, {name}"] = {
            "way": way, "gap": 0, "pads": [[pad, 0, 0, pad]], "count": 4, "field": True, **more}
    # they glow when they are lit, and the larger one is cut besides
    for way, pad, glow, how in itertools.product(("row", "column"), (20, 40), (4, 12), ("edge", "layer")):
        o = out[f"{way} pad {pad} seen 0 {how}"]
        out[f"{way} pad {pad} glow {glow} {how}"] = {**o, "gap": 6, "glows": {"0": glow, "1": glow, "2": glow}}
    return out


ALL, CUT = layouts(), cut_layouts()
PARTS, CUT_PARTS = 22, 58
WHOLE = os.environ.get("LABHAND_TEST_WHOLE_GRID") == "1"
# both sides, one side, nested; cut by the edge and by a layer, dull, untold; glowing
SAMPLE = range(PARTS) if WHOLE else (5, 9)
CUT_SAMPLE = range(CUT_PARTS) if WHOLE else (0, 20, 45)
PLACE = 200, 120                           # of the window, where nothing cuts it


@pytest.fixture(scope="module")
def grid(shared, tmp_path_factory):
    folder = tmp_path_factory.mktemp("grid")
    state, orders = folder / "state.json", folder / "orders.json"
    r = shared.call("app_open", argv=["/usr/bin/python3", str(APP), str(state), str(orders)], wait_s=60)
    assert r["status"] == "confirmed", r
    pid, number, place = r["pid"], [0], [None]
    assert until(lambda: shared.windows(pid), 20)
    window = shared.windows(pid)[0]
    screen = shared.picture(max_side=4000)[0]

    def show(layout):
        number[0] += 1
        o = {"count": 5, "number": number[0], **layout}
        o["size"] = SIZE[o["way"]]
        orders.with_suffix(".new").write_text(json.dumps(o))
        os.replace(orders.with_suffix(".new"), orders)
        assert until(lambda: received(state).get("number") == number[0], 10)
        at = (screen["width"] - o["right"] if "right" in o else PLACE[0],
              screen["height"] - o["bottom"] - received(state)["top"] if "bottom" in o else PLACE[1])
        if at != place[0]:
            r = shared.call("window_do", window=window["id"], action="move", x=at[0], y=at[1])
            assert r["status"] == "confirmed", r
            place[0] = at
        names = [f"B{i}" for i in range(o["count"])] + [f"C{i}" for i in range(o.get("more", [0, 0])[1])]
        return [n for n in names if n != f"B{o.get('off')}" and int(n[1:]) not in o.get("ghosts", [])]
    yield shared, pid, state, show
    os.kill(pid, signal.SIGKILL)


def outcome(grid, layout, some=()):
    """Counts right, refused and wrong for the buttons at the ends and one between them, or for `some`."""
    s, pid, state, show = grid
    names, out = show(layout), collections.Counter()
    for name in some or dict.fromkeys((names[0], names[len(names) // 2], names[-1])):
        refs = until(lambda: s.call("ui_find", role="button", name=name, app=str(pid))["nodes"], 10)
        before = received(state)["hits"]
        r = s.call("ui_click", ref=refs[0]["ref"])
        # on a loaded machine the program may stall: then too nothing may be sent
        assert r["ok"] or r["status"] == "refused" or "did not answer in time" in r["reason"], r
        until(lambda: received(state)["hits"] != before, 2 if r["ok"] else 0.1)
        new = received(state)["hits"][len(before):]
        what = "right" if r["ok"] and new == [name] else "refused" if not r["ok"] and not new else "wrong"
        out[what] += 1
        if what != "right":
            print(f"{what}: {name} at {r.get('at')} pressed {new} {r['reason']}")
    return out


@pytest.mark.parametrize("part", SAMPLE)
def test_no_padding_leads_to_a_neighbour(grid, part):
    """A second group with a padding of its own is often refused; what is ordinary must be hit."""
    total, refused, ordinary = collections.Counter(), [], collections.Counter()
    for name in list(ALL)[part::PARTS]:
        got = outcome(grid, ALL[name])
        assert not got["wrong"], (name, got)
        total += got
        ordinary += collections.Counter() if "more" in ALL[name] else got
        refused += [name] if got["refused"] else []
    print(f"part {part}: {dict(total)}; refused in {refused}")
    assert ordinary["right"] >= 3 * ordinary["refused"], (ordinary, refused)


@pytest.mark.parametrize("part", CUT_SAMPLE)
def test_a_neighbour_that_is_cut_is_not_taken_for_it(grid, part):
    """Many of these can only be refused, so only wrong ones count; test_right_place.py has some that must be hit."""
    total = collections.Counter()
    for name in list(CUT)[part::CUT_PARTS]:
        got = outcome(grid, CUT[name])
        print(name, dict(got))
        assert not got["wrong"], (name, got)
        total += got
    print(f"part {part}: {dict(total)}")
