"""Who made a window, consent dialogs, web pages, texts that are withheld, the helper `caught`, and false stops: on a session
that plays the real one, on processes of the test's own, and with played events."""
import json
import os
import shutil
import subprocess
import time

import pytest
import test_real_ends
from client import ROOT, start_time, until
from played_window import looked
from real_kit import HERE, PYTHON, Rig, events

WAIT = "import sys, time\nprint('up', flush=True)\ntime.sleep(60)\n"
# starts what it is told, as a child, and waits; `pty`: it holds a terminal and the child leads the session in it
PARENT = """import os, pty, sys, time
if sys.argv[1] == "pty":
    pid, _ = pty.fork()
else:
    pid = os.fork()
if not pid:
    os.execv(sys.argv[2], sys.argv[2:])
print(os.getpid(), pid, flush=True)
time.sleep(60)
"""
JUDGE = """import sys
sys.path.insert(0, sys.argv[1])
import real_guard
print(real_guard.Programs(int(sys.argv[2])).refused(int(sys.argv[3])))
"""


def judged(pid):
    """What the guard says of a process; the test itself plays the session's shell, so nothing above it counts."""
    done = subprocess.run([PYTHON, "-c", JUDGE, str(ROOT / "labhand/desktop"), str(os.getpid()), str(pid)],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture
def played(tmp_path):
    """A function that starts processes one below the other; each is a script, run by a copy of Python with that name.
    Returns the process id of the last."""
    made = []

    def start(*names, way="fork"):
        (tmp_path / "parent.py").write_text(PARENT)
        (tmp_path / "editor.py").write_text(WAIT)
        exes = [named(tmp_path, name) for name in names]
        argv = [exes[-1], str(tmp_path / "editor.py")]
        for exe in reversed(exes[:-1]):
            argv = [exe, str(tmp_path / "parent.py"), way, *argv]
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, text=True, start_new_session=True)
        made.append(p)
        pid, below = p.pid, {}
        while len(below) < len(names) - 1:             # they share the output: any of them may be the first to write
            assert (line := p.stdout.readline()), names
            below.update([map(int, line.split())] if " " in line else [])
        for _ in names[:-1]:
            pid = below[pid]
        assert until(lambda: os.path.basename(os.readlink(f"/proc/{pid}/exe")) == os.path.basename(exes[-1]), 10)
        return pid
    yield start
    for p in made:
        for pid in reversed(list(test_real_ends.family(p.pid))):
            os.kill(pid, 9)
        p.wait(10)
        p.stdout.close()


def named(folder, name):
    """The system's Python under another name; "python3" is itself."""
    if name == "python3":
        return os.path.realpath(PYTHON)
    if not os.path.exists(folder / name):
        shutil.copy(os.path.realpath(PYTHON), folder / name)
    return str(folder / name)


# --- A: every process behind a window

def test_owners_a_child_of_a_refused_program_is_refused(played):
    assert "belongs to another program" in (why := judged(played("keepassxc", "python3"))) and "password manager" in why, why
    assert "terminal" in judged(played("ptyxis", "python3"))
    assert "password manager" in judged(played("bitwarden", "helper", "python3"))      # not only the next one above


def test_owners_an_ordinary_program_started_in_a_terminal_is_allowed(played):
    """The walk stops at the process that leads the session in the terminal, as a shell does."""
    assert judged(played("python3", "python3")) == ""
    assert judged(played("ptyxis", "python3", way="pty")) == ""


def test_owners_a_proxy_cannot_be_identified(tmp_path):
    p = subprocess.Popen(["/usr/bin/sleep", "60"], executable=shutil.copy("/usr/bin/sleep", tmp_path / "xdg-dbus-proxy")) \
        if not os.path.exists("/usr/bin/xdg-dbus-proxy") else subprocess.Popen(
            ["/usr/bin/xdg-dbus-proxy", "unix:path=/nonexistent", str(tmp_path / "proxy")])
    try:
        assert until(lambda: "proxy" in os.readlink(f"/proc/{p.pid}/exe"), 5)
        assert "cannot be identified" in judged(p.pid)
    finally:
        p.kill()
        p.wait()


def test_owners_a_script_with_a_general_name_is_judged_by_its_folder(tmp_path):
    exe = named(tmp_path, "electron")
    for path, why in (("bitwarden/app.asar", "password manager"), ("bitwarden/resources/main.py", "password manager"),
                      ("notes/app.asar", "")):
        script = tmp_path / path
        script.parent.mkdir(parents=True)
        script.write_text(WAIT)
        p = subprocess.Popen([exe, str(script)], stdout=subprocess.PIPE)
        try:
            p.stdout.readline()
            said = judged(p.pid)
            assert why in said if why else said == "", (path, said)
        finally:
            p.kill()
            p.wait()
            p.stdout.close()


# --- on the session

@pytest.fixture(scope="module", params=[True, False], ids=["extension", "tree"])
def rig(request, runtime):
    with Rig(runtime, extension=request.param) as r:
        r.extension, r.pids = request.param, []
        yield r


@pytest.fixture(autouse=True)
def over(request):
    yield
    if "rig" in request.fixturenames:
        rig = request.getfixturevalue("rig")
        for pid in rig.pids:
            rig.stage.end(pid)
        del rig.pids[:]


@pytest.fixture(scope="module")
def webkit():
    try:
        done = subprocess.run([PYTHON, "-c", "import gi; gi.require_version('WebKit2', '4.1')"], capture_output=True, timeout=60)
    except OSError:
        done = None
    if not done or done.returncode:
        pytest.skip("WebKitGTK 4.1 is not installed")


def page(rig, tmp_path, *what):
    """Open the program with a web page and wait until the page can be read; returns its log, process and window."""
    log = tmp_path / f"web-{len(rig.pids)}.jsonl"
    pid, window = rig.run("web_app.py", log, "Notes", *what)
    rig.pids.append(pid)
    assert rig.focused(pid) and until(lambda: events(log, "open"), 20)
    return log, pid, window


def calm(rig, name, *args):
    """An action; again when our own input was taken for the user's."""
    for _ in range(8):
        r = rig.act(name, *args)
        if "user active" not in r["reason"]:
            break
    return r


def middle(rig, window):
    w = next(w for w in rig.windows() if w["id"] == window)
    return w["x"] + w["width"] // 2, w["y"] + w["height"] - 60


def test_owners_the_web_page_of_a_refused_program(rig, tmp_path, webkit):
    log, pid, window = page(rig, tmp_path, "pty")
    out = {"act": calm(rig, "act", rig.ref("button", "Stop all")),
           "set_text": calm(rig, "set_text", rig.ref("", "Command"), "rm"),
           "type": calm(rig, "type", "rm"), "key": calm(rig, "key", "Return")}
    if rig.extension:
        out["click"] = calm(rig, "click", "", *middle(rig, window))
        out["click ref"] = calm(rig, "click", rig.ref("button", "Stop all"))
    assert all(r["status"] == "refused" and "terminal" in r["reason"] for r in out.values()), out
    time.sleep(0.3)
    assert len(events(log, "page")) <= 1, events(log)          # its first title only


# --- C: web pages

def test_webkit_a_page_can_be_read_and_used(rig, tmp_path, webkit):
    log, pid, _ = page(rig, tmp_path)
    tree = rig.real.tree(str(pid))
    assert 'button "Stop all"' in tree["tree"] and "Command" in tree["tree"], tree
    assert calm(rig, "act", rig.ref("button", "Stop all", pid))["status"] != "refused"
    assert until(lambda: [e for e in events(log, "page") if "pressed" in str(e[2])], 5), events(log)
    if rig.extension:
        n = len(events(log, "page"))
        assert calm(rig, "click", rig.ref("button", "Stop all", pid))["status"] != "refused"
        assert until(lambda: [e for e in events(log, "page")[n:] if "pressed" in str(e[2])], 5), events(log)


def test_webkit_a_password_field_and_its_form_are_refused(rig, tmp_path, webkit):
    log, pid, _ = page(rig, tmp_path, "login")
    secret = next(n for n in until(lambda: rig.real.find("", "Code", str(pid)).get("nodes"), 10))
    assert secret["role"] == "password text", secret
    out = [calm(rig, "set_text", secret["ref"], "x"), calm(rig, "act", rig.ref("button", "Connect", pid))]
    if rig.extension:
        out += [calm(rig, "click", secret["ref"]), calm(rig, "click", rig.ref("button", "Connect", pid))]
    assert all(r["status"] == "refused" for r in out), out
    assert "hunter2" not in json.dumps(rig.real.tree(str(pid)))
    assert not [e for e in events(log, "page") if "secret" in str(e[2]) or "sent" in str(e[2])]
    assert calm(rig, "act", rig.ref("button", "Stop all", pid))["status"] != "refused"         # not a part of the login
    assert until(lambda: [e for e in events(log, "page") if "pressed" in str(e[2])], 5)


def test_webkit_on_the_hidden_screen(shared, tmp_path, webkit):
    log = tmp_path / "web.jsonl"
    r = shared.call("app_open", argv=[PYTHON, str(HERE / "web_app.py"), str(log), "Notes"], wait_s=60)
    assert r["status"] == "confirmed" and until(lambda: events(log, "open"), 20), r
    pid = r["windows"][0]["pid"]
    try:
        tree = until(lambda: (t := shared.call("ui_tree", app=str(pid))) and "Stop all" in t.get("tree", "") and t, 10)
        assert tree and 'button "Stop all"' in tree["tree"], tree
        for tool in ("ui_act", "ui_click"):
            n = len(events(log, "page"))
            assert shared.call(tool, ref=shared.ref("button", "Stop all", pid))["status"] != "refused"
            assert until(lambda: [e for e in events(log, "page")[n:] if "pressed" in str(e[2])], 5), (tool, events(log))
    finally:
        os.kill(pid, 9)


FIELD = """import sys
sys.path.insert(0, sys.argv[1])
import real_guard
from atspi import Node, role_name
n = Node((":1.1", "/x"), "")
n.role, n.states, n.name = role_name(int(sys.argv[2])), {"editable"}, "Search"
print(n.role, "|", real_guard.secret_field(n))
"""


@pytest.mark.parametrize("number, role, refused", [(40, "password text", True), (999, "unknown", True), (79, "entry", False)])
def test_webkit_the_role_by_its_number(_gi, number, role, refused):
    done = subprocess.run([PYTHON, "-c", FIELD, str(ROOT / "labhand/desktop"), str(number)], capture_output=True, text=True,
                          timeout=30)
    said = done.stdout.strip().split(" | ") + [""]
    assert said[0].removesuffix(" |") == role and bool(said[1]) == refused, (done.stdout, done.stderr)


# --- B: the dialogs that give permissions

def test_consent_a_portal_is_refused_and_what_it_started_is_not(played):
    for name in ("xdg-desktop-portal", "xdg-desktop-portal-gnome", "xdg-desktop-portal-gtk", "xdg-desktop-portal-kde"):
        assert "portal" in judged(played(name)), name
    assert judged(played("xdg-desktop-portal", "python3")) == ""


def test_consent_nothing_arrives_in_its_dialog(rig, tmp_path):
    log = tmp_path / "log.jsonl"
    pid = rig.stage.run(named(tmp_path, "xdg-desktop-portal-gnome"), HERE / "log_app.py", log, "Share your screen", "button")
    rig.pids.append(pid)
    assert rig.focused(pid), rig.stage.output(pid)
    out = [calm(rig, "act", rig.ref("button", "Count")), calm(rig, "key", "Return"), calm(rig, "type", "x")]
    if rig.extension:
        out += [calm(rig, "click", rig.ref("button", "Count")),
                calm(rig, "click", "", *middle(rig, next(w["id"] for w in rig.windows() if w["pid"] == pid)))]
    assert all(r["status"] == "refused" and "portal" in r["reason"] for r in out), out
    assert not events(log, "key", "text", "clicked", "press")


# --- D: what the reading tools do not tell

def test_withheld_texts_of_a_password_manager(rig, tmp_path):
    log = tmp_path / "log.jsonl"
    pid = rig.stage.run(named(tmp_path, "keepassxc"), HERE / "log_app.py", log, "My bank 4711", "button")
    rig.pids.append(pid)
    assert until(lambda: any(w["pid"] == pid for w in rig.windows()), 20), rig.stage.output(pid)
    # the shell shows a window before its program is on the accessibility bus
    assert until(lambda: str(pid) in rig.real.tree().get("tree", ""), 20)
    told = [rig.real.tree(), rig.real.tree(str(pid)), rig.real.find("button", "Count"), rig.real.find("", "", str(pid)),
            rig.real.status(), calm(rig, "key", "Return")]
    assert not [r for r in told if "4711" in json.dumps(r) or '"Count' in json.dumps(r) or "Field" in json.dumps(r)], told
    assert f"pid {pid}: withheld" in told[0]["tree"] and f"pid {pid}: withheld" in told[1]["tree"]
    assert str(pid) in told[2]["withheld"][0] and not told[2]["nodes"]


# --- found by a review

def opened(rig, tmp_path, title, *what):
    log = tmp_path / f"log-{len(rig.pids)}.jsonl"
    pid, window = rig.run("log_app.py", log, title, *what)
    rig.pids.append(pid)
    assert rig.focused(pid)
    return log, pid, window


@pytest.mark.parametrize("kind", ["password", "hidden"])
def test_a_password_field_out_of_view_keeps_the_keyboard_and_gets_nothing(rig, tmp_path, kind):
    log, *_ = opened(rig, tmp_path, "Form", kind, "away")
    assert until(lambda: events(log, "away"), 10)
    time.sleep(0.5)
    out = [calm(rig, "type", "abc"), calm(rig, "key", "Left"), calm(rig, "key", "Return")]
    time.sleep(0.3)
    assert all(r["status"] == "refused" for r in out) and not events(log, "key", "text"), (out, events(log))


@pytest.mark.parametrize("filled", [["filled"], []], ids=["filled", "empty"])
def test_nothing_is_pressed_in_a_password_dialog_with_a_plain_title(rig, tmp_path, filled):
    log, pid, _ = opened(rig, tmp_path, "Connect to Server", "password", "button", *filled)
    button = rig.ref("button", "Count", pid)
    out = [calm(rig, "act", button), calm(rig, "key", "Return")]
    if rig.extension:
        out.append(calm(rig, "click", button))
    time.sleep(0.3)
    assert all(r["status"] == "refused" and "password" in r["reason"] for r in out), out
    assert not events(log, "clicked", "key", "press")
    log, pid, _ = opened(rig, tmp_path, "Connect to Server", "button")         # without the field it is pressed
    assert calm(rig, "act", rig.ref("button", "Count", pid))["status"] != "refused"
    assert until(lambda: events(log, "clicked"), 5)


def test_a_refused_click_tells_why(rig, tmp_path):
    opened(rig, tmp_path, "sheet")
    for args in (("", 640, 8), ("", 640, 8, "right")):
        r = calm(rig, "click", *args)
        assert r["status"] == "refused" and "Error" not in r["reason"], r
        assert ("desktop itself" if rig.extension else "extension") in r["reason"], r


def test_a_password_field_of_a_long_web_page_gets_nothing(rig, tmp_path, webkit):
    for what in (["secret"], ["secret", "long"], ["secret", "deep"]):
        log, *_ = page(rig, tmp_path, *what)
        time.sleep(1)
        out = [calm(rig, "type", "abc"), calm(rig, "key", "a")]
        assert all(r["status"] == "refused" for r in out) and "secret" not in str(events(log, "page")), (what, out)


def test_a_login_form_of_a_long_web_page_is_not_sent(rig, tmp_path, webkit):
    log, pid, window = page(rig, tmp_path, "login", "long", "end")
    time.sleep(1)
    out = [calm(rig, "key", "Return"), *([calm(rig, "click", "", *middle(rig, window))] if rig.extension else [])]
    time.sleep(0.5)
    assert all(r["status"] == "refused" for r in out) and "sent" not in str(events(log, "page")), (out, events(log))


def test_a_window_read_too_late_is_not_seen(_gi):
    assert looked("late") == "False False"


def test_an_empty_password_field_named_pin_is_refused(rig, tmp_path):
    log, pid, _ = opened(rig, tmp_path, "Connect to Server", "password", "button", "name=PIN")
    out = [calm(rig, "act", rig.ref("button", "Count", pid)), calm(rig, "type", "1234"), calm(rig, "key", "Return")]
    assert all(r["status"] == "refused" and "password" in r["reason"] for r in out), out
    assert not events(log, "clicked", "text", "key")


# --- E: the helper of the test that kills a server

def test_caught_holds_and_ends_every_server(rig, tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    pid, _ = rig.run("log_app.py", log, "sheet")
    rig.pids.append(pid)
    assert rig.focused(pid)
    rig.real.close()                       # it may have the lock
    made, start = [], subprocess.Popen
    monkeypatch.setattr(test_real_ends.subprocess, "Popen", lambda *a, **kw: made.append(start(*a, **kw)) or made[-1])
    for _ in range(3):
        with test_real_ends.caught(rig, log, "key", [test_real_ends.LONG]) as (p, helper, ours, seen):
            assert test_real_ends.held(log, seen) and p.poll() is None
            time.sleep(0.05)               # however long the test takes for its part
            assert test_real_ends.held(log, seen)
        assert not [q for q, at in ours.items() if start_time(q) == at]
    with pytest.raises(AssertionError, match="never held"):
        with test_real_ends.caught(rig, log, "status", [], tries=2):
            pass
    assert len(made) >= 5 and all(p.returncode is not None and p.stdout.closed for p in made)


LATE = """import sys, types
sys.path.insert(0, sys.argv[1])
import real_gestures
g = real_gestures.RealGestures.__new__(real_gestures.RealGestures)
form = {"id": "w1", "title": "Form", "kind": "window"}
there = [form, *([{"id": "w2", "title": "Sheet", "kind": "dialog"}] if sys.argv[2] == "dialog" else [])]
g.screen = types.SimpleNamespace(still=lambda *_: False, windows=lambda end: there)
g.end, g.before, g.judged, g.pressed = 0, {"w1"}, (form, None), None
try:
    g.still()
except real_gestures.Refuse as e:
    print(e)
"""


@pytest.mark.parametrize("what, said", [("dialog", "the dialog 'Sheet' (w2) opened during the action"),
                                        ("other", "the window 'Form' (w1) is no longer the one")])
def test_a_dialog_that_opens_right_before_an_input_is_named(_gi, what, said):
    done = subprocess.run([PYTHON, "-c", LATE, str(ROOT / "labhand/desktop"), what], capture_output=True, text=True,
                          timeout=30)
    assert said in done.stdout, done.stdout + done.stderr


# --- F: which input is taken for the user's. The rule stayed: other ones missed more of the user's (docs/DESKTOP-REAL.md)

PLAYED = """import json, sys, types
sys.path.insert(0, sys.argv[1])
import real_engine
arrives, user, clock = float(sys.argv[2]), [float(t) for t in json.loads(sys.argv[3])], [1000.0]
def sleep(s): clock[0] += max(s, 0.0001)
real_engine.time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
real_engine.threading = types.SimpleNamespace(RLock=lambda: None, Thread=lambda **kw: types.SimpleNamespace(start=lambda: 0))
class Con:
    def call_sync(self, *_):
        clock[0] += 0.0005
        last = max(t for t in [900.0, 1000 + arrives, *(1000 + t for t in user)] if t <= clock[0])
        return types.SimpleNamespace(unpack=lambda: (int((clock[0] - last) * 1000),))
target = types.SimpleNamespace(halted=lambda: False, idle_s=5.0)
watch = real_engine.Watch(Con(), target)
watch.begin()
begun = clock[0]
clock[0] += 0.001
watch.sent(begun)
watch.settle()
stopped = None
while clock[0] < 1001.5 and stopped is None:
    try:
        watch.look()
    except real_engine.Stopped:
        stopped = clock[0] - 1000
    sleep(0.01)
print(json.dumps(stopped))
"""


@pytest.mark.parametrize("arrives, user, stopped", [
    (0.004, [], None), (0.02, [], None),                               # ours, within 25 ms: nobody was there
    (0.12, [], 0.12),                                                  # ours, too late: a false stop
    (0.004, [0.012], 0.012), (0.004, [0.05], 0.05),                    # the user, as soon as ours has arrived
    (0.02, [0.01], 0.02),                                              # before ours: then ours is the one that stops us
    (0.12, [0.06], 0.06), (9.0, [0.6], 0.6)],                          # ours is late, or never came
    ids=["prompt", "in-time", "late", "user-at-once", "user", "before-ours", "user-before-late",
         "ours-lost"])
def test_false_stop_the_rule_of_25_ms(_gi, arrives, user, stopped):
    done = subprocess.run([PYTHON, "-c", PLAYED, str(ROOT / "labhand/desktop"), str(arrives), json.dumps(user)],
                          capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    said = json.loads(done.stdout)
    assert said is None if stopped is None else said is not None and stopped <= said <= stopped + 0.1, said
