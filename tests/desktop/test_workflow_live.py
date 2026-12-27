"""Workflows in a real hidden session: done by hand once, saved, and replayed in fresh sessions with other values."""
import json
import os
import pathlib
import time

import pytest

from client import Server, received, until

FLOW_APP = pathlib.Path(__file__).with_name("flow_app.py")
ROUNDS = int(os.environ.get("LABHAND_WORKFLOW_ROUNDS", "1"))       # more for a count of many replays
CODE = "gehéim-77"


def customers(s, record):
    r = s.call("app_open", argv=["/usr/bin/python3", str(FLOW_APP), str(record)], wait_s=60)
    assert r["status"] == "confirmed", r


def by_hand(s, record):
    """The job, without a click by ref: that needs many pictures in time, which a busy machine does not give."""
    customers(s, record)
    good = [s.call("ui_set_text", ref=s.ref("text box", "Customer"), text="Ann Lee"),
            s.call("ui_key", keys="Tab"), s.call("ui_type", text="for Ann Lee"),
            s.call("ui_key", keys="Ctrl+A"), s.call("ui_type", text="note: Ann Lee"),
            s.call("ui_key", keys="Tab"), s.call("ui_type", text=CODE), s.call("ui_key", keys="Tab space")]
    deletes = s.call("ui_find", role="button", name="Delete")["nodes"]
    good += [s.call("ui_act", ref=deletes[1]["ref"]), s.call("ui_act", ref=s.ref("button", "Save"))]
    window = s.windows()[0]
    good.append(s.call("window_do", window=window["id"], action="move", x=30, y=40))
    assert all(r["ok"] for r in good), good
    assert not s.call("ui_act", ref="zz9")["ok"]       # what failed is no step
    assert until(lambda: received(record)["saved"], 10)


@pytest.fixture(scope="module")
def flow(runtime, tmp_path_factory):
    """(the saved file, its data, the answer of workflow_save)."""
    folder = tmp_path_factory.mktemp("flow")
    with Server(runtime) as s:
        assert s.call("desktop_start")["status"] == "confirmed"
        by_hand(s, folder / "record.json")
        told = received(folder / "record.json")
        assert told["saved"] == [["Ann Lee", "note: Ann Lee", True]] and told["deleted"] == ["Row Bob"], told
        assert told["secret"] == CODE
        path = folder / "flow.json"
        answer = s.call("workflow_save", path=str(path), title="Add a customer",
                        params={"customer": "Ann Lee", "record": str(folder / "record.json")})
    return path, json.loads(path.read_text(encoding="utf-8")), answer


def changed(flow, folder, change):
    """A copy of the file with something else in it."""
    data = json.loads(json.dumps(flow[1]))
    change(data)
    path = folder / "changed.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def replay(s, path, record, how="", customer="Nguyễn Thị Thuở Đặng", **more):
    if how:
        pathlib.Path(f"{record}.how").write_text(how)
    return s.call("workflow_run", path=str(path), params={"customer": customer, "secret_1": "mật ong",
                                                          "record": str(record)}, **more)


def test_a_session_begun_by_a_replay(flow, runtime, tmp_path):
    """The list of steps belongs to one session: none of the ended one, no folder of either, no password of before."""
    def folder():
        return str(next((runtime / "labhand-desktop").glob("s-*")))
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        customers(s, tmp_path / "old.json")
        first = folder()
        assert s.call("ui_set_text", ref=s.ref("text box", "Note"), text="of the old session")["ok"]
        assert s.call("ui_set_text", ref=s.ref("text box", "Code word"), text=CODE)["ok"]
        assert s.call("desktop_stop")["status"] == "confirmed"
        assert replay(s, flow[0], tmp_path / "new.json")["ok"]
        second, path = folder(), tmp_path / "saved.json"
        r = s.call("workflow_save", path=str(path), title="nothing by hand")
        assert r["status"] == "refused" and "a replay ran" in r["reason"] and not path.exists(), r
        words = f"{second}/run {first}/run {CODE} mật ong"
        assert first != second and s.call("ui_set_text", ref=s.ref("text box", "Note"), text=words)["ok"]
        r = s.call("workflow_save", path=str(path), title="one step by hand")
    text = path.read_text(encoding="utf-8")
    assert r["status"] == "unverified" and "a replay ran before step 1" in r["reason"], r
    assert [x["tool"] for x in json.loads(text)["steps"]] == ["ui_set_text"] and "{{session}}/run" in text, text
    assert not any(x in text for x in (first, second, CODE, "mật ong", "old session")), text


def test_a_replay_while_the_screen_is_recorded(flow, runtime, tmp_path):
    """The video goes on over the whole replay and leaves it right; neither tool becomes a step."""
    record, video = tmp_path / "r.json", tmp_path / "replay.webm"
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        assert s.call("record_start", max_seconds=300, fps=5, save_to=str(video))["ok"]
        r = replay(s, flow[0], record)
        assert r["ok"] and len(r["steps"]) == 13, r
        assert s.call("desktop_status")["recording"] == "running"
        done = s.call("record_stop")
        assert done["status"] == "confirmed" and video.stat().st_size and done["seconds"] >= r["seconds"] - 1, (done, r)
        saved = s.call("workflow_save", path=str(tmp_path / "s.json"), title="only the start was by hand")
        assert saved["steps"] == ["1 desktop_start"] and "a replay ran after the last step" in saved["reason"], saved
    told = received(record)
    assert told["saved"] and told["wrong"] == 0 and told["secret"] == "mật ong", told


def step_of(flow, tool, nth=0):
    return [n for n, s in enumerate(flow[1]["steps"], 1) if s["tool"] == tool][nth]


def test_the_file_is_readable_and_holds_no_secret(flow):
    path, data, answer = flow
    text = path.read_text(encoding="utf-8")
    assert answer["status"] == "confirmed" and answer["without_value"] == ["secret_1"], answer
    assert CODE not in text and "Ann Lee" not in json.dumps(data["steps"]) and "Row Bob" in text
    assert str(FLOW_APP.home()) not in text and "labhand-desktop/s-" not in text
    assert not any(ref in text for ref in ('"ref"', '"a1"')) and path.stat().st_mode & 0o077 == 0
    assert [s["tool"] for s in data["steps"]][:3] == ["desktop_start", "app_open", "ui_set_text"]
    assert len(data["steps"]) == 13


def test_a_replay_in_a_fresh_session_with_other_values(flow, runtime, tmp_path):
    names = ["Nguyễn Thị Thuở Đặng", "Ünal {{x}} & Söhne", "Bob"]
    for i in range(ROUNDS):
        name, record = names[i % 3], tmp_path / f"r{i}.json"
        with Server(runtime) as s:
            r = replay(s, flow[0], record, customer=name)
            assert r["ok"] and len(r["steps"]) == 13 and "mật ong" not in str(r), r
            assert until(lambda: received(record)["saved"], 5)
        told = received(record)
        assert told == {"customer": name, "note": f"note: {name}", "secret": "mật ong", "agree": True,
                        "saved": [[name, f"note: {name}", True]], "deleted": ["Row Bob"], "wrong": 0}
        print(f"replay {i + 1} right: {name!r}, {r['seconds']} s")


@pytest.mark.parametrize("how, right, word", [
    ("missing", False, "no button 'Save'"), ("renamed", False, "no button 'Save'"),
    ("doubled", False, "2 of button 'Save'"), ("late", True, ""), ("slow", True, ""), ("reordered", True, "")])
def test_another_screen_is_right_or_stops(flow, runtime, tmp_path, how, right, word):
    save = step_of(flow, "ui_act", 1)
    path = changed(flow, tmp_path, lambda d: d["steps"][save - 1].update(wait_s=10 if right else 2))
    for i in range(ROUNDS):
        record = tmp_path / f"{how}{i}.json"
        with Server(runtime) as s:
            r = replay(s, path, record, how)
            until(lambda: received(record).get("saved") or not r["ok"], 10)
            told = received(record)
        assert told["wrong"] == 0 and told["deleted"] == ["Row Bob"], (r, told)
        if how == "slow" and not r["ok"]:              # its answer can come too late to be seen: then it stops
            assert r["steps"][-1]["status"] == "unverified" and r["reason"], r
        elif right:
            assert r["ok"] and [x[0] for x in told["saved"]] == ["Nguyễn Thị Thuở Đặng"], (r, told)
        else:
            assert not r["ok"] and r["stopped_at"] == save == len(r["steps"]) and word in r["reason"], r
            assert told["saved"] == [] and "Discard" in r["tree"] and r["steps"][-1]["status"] == "refused"
        print(f"{how} {i + 1}: {'right' if r['ok'] else 'stopped: ' + r['reason']}")


def test_the_only_row_left_is_another_one(flow, runtime, tmp_path):
    """The step was saved for the row of Bob, whose name now stands elsewhere in the window too."""
    delete = step_of(flow, "ui_act")
    path = changed(flow, tmp_path, lambda d: d["steps"][delete - 1].update(wait_s=1))
    with Server(runtime) as s:
        for how, deleted in ("alone", []), ("alone right", ["Row Bob"]):
            record = tmp_path / f"{how}.json"
            r = replay(s, path, record, how)
            until(lambda: received(record)["saved"] or not r["ok"], 10)  # noqa: B023 - used at once
            assert received(record)["deleted"] == deleted and r["ok"] == bool(deleted), (r, received(record))
            if not deleted:
                assert r["stopped_at"] == delete and "none of them beside 'Row Bob'" in r["reason"], r
            assert s.call("desktop_stop")["ok"]


def test_a_moved_window_and_a_point(flow, runtime, tmp_path):
    """A point goes with its window; with another size, or with something over it, it is not clicked."""
    record, path = tmp_path / "p.json", tmp_path / "point.json"
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        customers(s, record)
        window = s.windows()[0]
        place = s.picture(ref=s.ref("checkbox", "Agree"))[0]["box"]
        r = s.call("ui_click", x=place[0] + 12, y=place[1] + place[3] // 2)
        assert r["ok"] and until(lambda: received(record)["agree"], 5), r
        r = s.call("workflow_save", path=str(path), title="a point")
        point = int(r["steps"][-1].split()[0])
        for i in range(ROUNDS):
            was = received(record)["agree"]
            assert s.call("window_do", window=window["id"], action="move", x=40 + 60 * (i % 9), y=35 + 7 * i)["ok"]
            r = s.call("workflow_run", path=str(path), from_step=point)
            assert r["ok"] and until(lambda: received(record)["agree"] is not was, 5), r
        node = json.loads(path.read_text())
        want = {"app": "python3", "window": "Customers", "role": "checkbox", "name": "Agree"}
        node["steps"] = [{"tool": "ui_click", "node": want}]
        (tmp_path / "node.json").write_text(json.dumps(node))
        was = received(record)["agree"]
        r = s.call("workflow_run", path=str(tmp_path / "node.json"))
        if r["status"] == "refused":       # a busy machine leaves the click by ref no time for its pictures
            assert "does not tell the place" in r["reason"] and received(record)["agree"] is was, r
        else:
            assert r["status"] == "confirmed" and until(lambda: received(record)["agree"] is not was, 5), r
        now = received(record)
        assert s.call("window_do", window=window["id"], action="resize", width=700, height=600)["ok"]
        data = json.loads(path.read_text())
        data["steps"][-1]["wait_s"] = 0
        path.write_text(json.dumps(data))
        r = s.call("workflow_run", path=str(path), from_step=point)
        assert r["status"] == "refused" and "700x600" in r["reason"], r
        assert s.call("window_do", window=window["id"], action="resize", width=600, height=560)["ok"]
        s.call("ui_act", ref=s.ref("button", "Second window"))
        more = until(lambda: [w for w in s.windows() if w["title"] == "More"], 10)[0]
        there = s.window(window["id"])
        assert s.call("window_do", window=more["id"], action="move", x=there["x"], y=there["y"] + 60)["ok"]
        r = s.call("workflow_run", path=str(path), from_step=point)
        assert r["status"] == "refused" and "'More' is at the point" in r["reason"], r
        assert received(record) == now


def test_keys_go_only_to_the_saved_focus(flow, runtime, tmp_path):
    n = step_of(flow, "ui_type")
    path = changed(flow, tmp_path, lambda d: d["steps"][n - 1].update(wait_s=0))
    record = tmp_path / "f.json"
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        customers(s, record)
        s.call("ui_click", ref=s.ref("text box", "Customer"))
        r = replay(s, path, record, from_step=n)
        assert r["status"] == "refused" and "the focus is not on text box 'Note'" in r["reason"], r
        assert received(record)["note"] == received(record)["customer"] == ""


def test_wait_check_expect_and_two_equal_windows(flow, runtime, tmp_path):
    here = {"app": "python3", "window": "Customers"}
    save = {**here, "role": "button", "name": "Save"}

    def steps(*new):
        return changed(flow, tmp_path, lambda d: d.update(steps=list(new), params={}))
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        record = tmp_path / "w.json"
        customers(s, record)

        def run(*new):
            return s.call("workflow_run", path=str(steps(*new)))
        r = run({"tool": "wait_for", "node": save}, {"tool": "ui_act", "node": save, "expect": "unverified"},
                {"tool": "check_text", "window": here, "args": {"text": "saved"}},
                {"tool": "check_text", "node": save, "args": {"text": "Save"}})
        assert r["ok"] and [x["status"] for x in r["steps"]] == ["confirmed", "unverified", "confirmed", "confirmed"], r
        r = run({"tool": "ui_act", "node": save}, {"tool": "ui_act", "node": save})
        assert not r["ok"] and r["stopped_at"] == 1 and len(r["steps"]) == 1 and r["status"] == "unverified", r
        r = run({"tool": "check_text", "args": {"text": "saved nobody"}, "wait_s": 0})
        assert r["status"] == "refused" and "not shown" in r["reason"] and "Discard" in r["tree"], r
        assert until(lambda: len(received(record)["saved"]) == 2, 5)
        customers(s, tmp_path / "w2.json")
        r = run({"tool": "ui_act", "node": save, "expect": "unverified", "wait_s": 0})
        assert not r["ok"] and "2 of button 'Save'" in r["reason"], r
        r = run({"tool": "window_do", "window": here, "args": {"action": "close"}, "wait_s": 0})
        assert not r["ok"] and "2 of window" in r["reason"] and len(s.windows()) == 2, r


def test_stop_and_a_caller_that_gives_up_end_a_replay(flow, runtime, tmp_path):
    want = {"app": "python3", "window": "nowhere", "role": "button", "name": "x"}
    path = changed(flow, tmp_path, lambda d: d.update(params={}, steps=[
        {"tool": "wait_for", "node": want, "wait_s": 60}]))
    with Server(runtime) as s:
        assert s.call("desktop_start")["ok"]
        for end in ("cancel", "stop"):
            began = time.monotonic()
            n = s.post("tools/call", {"name": "workflow_run", "arguments": {"path": str(path)}})
            m = s.post("tools/call", {"name": "workflow_run", "arguments": {"path": str(path)}})
            assert "another workflow is still running" in s.answer((n, m))["reason"]
            n = m if s.last == n else n    # the one that runs
            if end == "cancel":
                s.write({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": n}})
                assert s.call("ui_tree")["ok"]         # it has the session again
            else:
                assert s.call("desktop_stop")["status"] == "confirmed"
            assert time.monotonic() - began < 25
