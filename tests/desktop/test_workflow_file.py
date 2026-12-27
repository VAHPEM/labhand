"""Workflow files without GNOME: what is refused before the first step, what never gets into a file, when a replay
ends."""
import json
import os

import pytest

pytest.importorskip("mcp")

from labhand.desktop import server, workflow, workflow_file, workflow_run  # noqa: E402
from labhand.desktop.system import register  # noqa: E402
from workflow_fakes import BASE, FIELD, NODE, PRESS, Fake, call, fake, run  # noqa: E402, F401 - also for others

def text(value="x", **more):
    return {"tool": "ui_set_text", "node": FIELD, "args": {"text": value, **more}}


BAD = [
    ("unknown tool", [{"tool": "run_shell"}], "'run_shell' is no step"),
    ("workflow in a workflow", [{"tool": "workflow_run", "args": {"path": "/x.json"}}], "is no step"),
    ("a tool that only reads", [{"tool": "ui_tree"}], "is no step"),
    ("unknown field", [{**PRESS, "if": "x"}], "unknown fields: if"),
    ("unknown argument", [text(speed=3)], "unknown fields: speed"),
    ("a ref", [{**PRESS, "args": {"ref": "a1"}}], "unknown fields: ref"),
    ("points beside a node", [{"tool": "ui_click", "node": NODE, "args": {"x": 1, "y": 1}}], "unknown fields: x, y"),
    ("the real screen", [{**PRESS, "args": {"screen": "real"}}], "only the hidden screen"),
    ("the real screen at the start", [{"tool": "desktop_start", "args": {"screen": "real"}}], "only the hidden"),
    ("a system tool", [{"tool": "sys_notify", "args": {"title": "x"}}], "--system"),
    ("no node", [{"tool": "ui_act"}], "has no node"),
    ("a node that was not named", [{"tool": "ui_act", "node": None, "note": "look at it"}], "look at it"),
    ("a node without a role", [{"tool": "ui_act", "node": {"app": "a", "window": "w", "name": "n"}}], "no role"),
    ("a place without of", [{"tool": "ui_act", "node": {**NODE, "place": 2}}], "place and of"),
    ("a place that is too high", [{"tool": "ui_act", "node": {**NODE, "place": 3, "of": 2}}], "place must be"),
    ("keys without a focus", [{"tool": "ui_key", "args": {"keys": "a"}}], "has no focus"),
    ("a key that does not exist", [{"tool": "ui_key", "focus": "none", "args": {"keys": "Fly"}}], "no key"),
    ("a wrong kind", [text(7)], "text of ui_set_text must be str"),
    ("a truth value for a number", [{"tool": "ui_click", "node": NODE, "args": {"count": True}}], "must be int"),
    ("what the tool refuses", [{"tool": "ui_click", "node": NODE, "args": {"count": 9}}], "count must be"),
    ("a wrong mode", [text(mode="append")], "mode must be"),
    ("a window's wrong action", [{"tool": "window_do", "window": {"app": "a", "window": "w"},
                                  "args": {"action": "burn"}}], "action must be"),
    ("a size that is out of bounds", [{"tool": "desktop_start", "args": {"width": 9}}], "width must be"),
    ("an empty command", [{"tool": "app_open", "args": {"argv": []}}], "argv must be"),
    ("a point without its window", [{"tool": "ui_click", "args": {"x": 1, "y": 1}}], "has no window"),
    ("a point without the size", [{"tool": "ui_click", "window": {"app": "a", "window": "w"},
                                   "args": {"x": 1, "y": 1}}], "needs its size"),
    ("half a point", [{"tool": "ui_click", "window": "none", "args": {"x": 1}}], "needs y"),
    ("expects a refusal", [{**PRESS, "expect": "refused"}], "expect can only"),
    ("a long wait", [{**PRESS, "wait_s": 61}], "wait_s must be"),
    ("a value that is not declared", [text("{{who}}")], "who is not in `params`"),
    ("half a placeholder", [text("{{who")], "a brace itself is written"),
    ("NUL", [text("a\0b")], "without NUL"),
    ("a step that is no object", ["ui_act"], "must be an object"),
    ("no steps", [], "a list of 1 to"),
    ("too many steps", [PRESS] * 201, "a list of 1 to 200"),
    ("too deep", [{**PRESS, "args": {"a": {"b": {"c": {"d": {"e": 1}}}}}}], "nested too deeply"),
]


@pytest.mark.parametrize("steps, word", [b[1:] for b in BAD], ids=[b[0] for b in BAD])
def test_a_bad_step_refuses_the_whole_file(fake, run, steps, word):
    """It is the last step: the good ones before it are not done either."""
    r = run(*([{"tool": "desktop_start"}, PRESS] if 0 < len(steps) < 9 else []), *steps)
    assert r["status"] == "refused" and word in r["reason"], r
    assert fake.done == [] and fake.asked == []


@pytest.mark.parametrize("raw, word", [
    (b"[" * 100000, "nested too deeply"), (b"{", "not JSON"), (b"\xff{}", "not JSON"), (b"[]", "labhand_workflow"),
    (b" " * 500001, "larger than"), (b'{"labhand_workflow": 1, "labhand_workflow": 1}', "twice"),
    (b'{"labhand_workflow": NaN}', "no number"), (b'{"a": "\\ud800"}', "not JSON"), (b"{}", "labhand_workflow"),
    (b'{"labhand_workflow": ' + b"9" * 5000 + b"}", "not JSON"),
    (json.dumps({"labhand_workflow": 1, "title": "t", "steps": [PRESS], "then": []}).encode(), "unknown fields: then")])
def test_a_file_that_is_none(fake, run, raw, word):
    r = run(raw=raw)
    assert r["status"] == "refused" and word in r["reason"] and fake.done == [] == fake.asked, r


@pytest.mark.parametrize("version", [0, 2, "1", True, None])
def test_another_version(fake, run, version):
    r = run(PRESS, labhand_workflow=version)
    assert r["status"] == "refused" and "version" in r["reason"] and fake.done == [] == fake.asked


def test_values(fake, run):
    steps = [text("{{a}}"), text("{{b}} {{open}}{a}}")]
    r = run(*steps, params={"a": None, "b": None, "c": "x"}, given={"b": "1"})
    assert r["status"] == "refused" and "no value for the parameter a:" in r["reason"] and fake.done == [], r
    r = run(*steps, params={"a": None, "b": None}, given={"a": "1", "b": "2", "z": "3"})
    assert r["status"] == "refused" and "no parameter z" in r["reason"] and fake.done == [], r
    r = run(*steps, params={"a": None, "b": "old"}, given={"a": "{{b}}"})      # a value is never a placeholder
    assert r["ok"] and [g["text"] for _, g in fake.done] == ["{{b}}", "old {{a}}"], (r, fake.done)
    assert "{{b}}" not in r["steps"][0]["does"]        # the list shows the file, not the values
    fake.done.clear()
    big = json.dumps({"labhand_workflow": 1, "title": "t", "params": {"a": "x" * 20000},
                      "steps": [text("{{a}}" * 60000)]}).encode()
    r = run(raw=big)
    assert r["status"] == "refused" and "too large" in r["reason"] and fake.done == [], r


def test_paths(fake, tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"labhand_workflow": 1, "title": "t", "steps": [PRESS]}))
    os.symlink(good, tmp_path / "link.json")
    os.symlink("/dev/zero", tmp_path / "zero.json")
    os.mkfifo(tmp_path / "pipe.json")
    (tmp_path / "folder.json").mkdir()
    for name, word in (("link.json", "is a link"), ("zero.json", "is a link"), ("pipe.json", "not a plain file"),
                       ("folder.json", "not a plain file"), ("none.json", "cannot be read"), ("good.txt", ".json")):
        r = call("workflow_run", path=str(tmp_path / name))
        assert r["status"] == "refused" and word in r["reason"] and fake.done == [], (name, r)
    assert ".json" in call("workflow_run", path="good.json")["reason"]         # a full path only
    assert call("workflow_run", path="/dev/zero")["status"] == "refused"
    assert call("workflow_run", path=str(good))["ok"]


def test_dry_run_and_from_step(fake, run):
    steps = [PRESS, text("two"), text("three")]
    r = run(*steps, how={"dry_run": True})
    assert r["ok"] and [s["step"] for s in r["steps"]] == [1, 2, 3] and fake.done == [] == fake.asked, r
    r = run(*steps, how={"from_step": 3})
    assert r["ok"] and [g["text"] for _, g in fake.done] == ["three"] and [s["step"] for s in r["steps"]] == [3], r
    for n in (0, 4):
        assert run(*steps, how={"from_step": n})["status"] == "refused"


def test_a_step_that_is_not_confirmed_ends_it(fake, run):
    fake.answers["ui_act"] = [{}, {"status": "unverified", "reason": "no change seen"}, {}]
    r = run(PRESS, PRESS, PRESS)
    assert (r["ok"], r["status"], r["stopped_at"], r["tree"]) == (False, "unverified", 2, "the tree"), r
    assert len(fake.done) == 2 and "no change seen" in r["reason"]
    fake.answers["ui_act"] = {"status": "unverified", "reason": "no change seen"}
    r = run({**PRESS, "expect": "unverified"})
    assert r["ok"] and r["status"] == "unverified" and "step 1" in r["reason"], r
    fake.answers["ui_act"] = {"ok": False, "status": "unverified", "reason": "gone wrong"}
    r = run({**PRESS, "expect": "unverified"})
    assert not r["ok"] and "gone wrong" in r["reason"], r
    fake.answers["ui_act"] = {"ok": False, "status": "refused", "reason": "disabled"}
    r = run({**PRESS, "expect": "unverified"})
    assert r["status"] == "refused" and r["stopped_at"] == 1, r


def test_what_is_not_there_is_not_acted_on(fake, run, monkeypatch):
    fake.seen["find_node"] = {"ok": False, "status": "refused", "reason": "no button 'Save'"}
    r = run({**PRESS, "wait_s": 0})
    assert r["status"] == "refused" and "no button 'Save'" in r["reason"] and fake.done == [], r
    fake.seen["find_node"] = [{"ok": False, "reason": "not yet"}, {"ready": False}, {}]
    assert run(PRESS)["ok"] and len(fake.done) == 1    # it came, and became usable, while it was waited for
    fake.seen["find_node"] = {"shown": False}
    r = run({"tool": "wait_for", "node": NODE, "wait_s": 0})
    assert not r["ok"] and "not in view" in r["reason"], r
    monkeypatch.setattr(workflow_run, "TOTAL_S", 0)
    r = run(PRESS)
    assert not r["ok"] and "whole replay are over" in r["reason"] and len(fake.done) == 1, r


def test_a_point_of_the_screen_needs_the_same_screen(fake, run):
    step = {"tool": "ui_click", "window": "none", "args": {"x": 1, "y": 1}}
    assert "saved on one of [800, 600]" in run(step, screen=[800, 600])["reason"] and fake.done == []
    assert run(step, screen=[1280, 800])["ok"] and fake.done == [("ui_click", {"x": 5, "y": 6})]


# --- saving

def save(tmp_path, name="s.json", params=None, title="t", **more):
    path = tmp_path / name
    r = call("workflow_save", path=str(path), title=title, params=params or {}, **more)
    return r, json.loads(path.read_text()) if r["ok"] else None


SECRETS = [
    ("told by the tool", "ui_set_text", {"text": "x", "secret": True}, {}, FIELD),
    ("told by the role", "ui_type", {"text": "x", "role": "password text", "status": "unverified"}, {}, FIELD),
    ("a masked field", "ui_type", {"text": "x"}, {"shows": "secret"}, FIELD),
    ("told by the name", "ui_set_text", {"text": "x"}, {}, {**FIELD, "name": "Mật khẩu"}),
    ("not known", "ui_type", {"way": "clipboard", "status": "unverified"}, {}, FIELD),
]


@pytest.mark.parametrize("tool, answer, before, node", [s[1:] for s in SECRETS], ids=[s[0] for s in SECRETS])
def test_no_password_gets_into_the_file(fake, tmp_path, monkeypatch, tool, answer, before, node):
    monkeypatch.setitem(fake.answers, tool, answer)
    fake.seen["name_node"] = {"target": node}
    fake.seen["name_focus"] = {"target": node, **before}
    given = {"ref": "a1"} if tool == "ui_set_text" else {}
    assert call_tool(fake, tool, text="gehéim-77", **given)["ok"]
    fake.answers.clear()
    assert call_tool(fake, "app_open", argv=["/bin/x", "--note", "it is gehéim-77!"])["ok"]
    r, data = save(tmp_path)
    assert r["without_value"] == ["secret_1"] and "gehéim" not in json.dumps(data, ensure_ascii=False), data
    assert data["params"] == {"secret_1": None} and data["steps"][1]["args"]["argv"][2] == "it is {{secret_1}}!"
    _, data = save(tmp_path, "named.json", {"code": "gehéim-77"})
    assert data["params"] == {"code": None} and data["steps"][0]["args"]["text"] == "{{code}}"
    r, _ = save(tmp_path, "title.json", title="with gehéim-77")
    assert r["status"] == "refused" and "secret" in r["reason"] and not (tmp_path / "title.json").exists()


def call_tool(fake, tool, **given):
    """As the server does it: through the recorder."""
    return server.recorder.call(tool, server._FUNCTIONS[tool], given)


@pytest.mark.parametrize("before, after, keys, hidden", [
    ("unknown", "secret", "p w 7", True), ("unknown", "unknown", "p w 7 Return", True),
    ("plain", "plain", "p w", False),
    ("nothing", "nothing", "j", False), ("secret", "secret", "Ctrl+A Return", False), ("secret", "secret", "p", True),
    ("unknown", "nothing", "Shift+P", True)])
def test_a_password_typed_key_by_key(fake, tmp_path, before, after, keys, hidden):
    fake.seen["name_focus"] = [{"shows": before}, {"shows": after}]
    assert call_tool(fake, "ui_key", keys=keys)["ok"]
    _, data = save(tmp_path)
    assert data["steps"][0]["args"]["keys"] == ("{{secret_1}}" if hidden else keys)


def keys_in_file(fake, tmp_path, *calls):
    """The keys as they are saved after these calls, each (keys, what name_focus says before, and after)."""
    for keys, before, after in calls:
        fake.seen["name_focus"] = [dict(before), dict(after)]
        assert call_tool(fake, "ui_key", keys=keys)["ok"]
    fake.seen.clear()
    r, data = save(tmp_path, overwrite=True)
    return [s["args"]["keys"] for s in data["steps"] if s["tool"] == "ui_key"][-len(calls):], r["without_value"]


@pytest.mark.parametrize("keys, hidden", [
    ("Tab h u n t e r 2 Return", True), ("Tab h u n t e r 2 Shift+Tab", True), ("a n n Tab x Shift+Tab", True),
    ("a n n Return", False), ("Ctrl+A a n n", True), ("a space n", False), ("a Tab space", False)])
def test_keys_that_left_the_field_and_came_back(fake, tmp_path, keys, hidden):
    """The focus is on the same readable field before and after."""
    found, missing = keys_in_file(fake, tmp_path, (keys, {}, {}))
    assert (found != [keys]) == hidden == bool(missing), found


@pytest.mark.parametrize("keys, status, hidden", [
    ("h u n t e r 2", "unverified", True), ("h", "unverified", True), ("h u n t e r 2", "confirmed", True),
    ("space h", "confirmed", True), ("j", "confirmed", False), ("j Return", "confirmed", False),
    ("Return", "unverified", False)])
def test_keys_without_a_visible_effect_are_withheld(fake, tmp_path, keys, status, hidden):
    """What has the focus shows no text, such as a terminal: only one key that was seen to do something is kept."""
    fake.answers["ui_key"] = {"status": status}
    found, missing = keys_in_file(fake, tmp_path, (keys, {"shows": "nothing"}, {"shows": "nothing"}))
    assert (found != [keys]) == hidden == bool(missing), found


def test_a_single_secret_key_leaves_other_values(fake, tmp_path):
    for key in "e", "n":
        keys_in_file(fake, tmp_path, (key, {"shows": "secret"}, {"shows": "secret"}))
    call_tool(fake, "app_open", argv=["/bin/x", "Ann Lee", "e"])
    _, data = save(tmp_path, "values.json", {"customer": "Ann Lee"}, title="Add Ann Lee")
    assert data["params"]["customer"] == "Ann Lee" and data["steps"][-1]["args"]["argv"][1] == "{{customer}}"
    assert data["steps"][-1]["args"]["argv"][2].startswith("{{secret_")
    _, data = save(tmp_path, "one.json", {"letter": "e"})
    assert data["params"]["letter"] is None            # this one was the secret


SECRET = {"shows": "secret"}


@pytest.mark.parametrize("calls, word", [
    ([("h u n t e r 2", SECRET, SECRET)], "hunter2"),
    ([("Shift+h u Shift+1 plus Shift+minus", SECRET, SECRET)], "Hu!+_"),
    ([("Tab h u n t e r 2 Return", {"key": ["user"]}, {"key": ["user"]})], "hunter2"),
    ([("a space b c", SECRET, SECRET)], "a bc"),
    ([(k, SECRET, SECRET) for k in "hunter2"], "hunter2"),
    ([("Tab h u n", {"key": ["user"]}, SECRET), ("t e r 2", SECRET, SECRET)], "hunter2")],
    ids=["one call", "with Shift", "among others", "a blank", "a call for each", "begun with Tab"])
def test_the_word_that_secret_keys_write_is_withheld(fake, tmp_path, calls, word):
    keys_in_file(fake, tmp_path, *calls)
    call_tool(fake, "app_open", argv=["/bin/x", word, f"--with={word}.", "huntsman"])
    _, data = save(tmp_path, "word.json")
    argv = data["steps"][-1]["args"]["argv"]
    assert word not in json.dumps(argv) and argv[3] == "huntsman", argv


@pytest.mark.parametrize("calls", [
    ["h u n x BackSpace t e r 2"], ["h u n x", "BackSpace", "t e r 2"], ["h u n x y", "BackSpace BackSpace", "t e r 2"],
    ["h u n x", "BackSpace t e r 2"], ["h u n t e r 2 x", "Shift+BackSpace"], ["h u n t e r 2 BackSpace BackSpace a"],
    ["x BackSpace BackSpace h u n t e r 2"]],
    ids=["one call", "its own call", "two slips", "then the rest", "at the end", "the word before", "nothing left"])
def test_a_corrected_slip_in_secret_keys_is_followed(fake, tmp_path, calls):
    test_the_word_that_secret_keys_write_is_withheld(fake, tmp_path, [(k, SECRET, SECRET) for k in calls], "hunter2")


def test_a_refused_backspace_or_one_elsewhere_takes_nothing_off(fake, tmp_path):
    keys_in_file(fake, tmp_path, ("h u n", SECRET, SECRET))
    fake.seen["name_focus"] = SECRET
    fake.answers["ui_key"] = {"ok": False, "status": "refused", "reason": "busy"}
    call_tool(fake, "ui_key", keys="BackSpace")
    fake.answers.clear()
    keys_in_file(fake, tmp_path, ("t e r 2", SECRET, SECRET))
    assert "hunter2" in server.recorder.secrets
    other = {**SECRET, "key": ["2"]}
    keys_in_file(fake, tmp_path, ("BackSpace", other, other), ("z", SECRET, SECRET))
    assert "z" in server.recorder.secrets and not {"hunterz", "hunter2z"} & set(server.recorder.secrets)


def test_words_of_different_places_are_not_joined(fake, tmp_path):
    keys_in_file(fake, tmp_path, ("a b", {**SECRET, "key": ["1"]}, {**SECRET, "key": ["1"]}),
                 ("c d", {**SECRET, "key": ["2"]}, {**SECRET, "key": ["2"]}))
    assert {"ab", "cd"} <= set(server.recorder.secrets) and "abcd" not in server.recorder.secrets


def test_a_secret_of_a_failed_call_is_hidden_too(fake, tmp_path):
    fake.answers["ui_set_text"] = {"ok": False, "status": "unverified", "reason": "length", "secret": True}
    call_tool(fake, "ui_set_text", ref="a1", text="gehéim-77")
    call_tool(fake, "app_open", argv=["/bin/x", "gehéim-77"])
    _, data = save(tmp_path)
    assert len(data["steps"]) == 1 and data["steps"][0]["args"]["argv"] == ["/bin/x", "{{secret_1}}"]


def test_secrets_of_a_command_line(fake, tmp_path):
    key = "ghp_" + "a1B2" * 9
    call_tool(fake, "app_open", argv=["/bin/x", "--password", "tulip", "--token=rose", key, "https://u:lily@x.y/"])
    r, data = save(tmp_path)
    argv = data["steps"][0]["args"]["argv"]
    assert not any(word in json.dumps(data) for word in ("tulip", "rose", "ghp_", "lily")), argv
    assert argv[1] == "--password" and argv[3].startswith("--token={{") and len(r["without_value"]) == 4


def test_no_private_folder_gets_into_the_file(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", "/srv/someone")
    call_tool(fake, "app_open", argv=["/srv/someone/x.py", f"--out={BASE}/home/x", "file:///srv/someone/b",
                                      "/srv/someone-else/c"])
    fake.answers["ui_set_text"] = {"text": "x"}
    fake.seen["name_node"] = {"target": {**FIELD, "window": "/srv/someone/x.py - Editor"}}
    call_tool(fake, "ui_set_text", ref="a1", text="see /srv/someone.")
    r, data = save(tmp_path, params={"file": "/srv/someone/x.py"})
    text = json.dumps(data)
    assert "/srv/someone/" not in text and "/srv/someone." not in text and BASE not in text, data
    assert data["steps"][0]["args"]["argv"] == ["{{file}}", "--out={{session}}/home/x", "file://{{home}}/b",
                                                "/srv/someone-else/c"]
    assert data["params"] == {"file": None}
    monkeypatch.setenv("HOME", "/srv/other")
    r = call("workflow_run", path=str(tmp_path / "s.json"), params={"file": "f"})
    assert r["ok"] and fake.done[-2][1]["argv"][1:3] == [f"--out={BASE}/home/x", "file:///srv/other/b"], r
    assert save(tmp_path, "t.json", title="of /srv/other/x")[0]["status"] == "refused"


def test_values_become_parameters_as_whole_words(fake, tmp_path):
    fake.answers["ui_set_text"] = {"text": "x"}
    for value in ("Ann", "Annabel and Ann", "{{Ann}} {{{ {"):
        call_tool(fake, "ui_set_text", ref="a1", text=value)
    call_tool(fake, "ui_act", ref="a1", action="Ann x")
    r, data = save(tmp_path, params={"who": "Ann"})
    texts = [s["args"]["text"] for s in data["steps"][:3]]
    assert texts[:2] == ["{{who}}", "Annabel and {{who}}"] and data["steps"][3]["args"]["action"] == "Ann x"
    fake.done.clear()
    assert call("workflow_run", path=str(tmp_path / "s.json"), params={"who": "Bé"})["ok"]
    assert [g["text"] for _, g in fake.done[:3]] == ["Bé", "Annabel and Bé", "{{Bé}} {{{ {"]
    for params, word in (({"who": "Zoe"}, "in no step"), ({"who": ""}, "no value"), ({"Who": "Ann"}, "cannot be"),
                         ({"home": "Ann"}, "cannot be"), ({"a": "Ann", "b": "Ann"}, "same value")):
        r, _ = save(tmp_path, "bad.json", params)
        assert r["status"] == "refused" and word in r["reason"] and not (tmp_path / "bad.json").exists(), r


def test_a_file_is_not_lost(fake, tmp_path):
    call_tool(fake, "ui_act", ref="a1")
    assert save(tmp_path)[0]["ok"]
    assert "there already" in save(tmp_path)[0]["reason"] and save(tmp_path, overwrite=True)[0]["ok"]
    for name in ("other.json", "link.json"):
        (tmp_path / "other.json").write_text('{"mine": 1}')
        if name == "link.json":
            os.symlink(tmp_path / "s.json", tmp_path / name)
        assert save(tmp_path, name, overwrite=True)[0]["status"] == "refused"
    assert (tmp_path / "other.json").read_text() == '{"mine": 1}' and (tmp_path / "link.json").is_symlink()
    assert save(tmp_path, "no/such/folder.json")[0]["status"] == "refused"
    assert not list(tmp_path.glob("*.part"))


def test_what_is_kept(fake, tmp_path, monkeypatch):
    assert "no step" in save(tmp_path)[0]["reason"]
    monkeypatch.setattr(workflow_file, "STEPS_MAX", 3)
    fake.seen["name_node"] = {"ok": False, "reason": "not read", "target": None}
    call_tool(fake, "ui_act", ref="a1")                # it worked, but what it was could not be told
    del fake.seen["name_node"]
    fake.answers["ui_act"] = [{"ok": False, "status": "refused", "reason": "no"}, {"status": "unverified"}, {}, {}, {}]
    for _ in range(5):
        call_tool(fake, "ui_act", ref="a1")
    r, data = save(tmp_path)
    assert r["status"] == "unverified" and "2 later ones" in r["reason"] and "what step 1 acted" in r["reason"], r
    assert [s.get("expect") for s in data["steps"]] == [None, "unverified", None]
    r = call("workflow_run", path=str(tmp_path / "s.json"))
    assert r["status"] == "refused" and "step 1: node is not known: could not be named: not read" in r["reason"], r


def test_system_steps_only_with_the_option(fake, run, tmp_path):
    def tool(*_a, **_k):
        return lambda function: server._FUNCTIONS.__setitem__(function.__name__, fake.act_as(
            function.__name__, function)) or function
    before = dict(server._FUNCTIONS)
    try:
        register(tool)
        call_tool(fake, "sys_audio", action="status")
        call_tool(fake, "sys_audio", action="volume", value="30")
        assert [s["tool"] for s in save(tmp_path)[1]["steps"]] == ["sys_audio"]
        fake.done.clear()
        assert call("workflow_run", path=str(tmp_path / "s.json"))["ok"]
        assert fake.done == [("sys_audio", {"action": "volume", "value": "30"})]
    finally:
        server._FUNCTIONS.clear()
        server._FUNCTIONS.update(before)
    fake.done.clear()
    r = call("workflow_run", path=str(tmp_path / "s.json"))
    assert r["status"] == "refused" and "--system" in r["reason"] and fake.done == []


BAD_SYSTEM = [
    ("sys_audio", {"action": "nonsense"}, "action must be"),
    ("sys_audio", {"action": "volume", "value": "900"}, "0 to 100"),
    ("sys_audio", {"action": "default"}, "target is missing"), ("sys_audio", {"value": "3"}, "takes no value"),
    ("sys_notify", {"title": " "}, "title is missing"), ("sys_notify", {"title": "x", "urgency": "?"}, "urgency must"),
    ("sys_services", {"action": "burn"}, "action must be"), ("sys_services", {"action": "stop"}, "unit is missing"),
    ("sys_services", {"action": "stop", "unit": "a/b"}, "name of one unit"),
    ("sys_services", {"action": "stop", "unit": "a", "scope": "system"}, "read only"),
    ("sys_settings", {"action": "burn", "schema": "a.b"}, "action must be"),
    ("sys_settings", {"action": "set", "schema": "a b", "key": "c", "value": "1"}, "schema's name"),
    ("sys_settings", {"action": "set", "schema": "a.b", "key": "c"}, "value must be"),
    ("sys_settings", {"action": "set", "schema": "org.gnome.desktop.lockdown", "key": "disable-log-out",
                      "value": "true"}, "refused: ")]


@pytest.mark.parametrize("tool, args, word", BAD_SYSTEM)
def test_a_bad_system_step_refuses_the_whole_file(fake, run, monkeypatch, tool, args, word):
    """The tool itself says the same, before it starts any program."""
    from labhand.desktop import system_run
    monkeypatch.setattr(system_run.subprocess, "Popen", lambda *a, **k: pytest.fail("a program was started"))
    real = {}
    register(lambda *_a, **_k: lambda function: real.setdefault(function.__name__, function))
    for name, function in real.items():
        monkeypatch.setitem(server._FUNCTIONS, name, fake.act_as(name, function))
    r = run(PRESS, {"tool": tool, "args": args})
    assert r["status"] == "refused" and r["reason"].startswith("step 2: ") and word in r["reason"], r
    assert fake.done == [] == fake.asked
    assert "step 2: " + real[tool](**args)["reason"] == r["reason"]


NO_STEPS = {"desktop_stop", "desktop_status", "ui_tree", "ui_find", "ui_screenshot", "ui_read", "record_start",
            "record_stop", "workflow_save", "workflow_run", "sys_processes", "sys_journal"}


def test_the_table_of_steps_fits_the_tools():
    """Every tool of the server, with --system too, is a step or named here as none: a new one must be decided on."""
    names = set(server._FUNCTIONS)
    register(lambda *_a, **_k: lambda function: names.add(function.__name__))
    assert not NO_STEPS & set(workflow_file.STEPS) and names == NO_STEPS | set(workflow_file.STEPS)
    assert set(workflow.TEXTS) <= set(workflow_file.STEPS)
