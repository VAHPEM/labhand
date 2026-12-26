"""A real hidden session, driven over MCP: it works, it is apart from everything else, and its failures are answers."""
import os
import signal
import subprocess
import time

import pytest

from client import APP, DECOYS, Server, family, received, start_time, until


@pytest.fixture(scope="module")
def form(shared, tmp_path_factory):
    """(server, state file, pid) of the test program, open for the whole module."""
    state = tmp_path_factory.mktemp("form") / "state.json"
    return shared, state, shared.open_form(state)


def test_text_and_press_reach_the_program(form):
    s, state, pid = form
    r = s.call("ui_tree")
    assert r["status"] == "confirmed" and 'button "Press me"' in r["tree"] and 'text box "Name field"' in r["tree"]
    text = "Tiếng Việt: Nguyễn Đặng Thuở ấy"
    ref = s.ref("text box", "Name field")
    r = s.call("ui_set_text", ref=ref, text=text)
    assert r["status"] == "confirmed" and r["text"] == text
    assert until(lambda: received(state)["text"] == text, 5)
    assert s.call("ui_set_text", ref=ref, text="ở ", mode="insert")["status"] == "confirmed"
    assert until(lambda: sorted(received(state)["text"]) == sorted(text + "ở "), 5)
    clicks = received(state)["clicks"]
    r = s.call("ui_act", ref=s.ref("button", "Press me"))
    assert r["ok"] and r["status"] == "unverified"     # the button does not change: only the program knows
    assert until(lambda: received(state)["clicks"] == clicks + 1, 5)


def test_a_change_of_the_node_confirms_an_action(form):
    s, state, _ = form
    was = received(state)["held"]
    r = s.call("ui_act", ref=s.ref("toggle button", "Hold"))
    assert r["status"] == "confirmed" and "pressed" in r["changed"]
    assert until(lambda: received(state)["held"] is not was, 5)


def test_the_tree_is_short_and_says_what_it_leaves_out(form):
    s, _, pid = form
    r = s.call("ui_tree", app=str(pid))
    assert len(r["tree"]) < 1500 and r["off_view"] > 100 and "Row 150" not in r["tree"]
    assert 'Fixed field" = "fixed" [read-only]' in r["tree"] and '"Off" [disabled]' in r["tree"]
    cut = s.call("ui_tree", max_nodes=3)
    assert cut["nodes"] == 3 and cut["missing"] == r["nodes"] - 3 and str(cut["missing"]) in cut["tree"]
    row = s.call("ui_find", name="row 150")["nodes"]
    assert [n["name"] for n in row] == ["Row 150"] and "off-view" in row[0]["states"]
    assert set(row[0]) == {"ref", "role", "name", "app", "states"}


def test_a_password_is_not_shown(form):
    s, state, _ = form
    r = s.call("ui_set_text", ref=s.ref("text box", "Secret field"), text="gehéim")
    assert r["ok"] and r["status"] == "unverified" and "gehéim" not in str(r)
    assert until(lambda: received(state)["secret"] == "gehéim", 5)
    assert "gehéim" not in s.call("ui_tree")["tree"]


def test_what_cannot_be_done_is_refused(form):
    s, _, _ = form
    for tool, args in (("ui_set_text", {"ref": s.ref("text box", "Fixed field"), "text": "x"}),
                       ("ui_set_text", {"ref": s.ref("button", "Press me"), "text": "x"}),
                       ("ui_act", {"ref": s.ref("button", "Off")}),
                       ("ui_act", {"ref": s.ref("button", "Press me"), "action": "fly"}),
                       ("ui_act", {"ref": s.ref("checkbox", "Agree")}),
                       ("ui_act", {"ref": "zz9"}), ("ui_tree", {"app": "no such program"}),
                       ("app_open", {"argv": ["/no/such/program"]})):
        r = s.call(tool, **args)
        assert not r["ok"] and r["status"] == "refused", (tool, args, r)


def test_a_program_that_fails_is_an_answer_with_its_output(shared):
    r = shared.call("app_open", argv=["/bin/sh", "-c", "echo broken here; exit 7"], wait_s=60)
    assert not r["ok"] and r["exit"] == 7 and "broken here" in r["output"]
    r = shared.call("app_open", argv=["/bin/sleep", "600"], wait_s=1)
    assert not r["ok"] and r["status"] == "unverified" and r["exit"] is None


def late_form(s, folder, title):
    """Start the test program behind the caller's back: it opens its window once `folder`/go exists."""
    r = s.call("app_open", argv=["/bin/sh", "-c", 'until [ -e "$1/go" ]; do sleep 0.05; done; '
                                 'exec /usr/bin/python3 "$2" "$1/state.json" "$3"', "sh", str(folder), str(APP), title],
               wait_s=0)
    assert not r["ok"] and r["status"] == "unverified" and r["exit"] is None
    return r["pid"]


def test_the_window_of_another_program_does_not_confirm(shared, tmp_path):
    s, waits = shared, 'until [ -e "$1/state.json" ]; do sleep 0.05; done; sleep 1; echo mine; exit "$2"'
    for title, argv, wait_s, ok, code in (
            ("late-0", ["/bin/sleep", "600"], 15, False, None),
            ("late-1", ["/bin/sh", "-c", waits, "sh", "HERE", "7"], 60, False, 7),
            ("late-2", ["/bin/sh", "-c", waits, "sh", "HERE", "0"], 100, True, 0)):
        here = tmp_path / title
        here.mkdir()
        other = late_form(s, here, title)
        (here / "go").touch()
        began = time.monotonic()
        r = s.call("app_open", argv=[str(here) if a == "HERE" else a for a in argv], wait_s=wait_s)
        assert (r["ok"], r["status"], r["exit"]) == (ok, "unverified", code), r
        assert [(w["title"], w["pid"]) for w in r["windows"]] == [(title, other)] and r["pid"] != other, r
        assert "other processes" in r["reason"] and (code is None or "mine" in r["output"])
        assert code is None or time.monotonic() - began < wait_s - 10      # it does not wait to the end
        os.kill(other, signal.SIGKILL)
        assert until(lambda: title not in str(s.call("desktop_status")), 20)


def test_the_window_of_a_child_confirms(shared, tmp_path):
    r = shared.call("app_open", argv=["/bin/sh", "-c", '/usr/bin/python3 "$1" "$2" child; true', "sh", str(APP),
                                      str(tmp_path / "state.json")], wait_s=60)
    assert r["status"] == "confirmed" and r["windows"][0]["title"] == "child" and r["windows"][0]["pid"] != r["pid"]
    os.kill(r["windows"][0]["pid"], signal.SIGKILL)


def test_a_second_start_keeps_the_session(form):
    s, _, _ = form
    assert s.call("desktop_start")["started"] is False
    r = s.call("desktop_start", width=1000)
    assert not r["ok"] and "desktop_stop" in r["reason"]
    assert any(w["title"] == "form" for w in s.call("desktop_status")["windows"]) and len(s.sessions()) == 1


def test_stale_refs_and_dead_programs(shared, tmp_path):
    s, state = shared, tmp_path / "state.json"
    pid = s.open_form(state, "short-lived")
    gone, field, leave = (s.ref(role, name, pid) for role, name in
                          (("button", "Press me"), ("text box", "Name field"), ("button", "Quit")))
    s.call("ui_act", ref=s.ref("button", "Remove it", pid))
    r = s.call("ui_act", ref=gone)
    assert not r["ok"] and r["status"] == "refused" and "stale ref" in r["reason"]
    s.call("ui_act", ref=leave)                        # the program ends inside this call
    assert until(lambda: str(pid) not in str(s.call("desktop_status")), 20)
    r = s.call("ui_set_text", ref=field, text="x")
    assert not r["ok"] and "has ended" in r["reason"]
    r = s.call("ui_tree", app=str(pid))
    assert not r["ok"] and "no program" in r["reason"]


def test_a_program_that_hangs_does_not_hang_the_call(shared, tmp_path):
    s = shared
    pid = s.open_form(tmp_path / "state.json", "hanging")
    field = s.ref("text box", "Name field", pid)
    os.kill(pid, signal.SIGSTOP)
    began = time.monotonic()
    r = s.call("ui_set_text", ref=field, text="x")
    assert not r["ok"] and "did not answer" in r["reason"]
    r = s.call("ui_tree")
    assert r["status"] == "unverified" and "no answer" in r["reason"]
    assert time.monotonic() - began < 30
    os.kill(pid, signal.SIGKILL)
    assert until(lambda: not start_time(pid), 20)


def test_status_says_when_a_program_does_not_answer(shared, tmp_path):
    s = shared
    pid = s.open_form(tmp_path / "state.json", "stopped")
    assert s.call("desktop_status")["status"] == "confirmed"
    os.kill(pid, signal.SIGSTOP)
    try:
        r = s.call("desktop_status")
        assert r["ok"] and r["running"] and r["status"] == "unverified" and str(pid) in r["reason"], r
        assert "stopped" in str(r["windows"])          # the shell knows the window without its program
        other = s.open_form(tmp_path / "other.json", "beside")     # a program that hangs stops no other
        os.kill(other, signal.SIGKILL)
    finally:
        os.kill(pid, signal.SIGKILL)
    assert until(lambda: s.call("desktop_status")["status"] == "confirmed", 20)


def test_an_old_window_of_a_silent_program_is_not_new(shared, tmp_path):
    s = shared
    pid = s.open_form(tmp_path / "state.json", "old window")
    os.kill(pid, signal.SIGSTOP)
    try:
        assert "silent" not in s.call("desktop_status")
        # it opens nothing, but the other program answers again meanwhile
        r = s.call("app_open", argv=["/bin/sh", "-c", 'kill -CONT "$1"', "sh", str(pid)], wait_s=8)
        assert (r["ok"], r["status"], r["exit"], r["windows"]) == (False, "unverified", 0, []), r
        assert f"windows of pid {pid} are left out" in r["reason"] and "silent" not in r, r
        assert "old window" in str(s.call("desktop_status")["windows"])
    finally:
        os.kill(pid, signal.SIGKILL)
    assert until(lambda: "old window" not in str(s.call("desktop_status")), 20)


def test_nothing_of_the_real_session_is_inside(form):
    s, _, _ = form
    base = s.folder / s.sessions()[0]
    inside = [p for p in family(s.p.pid) if p != s.p.pid]
    assert len(inside) > 8
    names = set()
    for pid in inside:
        try:
            raw = open(f"/proc/{pid}/environ", "rb").read()
        except OSError:                                # it ended meanwhile (one that is ending hides it too), or it
            if start_time(pid):                        # is the document portal's mount helper, a setuid program
                comm = open(f"/proc/{pid}/comm").read().strip()
                assert comm == "fusermount3" or until(lambda: not start_time(pid), 10), comm
            continue
        env = dict(x.split(b"=", 1) for x in raw.split(b"\0") if b"=" in x)
        for key, value in DECOYS.items():
            assert value.encode() not in b"\0".join(env.values()), (pid, key)
        if b"LABHAND_HIDDEN" in env:
            assert env[b"HOME"].startswith(os.fsencode(base)) and env[b"XDG_RUNTIME_DIR"] == os.fsencode(base / "run")
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                names.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
            except OSError:
                pass
    assert not [n for n in names if n.startswith(("/dev/snd", "/dev/video", "/dev/input"))]


def test_no_socket_leads_out(form):
    """Every socket a program of the session holds ends in the session's own folder or has no name."""
    s, _, _ = form
    base, ours, peers, path_of = str(s.folder / s.sessions()[0]), family(s.p.pid), {}, {}
    out = subprocess.run(["ss", "-xpnH"], capture_output=True, text=True, timeout=30).stdout
    for line in out.splitlines():
        kind, _state, _r, _w, path, inode, _peer, peer_inode, *users = line.split(None, 8)
        path_of[inode] = path
        if any(f"pid={pid}," in "".join(users) for pid in ours):
            peers[inode] = peer_inode
    assert len(peers) > 20
    leads = {path_of.get(p, "*") for p in peers.values()} | {path_of[i] for i in peers}
    foreign = [p for p in leads if p.startswith(("/", "@")) and not p.startswith(base) and "/run/systemd/" not in p]
    assert not foreign


def test_two_servers_do_not_touch_each_other(form, tmp_path):
    s, state, pid = form
    with Server(s.runtime) as other:
        assert other.call("desktop_start")["started"]
        assert len(s.sessions()) == 2
        assert other.call("ui_tree")["tree"] == ""
        ref = s.ref("button", "Press me")
        assert not other.call("ui_act", ref=ref)["ok"]
        other.open_form(tmp_path / "other.json", "other")
        assert "other" not in str(s.call("desktop_status")["windows"])
        assert other.call("desktop_stop")["status"] == "confirmed"
        assert len(s.sessions()) == 1
    clicks = received(state)["clicks"]
    assert s.call("ui_act", ref=ref)["ok"] and until(lambda: received(state)["clicks"] == clicks + 1, 5)
