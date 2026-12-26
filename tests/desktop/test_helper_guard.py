"""The helper connects to nothing before the guard has seen the address. A listening socket stands for the real
session: it must never get a connection. Needs the system's Python with gi, no GNOME session."""
import json
import os
import socket
import subprocess

import pytest

from client import ROOT
from labhand.desktop import guard

HELPER = ROOT / "labhand/desktop/helper.py"
# the helper's own code with a session bus that names another accessibility bus; every connection is written down
TOLD_ELSEWHERE = """
import json, sys
sys.path.insert(0, sys.argv.pop(1))
import helper
class Variant:
    def __init__(self, value): self.value = value
    def unpack(self): return self.value
class Con:
    def call_sync(self, *_): return Variant(("unix:path=" + sys.argv[3],))
    def call(self, *a): a[-2](self, None, a[-1])
    def call_finish(self, _): return Variant((1,))
made = []
helper.connect = lambda address: made.append(address) or Con()
helper.procs.stat_of = lambda pid: ("S", 0, 1)
helper.main()
print(json.dumps({"made": made}))
"""


@pytest.fixture
def real(short, _gi):
    """A socket where the user's session bus would be."""
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(short / "bus"))
    s.listen()
    s.setblocking(False)
    yield s, str(short / "bus")
    s.close()


@pytest.fixture
def hidden(short):
    base = os.path.realpath(short) + f"/{guard.FOLDER}/s-abcd1234"
    for folder in (os.path.dirname(base), base, base + "/run"):
        os.mkdir(folder, 0o700)
    state = guard.new_state(base)
    return {**state, "shell_pid": 1, "shell_start": 1}, guard.environment(state)


def run(argv, env):
    try:
        out = subprocess.run(["/usr/bin/python3", *argv], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return [], "it waits for an answer, so it has connected"
    return [json.loads(line) for line in out.stdout.splitlines()], out.stderr


def nobody_came(listener):
    with pytest.raises(BlockingIOError):
        listener.accept()


@pytest.mark.parametrize("where", ["environment", "state", "both"])
def test_the_helper_does_not_connect_to_another_session_bus(real, hidden, where):
    listener, path = real
    state, env = hidden
    if where != "state":
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + path
    if where != "environment":
        state["bus"] = "unix:path=" + path
    said, err = run([str(HELPER), json.dumps(state), "a"], env)
    assert said and said[0]["event"] == "refused" and "not the hidden session's" in said[0]["reason"], (said, err)
    nobody_came(listener)


def test_the_helper_does_not_connect_to_another_accessibility_bus(real, hidden):
    listener, path = real
    state, env = hidden
    said, err = run(["-c", TOLD_ELSEWHERE, str(HELPER.parent), json.dumps(state), "a", path], env)
    assert said and said[0]["event"] == "refused" and "leads out" in said[0]["reason"], (said, err)
    assert said[-1]["made"] == [state["bus"]]
    nobody_came(listener)
