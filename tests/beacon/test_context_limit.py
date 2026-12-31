"""A worker session ends near max_session_context_tokens: a warning at 80 %, only beacon's tools from the limit on,
and a cut before a turn past 1.1x; the next session goes on from the ledger, once, also after the watch died."""
import json
import os
import stat
import sys
import textwrap
import time

import pytest

from beacon import hooks, watchdog
from beacon.ledger import Ledger
from beacon.watchdog import (BYTES_PER_TOKEN, CONTEXT_CEILING_FACTOR, FRESH_PROMPT, ROTATED_PROMPT, CliRunner,
                             SessionResult, _absorb, _new_found, projected_context, read_context_limit, watch,
                             write_context)

LIMIT = 100_000


def hook_input(tool="Bash", sid="s1", **kw):
    return {"session_id": sid, "tool_name": tool, "tool_input": {"command": "true"}, "tool_response": "x", **kw}


@pytest.fixture
def run(make_run, monkeypatch):
    monkeypatch.setenv("BEACON_WATCHDOG", "1")
    L = make_run(max_session_context_tokens=LIMIT)

    def at(tokens, sid="s1"):
        write_context(L.dir, sid, tokens, limit=LIMIT)
    L.at = at
    return L


def refused(L, **kw):
    out = hooks.pre_tool_use(L.dir, hook_input(**kw))
    return out["hookSpecificOutput"]["permissionDecisionReason"] if out else ""


def warned(L, **kw):
    out = hooks.post_tool_use(L.dir, hook_input(**kw))
    return out["hookSpecificOutput"]["additionalContext"] if out else ""


# ------------------------------------------------------------------ the hooks
def test_from_the_limit_on_only_the_beacon_tools_run(run):
    run.at(LIMIT - 1)
    assert refused(run) == ""
    run.at(LIMIT)
    for tool in ("Bash", "Read", "Edit", "Agent", "mcp__labhand__vm_run"):
        assert "context limit is reached (100000 of 100000 tokens)" in refused(run, tool=tool)
    for tool in ("mcp__beacon__attach_evidence", "mcp__beacon__set_status", "ToolSearch"):
        assert refused(run, tool=tool) == ""


def test_the_limit_is_not_for_subagents_other_sessions_interactive_ones_or_no_limit(run, monkeypatch):
    run.at(5 * LIMIT)
    assert refused(run) and not refused(run, agent_id="a1") and not refused(run, sid="s2")
    write_context(run.dir, "s1", 5 * LIMIT, limit=0)
    assert not refused(run)
    run.at(5 * LIMIT)
    monkeypatch.delenv("BEACON_WATCHDOG")
    assert not refused(run)
    run.at(int(.9 * LIMIT))
    assert not warned(run)


def test_the_warning_comes_once_per_session_from_80_percent_on(run):
    run.at(79_999)
    assert not warned(run)
    run.at(80_000)
    assert not warned(run, agent_id="a1")                     # a subagent's call does not use it up
    text = warned(run, tool="mcp__beacon__ledger_view")
    assert "at 80000 of 100000 tokens" in text and "record it with the beacon tools" in text
    assert not warned(run)
    run.at(90_000, sid="s2")
    assert warned(run, sid="s2") and not warned(run, sid="s2")


# ------------------------------------------------------------------ the size of the next turn
def turn(n, tools=(), mid="m1", out=0, parent=None):
    return json.dumps({"type": "assistant", "session_id": "s1", "parent_tool_use_id": parent, "message": {
        "id": mid, "role": "assistant", "usage": {"input_tokens": n, "output_tokens": out},
        "content": [{"type": "tool_use", "id": t, "name": "Read", "input": {}} for t in tools]}})


def result(tool, content, parent=None):
    return json.dumps({"type": "user", "session_id": "s1", "parent_tool_use_id": parent, "message": {
        "role": "user", "content": [{"type": "tool_result", "tool_use_id": tool, "content": content}]}})


def test_the_next_turn_is_projected_from_the_output_and_all_results():
    f = _new_found()
    for line in (turn(1000, ["a"], out=50), turn(1000, ["b"], out=50), result("a", "x" * 9000)):
        _absorb(f, line)
    assert f["open_tools"] == {"b"} and f["results"] == 1       # one message over two lines is one turn
    _absorb(f, result("b", [{"type": "text", "text": "é" * 4500}, {"type": "image", "source": {"data": "A" * 10**6}}]))
    _absorb(f, result("c", "x" * 10**6, parent="toolu_1"))      # a subagent's own result
    assert not f["open_tools"]
    assert projected_context(f) == int(1000 + 50 + 18000 / BYTES_PER_TOKEN + 1600)
    _absorb(f, turn(12_000, ["d"], mid="m2"))
    assert projected_context(f) < 12_010 and f["results"] == 0 and f["open_tools"] == {"d"}


# ------------------------------------------------------------------ the runner against a fake CLI
FAKE = textwrap.dedent('''\
    import json, sys, time
    for step in json.load(open(sys.argv[0] + ".json")):
        if isinstance(step, (int, float)):
            time.sleep(step)
        else:
            print(step if isinstance(step, str) else json.dumps(step), flush=True)
''')
END = {"type": "result", "subtype": "success", "is_error": False, "session_id": "s1", "result": "ok"}


@pytest.fixture
def cli(tmp_path, make_run):
    script, wrapper = tmp_path / "fake.py", tmp_path / "claude"
    script.write_text(FAKE)
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    L = make_run()

    def go(*steps, resume=None):
        (tmp_path / "fake.py.json").write_text(json.dumps(steps))
        r = CliRunner(cwd=str(tmp_path), run=L.dir, claude=str(wrapper))
        r.context_limit = LIMIT
        t0 = time.monotonic()
        res = r.run(FRESH_PROMPT, resume=resume)
        res.seconds, res.dir = time.monotonic() - t0, L.dir
        return res
    return go


posix = pytest.mark.skipif(os.name != "posix", reason="a shell wrapper as the fake CLI")
BIG = "x" * int(40_000 * BYTES_PER_TOKEN)


@posix
def test_a_result_too_big_for_the_limit_ends_the_session_before_the_next_turn(cli):
    res = cli(turn(30_000), turn(80_000, ["a"], mid="m2"), result("a", BIG), 1.5, turn(120_000, mid="m3"), 30, END)
    assert res.context_ceiling and res.error_kind == "" and res.seconds < 15
    assert res.context_tokens == 80_000 <= CONTEXT_CEILING_FACTOR * LIMIT      # the turn at 120k never came
    assert res.context_projected >= 119_000 and res.unread.startswith("Read")
    with open(os.path.join(res.dir, "context.json"), encoding="utf-8") as fh:
        assert json.load(fh)["ended"]["unread"] == res.unread


@posix
def test_the_cut_waits_for_every_call_of_the_turn(cli):
    res = cli(turn(30_000), turn(80_000, ["a", "b"], mid="m2"), result("a", BIG), 2.5, result("b", "recorded"), 30)
    assert res.context_ceiling and res.seconds >= 2.5


@posix
def test_a_session_that_fits_or_ends_by_itself_is_not_cut(cli):
    res = cli(turn(30_000), turn(80_000, ["a"], mid="m2"), result("a", "x" * 20_000), 1, turn(90_000, mid="m3"), END)
    assert not res.context_ceiling and res.context_tokens == 90_000 and res.unread == ""
    # past the ceiling, but its last turn is over: its Stop gets to decide
    res = cli(turn(30_000), turn(115_000, mid="m2"), 3, END)
    assert not res.context_ceiling and res.context_projected == 0


@posix
def test_a_fresh_session_gets_room_to_work_when_it_starts_near_the_limit(cli):
    cli(turn(95_000), END)
    assert read_context_limit(cli(turn(95_000), END).dir, "s1") == (95_000, 120_000)
    assert read_context_limit(cli(turn(40_000), END).dir, "s1") == (40_000, LIMIT)
    assert read_context_limit(cli(turn(95_000), END, resume="s1").dir, "s1") == (95_000, LIMIT)


@posix
def test_the_idle_cut_respects_the_room_of_a_fresh_session(cli, monkeypatch):
    monkeypatch.setattr(watchdog, "CEILING_IDLE_S", 1.0)
    # its text is out and its first long tool call is still being written: no tool runs, but it is not idle
    steps = turn(115_000), 4, turn(115_000, ["a"]), result("a", "ok"), END
    assert not cli(*steps).context_ceiling
    assert cli(*steps, resume="s1").context_ceiling                 # no raised limit there: the idle cut still works
    res = cli(turn(115_000), turn(155_000, mid="m2"), 30)           # past 1.1x the raised limit of 140k
    assert res.context_ceiling and read_context_limit(res.dir, "s1") == (155_000, 140_000)


@posix
def test_a_turn_after_the_cut_keeps_the_trace_of_the_end(cli, monkeypatch):
    stop = CliRunner.stop

    def late(self):                      # the turn in flight still comes out while the session is being stopped
        time.sleep(2)
        stop(self)
    monkeypatch.setattr(CliRunner, "stop", late)
    res = cli(turn(30_000), turn(80_000, ["a"], mid="m2"), result("a", BIG), 1, turn(120_000, mid="m3"), 30)
    assert res.context_ceiling and res.context_tokens == 120_000
    with open(os.path.join(res.dir, "context.json"), encoding="utf-8") as fh:
        d = json.load(fh)
    assert d["tokens"] == 120_000 and d["ended"]["unread"] == res.unread != ""


# ------------------------------------------------------------------ the next session, once
class Runner:
    context_limit = 0

    def __init__(self, L, *steps):
        self.L, self.steps, self.calls, self.contexts = L, list(steps), [], []

    def run(self, prompt, resume=None):
        self.calls.append((prompt, resume))
        sid = f"new{len(self.calls)}"
        out = hooks.session_start(self.L.dir, {"session_id": sid, "source": "startup"})
        self.contexts.append(out["hookSpecificOutput"]["additionalContext"])
        return self.steps.pop(0)(self.L, sid)

    def stop(self):
        pass


def decide(why):
    def step(L, sid):
        L.save_gate(L.gate_state(), {"action": "allow", "why": why, "session": sid})
        return SessionResult(session_id=sid, context_tokens=LIMIT)
    return step


def go(L, *steps):
    r = Runner(L, *steps)
    return watch(L.dir, r, clock=lambda: 1e6, sleep=lambda s: None, log=lambda *_: None), r


def test_the_next_session_is_told_which_results_were_never_read(run):
    def cut(L, sid):
        return SessionResult(session_id=sid, context_tokens=80_000, context_ceiling=True, context_projected=121_000,
                             unread="Read {\"file_path\": \"big.log\"}")
    out, r = go(run, cut, decide("lighthouse_dry"))
    assert out["rotations"] == 1 and r.calls[1] == (ROTATED_PROMPT, None)
    assert "big.log" in r.contexts[1] and "by the watch" in r.contexts[1]
    rot = Ledger.open(run.dir).rotations()[-1]
    assert rot["context_tokens"] == 80_000 and rot["projected"] == 121_000 and rot["how"] == "ceiling"


@pytest.mark.parametrize("how", ["stop", "ceiling", "recorded"])
def test_a_watch_that_died_after_the_end_goes_on_once(run, how):
    hooks.session_start(run.dir, {"session_id": "s1", "source": "startup"})
    run.at(LIMIT + 1)
    if how == "stop":                    # the gate let the session end; the watch died before it recorded that
        run.save_gate(run.gate_state(), {"action": "allow", "why": "context_rotate", "session": "s1"})
    elif how == "ceiling":               # the runner cut it; no gate decision at all
        write_context(run.dir, "s1", LIMIT + 1, limit=LIMIT, ended={"projected": 112_000, "unread": "Bash make"})
    else:                                # it died after recording, before the next session started
        run.record("rotate", {"n": 1, "session": "s1", "context_tokens": LIMIT + 1, "how": "stop", "why": "context"},
                   actor="watchdog")
    _, r = go(run, decide("lighthouse_dry"))
    assert r.calls == [(ROTATED_PROMPT, None)] and "(100001 context tokens)" in r.contexts[0]
    assert ("Bash make" in r.contexts[0]) == (how == "ceiling")
    _, r = go(run, decide("lighthouse_dry"))             # one more watch: that rotation is over
    assert r.calls == [(FRESH_PROMPT, None)] and "context rotation" not in r.contexts[0]
    assert [x["session"] for x in Ledger.open(run.dir).rotations()] == ["s1"]


def test_a_session_that_did_not_end_for_a_rotation_is_not_recovered(run):
    hooks.session_start(run.dir, {"session_id": "s1", "source": "startup"})
    run.at(LIMIT + 1)
    run.save_gate(run.gate_state(), {"action": "block", "why": "open_work", "session": "s1"})
    out, r = go(run, decide("lighthouse_dry"))
    assert out["rotations"] == 0 and r.calls == [(FRESH_PROMPT, None)]


def test_the_text_of_an_unread_call_can_always_be_stored(run):
    f = _new_found()
    _absorb(f, json.dumps({"type": "assistant", "session_id": "s1", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "echo \ud83d é"}}]}}))
    _absorb(f, result("a", "x"))
    assert watchdog._unread(f) == 'Bash {"command": "echo ? é"}'


def test_a_context_file_with_unstorable_text_does_not_stop_the_next_watch(run):
    hooks.session_start(run.dir, {"session_id": "s1", "source": "startup"})
    write_context(run.dir, "s1", LIMIT, limit=LIMIT, ended={"projected": 112_000, "unread": "Bash \ud83d"})
    _, r = go(run, decide("lighthouse_dry"))
    assert r.calls == [(ROTATED_PROMPT, None)] and "Bash ?" in r.contexts[0]
