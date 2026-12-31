"""max_session_context_tokens: a worker session whose context grew past the threshold is rotated (it ends, and a
fresh session without --resume continues from the ledger), at its next Stop or, with no Stop, by the watch at its ceiling.
"""
import json
import os
import stat
import sys
import textwrap
import time

import pytest

from beacon import hooks
from beacon.gate import on_stop
from beacon.ledger import DEFAULT_CONFIG, Ledger, LedgerError
from beacon.watchdog import (CONTEXT_FILE, FRESH_PROMPT, ROTATED_PROMPT, CliRunner, SessionResult, _absorb,
                             _new_found, context_tokens, read_context, watch, write_context)


def usage_line(n, sid="sess-1", parent=None):
    """One stream-json assistant line whose context is n tokens (split over the three fields)."""
    return json.dumps({"type": "assistant", "session_id": sid, "parent_tool_use_id": parent,
                       "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}],
                                   "usage": {"input_tokens": 10, "cache_read_input_tokens": n - 110,
                                             "cache_creation_input_tokens": 100, "output_tokens": 50}}})


def stop(L, sid="s1", rotate=True):
    return on_stop(L, {"session_id": sid, "last_assistant_message": "Working on it."}, rotate=rotate)


def busy(L):
    a = L.add_node("P1", "an approach in progress", kind="approach")
    L.start(a)
    return a


class FakeRunner:
    def __init__(self, L, steps):
        self.L, self.steps, self.calls, self.limits = L, list(steps), [], []
        self.context_limit = 0

    def run(self, prompt, resume=None):
        self.calls.append((prompt, resume))
        self.limits.append(self.context_limit)
        return self.steps.pop(0)(self.L)

    def stop(self):
        pass


def gate_says(L, action, why):
    L.save_gate(L.gate_state(), {"action": action, "why": why})


def run_watch(L, steps):
    r = FakeRunner(L, steps)
    out = watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=lambda s: None, log=lambda *_: None)
    return out, r


def watch_events(L):
    with open(os.path.join(L.dir, "watch.jsonl"), encoding="utf-8") as fh:
        return [json.loads(x) for x in fh]


# ------------------------------------------------------------------ measuring the context
def test_context_rotation_context_size_from_the_stream():
    assert context_tokens({"input_tokens": 5, "cache_read_input_tokens": 200_000,
                           "cache_creation_input_tokens": 1_000, "output_tokens": 9_999}) == 201_005
    assert context_tokens(None) == 0 and context_tokens({"input_tokens": "x"}) == 0
    found = _new_found()
    _absorb(found, usage_line(120_000))
    _absorb(found, usage_line(900_000, parent="toolu_1"))   # a subagent's turn: its own context, not ours
    assert found["context_tokens"] == 120_000
    _absorb(found, usage_line(130_000))                      # the latest main-session message wins
    assert found["context_tokens"] == 130_000


def test_context_rotation_context_file_is_per_session(tmp_path):
    write_context(str(tmp_path), "sess-1", 123)
    assert read_context(str(tmp_path), "sess-1") == 123
    assert read_context(str(tmp_path), "sess-2") == 0 and read_context(str(tmp_path), "") == 0
    (tmp_path / CONTEXT_FILE).write_text("{broken")
    assert read_context(str(tmp_path), "sess-1") == 0


# ------------------------------------------------------------------ config
def test_context_rotation_config_validation(make_run):
    assert DEFAULT_CONFIG["max_session_context_tokens"] == 300_000
    L = make_run()
    assert L.config()["max_session_context_tokens"] == 300_000
    for bad in (-1, 1.5, "300000", True, None):
        with pytest.raises(LedgerError, match="integer >= 0"):
            L.set_config("max_session_context_tokens", bad)
    L.set_config("max_session_context_tokens", 0)
    L.set_config("max_session_context_tokens", 150_000)
    assert L.config()["max_session_context_tokens"] == 150_000
    with pytest.raises(LedgerError, match="integer >= 0"):
        make_run(max_session_context_tokens=-5)


# ------------------------------------------------------------------ the Stop gate
def test_context_rotation_below_threshold_nothing_changes(make_run):
    L = make_run(max_session_context_tokens=100_000, k_stall=99, k_idle=99)
    busy(L)
    write_context(L.dir, "s1", 99_999)
    d = stop(L)
    assert d.action == "block" and d.why == "open_work"


def test_context_rotation_gate_lets_the_session_end_at_the_threshold(make_run):
    L = make_run(max_session_context_tokens=100_000, k_stall=99, k_idle=99)
    busy(L)
    write_context(L.dir, "s1", 100_000)
    d = stop(L)
    assert d.action == "allow" and d.why == "context_rotate" and "100000 context tokens" in d.report
    # another session's size, or an interactive session (no watchdog), is never rotated
    assert stop(L, sid="s2").action == "block"
    assert stop(L, rotate=False).action == "block"


def test_context_rotation_zero_disables(make_run):
    L = make_run(max_session_context_tokens=0, k_stall=99, k_idle=99)
    busy(L)
    write_context(L.dir, "s1", 5_000_000)
    assert stop(L).action == "block"


# ------------------------------------------------------------------ the watch
def test_context_rotation_next_session_is_fresh_with_rotation_context(make_run):
    L = make_run(max_session_context_tokens=100_000)

    def rotated(L):
        gate_says(L, "allow", "context_rotate")
        return SessionResult(session_id="s1", context_tokens=104_000)

    def done(L):
        gate_says(L, "allow", "lighthouse_dry")
        return SessionResult(session_id="s2")
    out, r = run_watch(L, [rotated, done])
    assert out["why"] == "gate_lighthouse_dry" and out["sessions"] == 2 and out["rotations"] == 1
    assert r.calls == [(FRESH_PROMPT, None), (ROTATED_PROMPT, None)]      # fresh: no --resume
    assert r.limits == [100_000, 100_000]                                  # the runner knows the threshold
    rot = [e for e in watch_events(L) if e["event"] == "rotate"]
    assert len(rot) == 1 and rot[0]["context_tokens"] == 104_000 and rot[0]["how"] == "stop" \
        and rot[0]["why"] == "context" and rot[0]["threshold"] == 100_000
    L2 = Ledger.open(L.dir)
    assert [x["context_tokens"] for x in L2.rotations()] == [104_000]
    assert "rotations: 1 (last: 104000 context tokens" in L2.rotation_line()
    # the fresh session's SessionStart says it continues from the ledger after a rotation, once
    ctx = hooks.session_start(L.dir, {"session_id": "s2", "source": "startup"})["hookSpecificOutput"]
    assert "FRESH session after a context rotation" in ctx["additionalContext"]
    assert "(104000 context tokens)" in ctx["additionalContext"]
    ctx = hooks.session_start(L.dir, {"session_id": "s3", "source": "startup"})["hookSpecificOutput"]
    assert "context rotation" not in ctx["additionalContext"]
    L2.close()


def test_context_rotation_hard_ceiling_in_the_watch(make_run):
    """No Stop came: the runner ended the session at its ceiling; the watch rotates (not a failure, no backoff)."""
    L = make_run(max_session_context_tokens=100_000)

    def ceiling(L):
        gate_says(L, "block", "open_work")            # an earlier Stop of this session blocked
        return SessionResult(session_id="s1", exit_code=130, context_tokens=151_000, context_ceiling=True)

    def done(L):
        gate_says(L, "allow", "no_open_problems")
        return SessionResult(session_id="s2")
    out, r = run_watch(L, [ceiling, done])
    assert out["why"] == "gate_no_open_problems" and out["rotations"] == 1
    assert r.calls[1] == (ROTATED_PROMPT, None)
    rot = [e for e in watch_events(L) if e["event"] == "rotate"]
    assert rot[0]["how"] == "ceiling" and rot[0]["context_tokens"] == 151_000
    assert not [e for e in watch_events(L) if e["event"] == "wait"]


def test_context_rotation_counts_toward_max_sessions_like_any_session(make_run):
    L = make_run(max_session_context_tokens=100_000)

    def rotated(L):
        gate_says(L, "allow", "context_rotate")
        return SessionResult(session_id="s", context_tokens=100_000)
    r = FakeRunner(L, [rotated, rotated])
    out = watch(L.dir, r, max_sessions=2, clock=lambda: 1.0, sleep=lambda s: None, log=lambda *_: None)
    assert out["why"] == "max_sessions" and out["sessions"] == 2 and out["rotations"] == 2


# ------------------------------------------------------------------ the real runner against a fake CLI
FAKE = textwrap.dedent('''\
    import json, os, sys, time
    n = int(os.environ["FAKE_CONTEXT"])
    emit = lambda o: print(json.dumps(o), flush=True)
    emit({"type": "system", "subtype": "init", "session_id": "sess-1"})
    emit({"type": "assistant", "session_id": "sess-1", "parent_tool_use_id": None,
          "message": {"role": "assistant", "content": [], "usage": {"input_tokens": 10,
                      "cache_read_input_tokens": n - 10, "cache_creation_input_tokens": 0}}})
    if os.environ.get("FAKE_MODE") == "hang":
        time.sleep(60)
    emit({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-1", "result": "ok"})
''')


@pytest.fixture
def fake_cli(tmp_path):
    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE)
    wrapper = tmp_path / "claude"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    return str(wrapper)


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_context_rotation_hard_ceiling_runner_ends_the_session(make_run, fake_cli, tmp_path, monkeypatch):
    L = make_run()
    monkeypatch.setenv("FAKE_CONTEXT", "150000")
    monkeypatch.setenv("FAKE_MODE", "hang")
    monkeypatch.setattr("beacon.watchdog.CEILING_IDLE_S", 1.0)
    r = CliRunner(cwd=str(tmp_path), run=L.dir, claude=fake_cli)
    r.context_limit = 100_000
    t0 = time.time()
    res = r.run(FRESH_PROMPT, resume="sess-1")       # a fresh session starting this large gets room first
    assert time.time() - t0 < 30
    assert res.context_ceiling and res.error_kind == "" and res.context_tokens == 150_000
    assert any("context reached 150000" in n for n in res.notices)
    assert read_context(L.dir, "sess-1") == 150_000          # what the Stop gate reads


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_context_rotation_runner_below_ceiling_or_disabled(make_run, fake_cli, tmp_path, monkeypatch):
    L = make_run()
    monkeypatch.setenv("FAKE_MODE", "ok")
    for limit, n in ((100_000, 149_999), (0, 5_000_000)):
        monkeypatch.setenv("FAKE_CONTEXT", str(n))
        r = CliRunner(cwd=str(tmp_path), run=L.dir, claude=fake_cli)
        r.context_limit = limit
        res = r.run(FRESH_PROMPT)
        assert not res.context_ceiling and res.error_kind == "" and res.context_tokens == n


INHERITED_SIGINT_SCRIPT = textwrap.dedent('''
    import json, signal, sys, threading, time
    from beacon import watchdog
    from beacon.watchdog import FRESH_PROMPT, CliRunner
    watchdog.CEILING_IDLE_S = 1.0
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN      # inherited, as under `nohup ... &`
    run_dir, cwd, claude = sys.argv[1:4]
    out = {}

    def one(key):
        r = CliRunner(cwd=cwd, run=run_dir, claude=claude)
        r.context_limit = 100_000
        t0 = time.time()
        try:
            res = r.run(FRESH_PROMPT, resume="sess-1")
            out[key] = {"s": time.time() - t0, "ceiling": res.context_ceiling, "tokens": res.context_tokens}
        except Exception as e:                                       # preexec_fn failing in a thread, say
            out[key] = {"error": repr(e)}

    one("main")
    t = threading.Thread(target=one, args=("thread",))               # the runner started off the main thread
    t.start()
    t.join()
    print(json.dumps(out))
''')


@pytest.mark.skipif(os.name != "posix", reason="POSIX signal dispositions")
def test_context_rotation_inherited_sigint_ignored_child_still_ends_promptly(make_run, fake_cli, tmp_path):
    """A beacon started with SIGINT ignored (a background job of a non-interactive shell: P15's suite run)
    must not hand that ignore to the session it later ends with SIGINT; otherwise the graceful step is lost
    and the session ends 30 s late, at SIGTERM. Run the hard-ceiling path in a Python whose SIGINT is SIG_IGN
    from the start, from the main thread and from a worker thread (preexec_fn runs in either)."""
    import signal
    import subprocess
    L = make_run()
    env = dict(os.environ, FAKE_CONTEXT="150000", FAKE_MODE="hang",
               PYTHONPATH=os.pathsep.join(filter(None, [os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), os.environ.get("PYTHONPATH", "")])))
    r = subprocess.run([sys.executable, "-c", INHERITED_SIGINT_SCRIPT, L.dir, str(tmp_path), fake_cli],
                       env=env, capture_output=True, text=True, timeout=200,
                       preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    for key in ("main", "thread"):
        assert "error" not in out[key], out
        assert out[key]["ceiling"] and out[key]["tokens"] == 150_000, out
        assert out[key]["s"] < 20, out                               # without the fix: ~32 s (SIGTERM step)
