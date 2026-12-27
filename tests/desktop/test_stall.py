"""A click in a program that stops while its node is placed. The steps are not recorded here: the recorder asks for the
name of the node before the click, and would wait out the very moment that is meant."""
import os
import shutil
import signal
import threading

import pytest

from client import ROOT, Server, received, until
from test_padding import SIZE, grid  # noqa: F401 - it takes the `shared` of this file
from test_right_place import layout


@pytest.fixture(scope="module")
def shared(runtime, tmp_path_factory):
    folder = tmp_path_factory.mktemp("unrecorded")
    shutil.copytree(ROOT / "labhand", folder / "labhand", ignore=shutil.ignore_patterns("__pycache__", "macos"))
    with open(folder / "labhand/desktop/workflow.py", "a", encoding="utf-8") as f:
        f.write("\n\nRecorder.call = lambda self, tool, function, given: function(**given)\n")
    with Server(runtime, root=folder, PYTHONPATH=str(folder)) as s:
        assert s.call("desktop_start")["status"] == "confirmed"
        yield s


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
