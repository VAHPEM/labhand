"""What of one session, or of a replay, may reach the file that is saved in a later one. Without GNOME."""
import functools
import json

import pytest

pytest.importorskip("mcp")

from labhand.desktop import server  # noqa: E402
from labhand.desktop.session import result  # noqa: E402
from test_workflow_file import BASE, NODE, PRESS, call_tool, fake, run, save, text  # noqa: E402, F401 - two fixtures

OTHER = "/run/user/4242/labhand-desktop/s-other999"


def start_another(fake):
    """desktop_start as it is with a new session: there is none until it is called."""
    def start(**given):
        fake.done.append(("desktop_start", given))
        fake.state = {"base": OTHER, "width": 800, "height": 600}
        return result(started=True)
    server._FUNCTIONS["desktop_start"] = functools.wraps(server._FUNCTIONS["desktop_start"])(start)


@pytest.mark.parametrize("how", ["replay", "by hand"])
def test_nothing_of_an_ended_session_gets_into_the_next(fake, run, tmp_path, how):
    call_tool(fake, "ui_act", ref="a1", action="old")
    fake.answers["ui_set_text"] = {"text": "x", "secret": True}
    call_tool(fake, "ui_set_text", ref="a1", text="gehéim-77")
    fake.answers.clear()
    fake.state = None                                  # it ended by itself, or by desktop_stop
    assert len(save(tmp_path, "ended.json")[1]["steps"]) == 2      # what was done can still be saved
    start_another(fake)
    if how == "replay":
        assert run({"tool": "desktop_start"})["ok"]
    else:
        assert call_tool(fake, "desktop_start")["ok"]
    call_tool(fake, "app_open", argv=["/bin/x", f"{OTHER}/run", f"{BASE}/run", "gehéim-77"])
    r, data = save(tmp_path)
    assert [s["tool"] for s in data["steps"]] == ["desktop_start"] * (how == "by hand") + ["app_open"], data
    assert data["steps"][-1]["args"]["argv"][1] == "{{session}}/run" and data["screen"] == [800, 600]
    assert not any(x in json.dumps(data, ensure_ascii=False) for x in (BASE, OTHER, "gehéim")), data
    assert ("a replay ran before step 1" in r["reason"]) == (how == "replay") == (r["status"] == "unverified"), r


def test_the_start_of_a_running_session_keeps_the_list(fake, tmp_path):
    call_tool(fake, "ui_act", ref="a1")
    fake.answers["desktop_start"] = {"started": False}
    call_tool(fake, "desktop_start")
    assert len(save(tmp_path)[1]["steps"]) == 1


def test_a_replay_leaves_a_hole_that_is_told(fake, run, tmp_path):
    assert run(PRESS)["ok"]
    r, _ = save(tmp_path)
    assert r["status"] == "refused" and "a replay ran" in r["reason"] and not (tmp_path / "s.json").exists(), r
    call_tool(fake, "ui_act", ref="a1")
    run(PRESS, how={"dry_run": True})
    run({"tool": "wait_for", "node": NODE})            # these two did nothing
    call_tool(fake, "ui_act", ref="a1")
    assert run(PRESS)["ok"] and run(PRESS)["ok"]
    r, data = save(tmp_path)
    assert r["status"] == "unverified" and len(data["steps"]) == 2, r
    assert "a replay ran before step 1 and after the last step" in r["reason"], r
    call_tool(fake, "ui_act", ref="a1")
    assert "before step 1 and before step 3" in save(tmp_path, overwrite=True)[0]["reason"]


def test_a_password_that_a_replay_typed(fake, run, tmp_path):
    fake.answers["ui_set_text"] = {"text": "x", "secret": True}
    assert run(text("{{code}}"), params={"code": None}, given={"code": "mật ong"})["ok"]
    call_tool(fake, "app_open", argv=["/bin/x", "mật ong"])
    r, data = save(tmp_path)
    assert data["steps"][0]["args"]["argv"][1] == "{{secret_1}}" and r["without_value"] == ["secret_1"]


@pytest.mark.parametrize("tool, args", [("ui_read", {"find": "Save"}), ("record_start", {"save_to": "/data/new.webm"}),
                                        ("record_stop", {})])
def test_reading_and_recording_are_no_steps(fake, run, tmp_path, tool, args):
    """By hand they are not kept, nor the path of a video; a file that names one is refused before its first step."""
    call_tool(fake, "ui_act", ref="a1")
    assert call_tool(fake, tool, **args)["ok"]
    r, data = save(tmp_path)
    assert r["status"] == "confirmed" and [s["tool"] for s in data["steps"]] == ["ui_act"], (r, data)
    assert "webm" not in json.dumps(data)
    fake.done.clear()
    r = run(PRESS, {"tool": tool, "args": args})
    assert r["status"] == "refused" and r["reason"].startswith("step 2: ") and fake.done == [], r
