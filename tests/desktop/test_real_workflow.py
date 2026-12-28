"""A workflow is no way round the guard of the real screen, and neither is any request that the hidden screen has."""
import json
import subprocess

import pytest

pytest.importorskip("mcp")

from client import ROOT, Server  # noqa: E402
from real_kit import PYTHON  # noqa: E402
from test_real_fake import extension, fake as desktop  # noqa: E402, F401 - fixtures
from workflow_fakes import FIELD, NODE, PRESS, fake, run  # noqa: E402, F401 - fixtures

from labhand.desktop import real, server, workflow_file  # noqa: E402

WINDOW = {"app": "book", "window": "Customers"}
REAL = {"screen": "real"}
STEPS = {"desktop_start": {}, "app_open": {"args": {"argv": ["true"]}}, "ui_act": {"node": NODE},
         "ui_set_text": {"node": FIELD, "args": {"text": "x"}}, "ui_click": {"node": NODE},
         "ui_scroll": {"node": NODE, "args": {"down": 1}},
         "ui_drag": {"window": {**WINDOW, "size": [400, 300]}, "args": {"x1": 1, "y1": 1, "x2": 9, "y2": 9}},
         "ui_key": {"focus": "none", "args": {"keys": "a"}}, "ui_type": {"focus": "none", "args": {"text": "x"}},
         "window_do": {"window": WINDOW, "args": {"action": "focus"}}}


def step(tool, screen="real"):
    return {"tool": tool, **STEPS[tool], "args": {**STEPS[tool].get("args", {}), "screen": screen}}


def test_every_step_with_a_screen_is_in_this_file():
    assert set(STEPS) == {tool for tool, (_, on) in workflow_file.STEPS.items() if on != workflow_file.SYSTEM}


@pytest.fixture(scope="module", params=["--real", "--real-only"])
def one(request, tmp_path_factory):
    with Server(tmp_path_factory.mktemp("run"), request.param) as s:
        s.why = "no tool" if request.param == "--real-only" else "only the hidden screen"
        yield s


@pytest.mark.parametrize("tool", STEPS)
def test_a_file_with_the_real_screen_in_a_step_is_refused(one, tmp_path, tool):
    """Written out, by a parameter, and by the folder that is known only at the step; checked only, or run."""
    path = tmp_path / "w.json"
    for screen, params in (("real", {}), ("{{where}}", {"where": "real"}), ("{{session}}", {})):
        path.write_text(json.dumps({"labhand_workflow": 1, "title": "t", "params": dict.fromkeys(params, "hidden"),
                                    "steps": [{"tool": "desktop_start"}, step(tool, screen)]}))
        for dry in (True, False):
            r = one.call("workflow_run", path=str(path), params=params, dry_run=dry)
            assert r["status"] == "refused" and one.why in r["reason"], (screen, r)
    if one.why != "no tool":
        assert one.call("desktop_status")["running"] is False      # the good step before it was not done either


@pytest.mark.parametrize("tool", STEPS)
def test_nothing_before_such_a_step_is_done(fake, run, tool):  # noqa: F811
    r = run(PRESS, step(tool))
    assert r["status"] == "refused" and "only the hidden screen" in r["reason"], r
    assert fake.done == [] and fake.asked == []
    assert run(PRESS, step(tool, "hidden"))["ok"] and [name for name, _ in fake.done] == ["ui_act", tool]


def test_saving_is_refused_without_the_hidden_screen(one, tmp_path):
    r = one.call("workflow_save", path=str(tmp_path / "s.json"), title="t")
    assert r["status"] == "refused" and ("no tool" if one.why == "no tool" else "no step") in r["reason"], r
    assert not (tmp_path / "s.json").exists()


def test_what_is_done_on_the_real_screen_is_not_kept(fake, tmp_path):  # noqa: F811
    """No step, no name of a node there, no text; and the hidden session is not asked about it."""
    recorder, function = server.recorder, server._FUNCTIONS
    assert recorder.call("ui_set_text", function["ui_set_text"], {"ref": "ra1", "text": "tomato", **REAL})["ok"]
    assert recorder.call("ui_key", function["ui_key"], {"keys": "t o m", **REAL})["ok"]
    assert len(fake.done) == 2 and fake.asked == [] and recorder.steps == [] and recorder.secrets == {}
    assert "no step" in recorder.save(str(tmp_path / "s.json"), "t", {}, False)["reason"]


def test_every_other_request_of_the_helper_is_refused(desktop, extension):  # noqa: F811
    """The helper of the real screen is made from the hidden one's: a request that is new there must not work here."""
    code = "import sys; sys.path.insert(0, sys.argv[1]); import real_helper as r; print(*sorted(r.OPS)); " \
           "print(*r.ACTING, *r.READING)"
    out = subprocess.run([PYTHON, "-c", code, str(ROOT / "labhand/desktop")], capture_output=True, text=True, timeout=60)
    known, offered = (set(line.split()) for line in out.stdout.splitlines())
    others = known - offered
    assert offered < known and {"read", "find_node", "name_focus", "see_text", "around", "windows"} <= others
    f = desktop(extension=extension)
    for op in sorted(others):
        r = f.real._ask(op)
        assert r["status"] == "refused" and "does not offer that" in r["reason"], (op, r)
    assert f.got() == []


def test_what_the_real_screen_never_does_is_refused_by_its_server_side():
    def never():
        raise AssertionError("the session was looked for")
    it = real.Real(never)
    for name in ("start", "stop", "open", "read", "record_start", "record_stop", "look"):
        r = getattr(it, name)()
        assert r["status"] == "refused" and "session was looked for" not in r["reason"], (name, r)
