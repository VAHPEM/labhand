"""Stand-ins for the tests of workflows without GNOME: a session that finds everything and does nothing."""
import asyncio
import contextlib
import functools
import json

import pytest

pytest.importorskip("mcp")

from labhand.desktop import server, workflow  # noqa: E402
from labhand.desktop.session import result  # noqa: E402

NODE = {"app": "book", "window": "Customers", "role": "button", "name": "Save"}
FIELD = {**NODE, "role": "text box", "name": "Name"}
PRESS = {"tool": "ui_act", "node": NODE}
BASE = "/run/user/4242/labhand-desktop/s-abcd1234"


def call(tool, **arguments):
    out = asyncio.run(server.mcp.call_tool(tool, arguments))
    content = getattr(out, "content", out)
    content = content[0] if isinstance(content, tuple) else content
    return json.loads(content[0].text)


class Fake:
    """A session that finds everything and does nothing; `seen` and `answers` can be changed by a test."""
    over, watcher = "no session", True
    state = {"base": BASE, "width": 1280, "height": 800}

    def __init__(self):
        self.asked, self.seen, self.done, self.answers = [], {}, [], {}

    @contextlib.contextmanager
    def hold(self):
        yield True

    def look(self, op, **fields):
        self.asked.append(op)
        usual = {"name_node": {"target": FIELD}, "name_focus": {"target": FIELD, "key": ["a"], "shows": "plain"},
                 "name_window": {"target": {"app": "book", "window": "Customers"}},
                 "find_node": {"ref": "a7", "ready": True, "shown": True}, "find_window": {"window": "w3"},
                 "find_point": {"points": [[5, 6], [7, 8]]}, "around": {"tree": "the tree"}}
        found = self.seen.get(op, {})
        return result(**{**usual.get(op, {}), **(found.pop(0) if isinstance(found, list) else found)})

    def act_as(self, tool, function):
        @functools.wraps(function)
        def run(**given):
            self.done.append((tool, given))
            answer = self.answers.get(tool, {})
            return result(**(answer.pop(0) if isinstance(answer, list) else answer))
        return run


@pytest.fixture
def fake(monkeypatch):
    it = Fake()
    monkeypatch.setattr(server, "session", it)
    for name, function in list(server._FUNCTIONS.items()):
        if not name.startswith("workflow_"):
            monkeypatch.setitem(server._FUNCTIONS, name, it.act_as(name, function))
    monkeypatch.setattr(server, "recorder", workflow.Recorder(lambda: it))
    monkeypatch.setattr(server.replays, "recorder", server.recorder)
    return it


@pytest.fixture
def run(fake, tmp_path):
    def run(*steps, given=None, raw=None, how=None, **document):
        path = tmp_path / "w.json"
        data = {"labhand_workflow": 1, "title": "t", "steps": list(steps), **document}
        path.write_bytes(raw if raw is not None else json.dumps(data).encode())
        return call("workflow_run", path=str(path), params=given or {}, **(how or {}))
    return run
