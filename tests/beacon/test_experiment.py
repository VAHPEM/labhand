"""beacon experiment mode (beacon/EXPERIMENT.md): the `inconclusive` status, persisted spend, hard run budgets,
stall stops without the lighthouse, no follow-up / step-back pressure, and default mode unchanged.
VM-free, no Claude Code, no network."""
import json
import os

import pytest

from beacon import cli
from beacon.gate import STEP_BACK, on_stop
from beacon.ledger import DEFAULT_CONFIG, Ledger, LedgerError
from beacon.watchdog import SessionResult, classify_end, result_tokens, watch, _session_result, _new_found

EXP = {"experiment_mode": True}


# ------------------------------------------------------------------ helpers
def gate_says(L, action, why):
    L.save_gate(L.gate_state(), {"action": action, "why": why})


class FakeRunner:
    """The watchdog test pattern: each step(L) plays one session and returns its SessionResult."""

    def __init__(self, L, steps, max_budget_usd=None):
        self.L, self.steps, self.calls, self.caps = L, list(steps), [], []
        self.max_budget_usd = max_budget_usd

    def run(self, prompt, resume=None):
        self.calls.append((prompt, resume))
        self.caps.append(self.max_budget_usd)
        return self.steps.pop(0)(self.L)

    def stop(self):
        pass


def session(sid, cost=0.0, tokens=0, kind="", why="open_work"):
    def step(L):
        gate_says(L, "block", why)
        return SessionResult(session_id=sid, cost_usd=cost, tokens=tokens, is_error=bool(kind), error_kind=kind)
    return step


def run_watch(L, steps, runner_cap=None, **kw):
    r = FakeRunner(L, steps, max_budget_usd=runner_cap)
    out = watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=lambda s: None, log=lambda *_: None, **kw)
    return out, r


def stop(L, text="Done for now.", lighthouse=None, followup=None, rotate=False, session_id="s1"):
    return on_stop(L, {"session_id": session_id, "last_assistant_message": text}, lighthouse=lighthouse,
                   followup=followup, rotate=rotate)


class StubLighthouse:
    def __init__(self, add=True):
        self.add, self.calls = add, []

    def __call__(self, L, task, focus, cfg):
        self.calls.append(task)
        if not self.add:
            return {"status": "empty", "added": [], "detail": "nothing new"}
        nid = L.add_node("P1", f"lighthouse idea {len(self.calls)}", kind="approach", source="lighthouse",
                         actor="lighthouse")
        return {"status": "ok", "added": [nid], "added_desc": [nid]}


def events(L, etype):
    return [dict(e, payload=json.loads(e["payload"])) for e in L.events(etype=etype)]


def three(make_run, **cfg):
    return make_run([{"title": "Measure effect one"}, {"title": "Measure effect two"},
                     {"title": "Measure effect three"}], **cfg)


# ------------------------------------------------------------------ 1. config
def test_config_defaults_and_validation(make_run, tmp_path, capsys):
    for k, v in (("experiment_mode", False), ("budget_sessions", 0), ("budget_usd", 0), ("budget_tokens", 0)):
        assert DEFAULT_CONFIG[k] == v
    assert make_run().config()["experiment_mode"] is False
    for bad in ({"experiment_mode": "yes"}, {"budget_sessions": -1}, {"budget_usd": True}, {"budget_tokens": 1.5},
                {"budget_usd": -0.5}, {"budget_sessions": True}, {"budget_usd": "5"}):
        with pytest.raises(LedgerError):
            make_run(**bad)
    L = make_run(**EXP, budget_usd=2.5)
    for k, v in (("experiment_mode", "yes"), ("budget_sessions", -1), ("budget_usd", True), ("budget_tokens", "x")):
        with pytest.raises(LedgerError):
            L.set_config(k, v, actor="orchestrator")
    L.set_config("budget_usd", 7.25, actor="orchestrator")
    L.set_config("budget_sessions", 3, actor="orchestrator")
    assert L.config()["budget_usd"] == 7.25 and L.config()["budget_sessions"] == 3
    assert L.verify_integrity()[0]
    # beacon init --set coerces the types (true / 4 / 12.5 / 0)
    ck = tmp_path / "ck.md"
    ck.write_text("- [ ] Measure the thing\n")
    assert cli.main(["init", str(tmp_path / "exprun"), "--checklist", str(ck), "--set", "experiment_mode=true",
                     "--set", "budget_sessions=4", "--set", "budget_usd=12.5", "--set", "budget_tokens=0"]) == 0
    cfg = Ledger.open(str(tmp_path / "exprun")).config()
    assert cfg["experiment_mode"] is True and cfg["budget_sessions"] == 4 and cfg["budget_usd"] == 12.5
    assert cfg["budget_tokens"] == 0
    assert "warning" not in capsys.readouterr().err
    # a budget without the mode: created, with a warning
    assert cli.main(["init", str(tmp_path / "plain"), "--checklist", str(ck), "--set", "budget_sessions=2"]) == 0
    assert "without experiment_mode" in capsys.readouterr().err
    assert cli.main(["init", str(tmp_path / "bad"), "--checklist", str(ck), "--set", "experiment_mode=yes"]) == 2


# ------------------------------------------------------------------ 2. sessions budget
def test_budget_sessions_ends_cleanly(make_run):
    L = make_run([{"title": "Measure effect one"}, {"title": "Measure effect two"},
                  {"title": "Measure effect three"}, {"title": "Measure effect four"}], **EXP, budget_sessions=2)
    s1 = L.add_node("P1", "hypothesis one")
    a1 = L.add_node(s1, "test it on the bench")
    L.start(a1)
    q = L.ask("need_info", "which dataset is the reference one?", node_id=a1)
    b = L.add_node("P2", "hypothesis two")
    L.set_status(b, "blocked", reason="waiting for a measurement window")
    L.set_status("P3", "blocked", reason="no access to the bench yet")
    e = L.attach_evidence("P4", "the measured result", content="effect = 0.42")[0]
    L.propose_done("P4", "effect is 0.42", [e])
    assert L.node("P4")["status"] == "pending_verification"
    out, r = run_watch(L, [session("s1"), session("s2"), session("s3")])
    assert out["why"] == "budget_sessions" and len(r.calls) == 2
    assert "set inconclusive: P1, P2, P3" in out["detail"]
    L = Ledger.open(L.dir)
    for pid in ("P1", "P2", "P3"):
        n = L.node(pid)
        assert n["status"] == "inconclusive" and "budget_sessions" in n["reason"]
    assert L.node("P4")["status"] == "pending_verification"
    assert L.node(s1)["status"] == "abandoned" and L.node(a1)["status"] == "abandoned"
    assert L.node(b)["status"] == "abandoned" and "P2 inconclusive" in L.node(b)["reason"]
    assert [x for x in L.questions() if x["id"] == q["qid"]][0]["status"] == "obsolete"
    settle = events(L, "budget_settle")
    assert len(settle) == 1 and settle[0]["actor"] == "watchdog"
    assert settle[0]["payload"]["problems"] == ["P1", "P2", "P3"] and settle[0]["payload"]["why"] == "budget_sessions"
    assert settle[0]["payload"]["spent"]["sessions"] == 2 and settle[0]["payload"]["budget"]["budget_sessions"] == 2
    assert events(L, "watch_end")[-1]["payload"]["why"] == "budget_sessions"
    assert os.path.exists(os.path.join(L.dir, "REPORT.md"))
    end = [json.loads(x) for x in open(os.path.join(L.dir, "watch.jsonl"))][-1]
    assert end["event"] == "end" and end["why"] == "budget_sessions"
    assert L.verify_integrity()[0]


# ------------------------------------------------------------------ 3. usd / tokens budgets
def test_budget_usd_and_tokens(make_run):
    L = make_run(**EXP, budget_usd=5)
    out, r = run_watch(L, [session("s1", cost=3.0), session("s2", cost=3.0), session("s3", cost=3.0)])
    assert out["why"] == "budget_usd" and len(r.calls) == 2
    assert r.caps == [5.0, 2.0]                     # session 2 capped at the remaining budget
    assert all(p["status"] == "inconclusive" for p in Ledger.open(L.dir).problems())
    # a --session-budget-usd below the remainder wins; above it, the remainder wins
    L2 = make_run(**EXP, budget_usd=5)
    out, r = run_watch(L2, [session("a", cost=3.0), session("b", cost=3.0)], runner_cap=2.5)
    assert r.caps == [2.5, 2.0] and out["why"] == "budget_usd"
    # cost 0 with tokens -> the token budget
    L3 = make_run(**EXP, budget_tokens=1000)
    out, r = run_watch(L3, [session("t1", tokens=600), session("t2", tokens=600), session("t3", tokens=600)])
    assert out["why"] == "budget_tokens" and len(r.calls) == 2
    assert r.caps == [None, None]                   # no money budget: the runner's cap is left alone
    # tokens of sessions that report a cost do not count toward the token budget
    L4 = make_run(**EXP, budget_tokens=1000, budget_sessions=3)
    out, r = run_watch(L4, [session("c1", cost=0.5, tokens=900), session("c2", cost=0.5, tokens=900),
                            session("c3", cost=0.5, tokens=900)])
    assert out["why"] == "budget_sessions" and len(r.calls) == 3


def test_spend_takes_max_per_session_id_and_result_tokens(make_run):
    L = make_run(**EXP)
    L.record_spend("s1", 1, 1.0, 100, False)
    L.record_spend("s1", 2, 1.5, 150, False)        # resumed: running total
    L.record_spend("s2", 3, 0.0, 70, False)
    L.record_spend("s3", 4, 0.0, 30, True)          # rate-limited
    assert L.spent() == {"sessions": 3, "usd": 1.5, "tokens": 100}
    assert result_tokens({"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 3,
                          "cache_read_input_tokens": 4}) == 10
    assert result_tokens(None) == 0
    found = _new_found()
    found["result"] = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.2,
                       "usage": {"input_tokens": 5, "output_tokens": 6, "cache_read_input_tokens": 7}}
    assert _session_result(found, 0).tokens == 18


# ------------------------------------------------------------------ 4. restart
def test_spend_survives_watch_restart(make_run):
    L = make_run(**EXP, budget_sessions=3)
    out, r = run_watch(L, [session("s1"), session("s2")], max_sessions=2)
    assert out["why"] == "max_sessions"
    L = Ledger.open(L.dir)
    assert L.spent()["sessions"] == 2
    out, r = run_watch(L, [session("s3"), session("s4"), session("s5")])
    assert out["why"] == "budget_sessions" and len(r.calls) == 1


# ------------------------------------------------------------------ 5. rate limits
def test_rate_limited_sessions_not_counted(make_run):
    L = make_run(**EXP, budget_sessions=2)
    out, r = run_watch(L, [session("s1"), session("s2", kind="rate_limit"), session("s2"), session("s3")])
    assert out["why"] == "budget_sessions" and len(r.calls) == 3
    sp = events(Ledger.open(L.dir), "spend")
    assert [e["payload"]["limited"] for e in sp] == [False, True, False]
    assert all(e["actor"] == "watchdog" for e in sp)


# ------------------------------------------------------------------ 6. max_budget result
# The result line of a session the CLI stopped at --max-budget-usd. Measured 2026-11-30 outside a beacon run
# (CLI print mode, --max-budget-usd 0.01, stream-json, "say ok"; exit code 1): result is null, so only the
# subtype tells. The cap overshoots by up to one turn (0.147 USD spent on a 0.01 cap).
MAX_BUDGET_RESULT = {"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
                     "result": None, "total_cost_usd": 0.1468554, "num_turns": 1, "session_id": "s2"}


def test_max_budget_result_is_clean_end(make_run):
    assert classify_end(MAX_BUDGET_RESULT, [], 1) == "max_budget"
    # the subtype alone decides: another error subtype is not a budget end, whatever its text says
    assert classify_end(dict(MAX_BUDGET_RESULT, subtype="error_during_execution", result="budget"), [], 1) != \
        "max_budget"
    L = make_run(**EXP, budget_usd=5)

    def capped(L):          # stops at the remaining budget, its Stop hook never ran (no gate decision)
        return SessionResult(session_id="s2", cost_usd=1.99, is_error=True, error_kind="max_budget",
                             subtype="error_max_budget_usd")
    out, r = run_watch(L, [session("s1", cost=3.0), capped, session("s3")])
    # no retry, no resume: the next loop top ends the run on the money budget (1.99 < 2.0 left still counts:
    # the CLI said the remaining budget was reached)
    assert out["why"] == "budget_usd" and len(r.calls) == 2 and r.calls[1][1] is None
    # default mode: a max_budget end is a clean end (no backoff), the run goes on
    L2 = make_run()
    sleeps = []

    def capped2(L):
        return SessionResult(session_id="x", is_error=True, error_kind="max_budget")
    r2 = FakeRunner(L2, [capped2, capped2, session("y"), session("z")], max_budget_usd=1.0)
    out = watch(L2.dir, r2, clock=lambda: 1_000_000.0, sleep=sleeps.append, log=lambda *_: None, max_sessions=4)
    assert out["why"] == "max_sessions" and not sleeps and r2.caps == [1.0] * 4


# ------------------------------------------------------------------ 7. gate accepts inconclusive
def test_stop_gate_accepts_inconclusive(make_run):
    L = make_run(**EXP)
    L.set_status("P1", "inconclusive", reason="the effect is below the noise floor", actor="orchestrator")
    a = L.add_node("P2", "an approach that is running")
    L.start(a)
    assert stop(L).why == "open_work"
    e = L.attach_evidence(a, "the answer", content="42")[0]
    L.propose_done("P2", "42", [e])
    L.verify("P2", True, actor="human")
    d = stop(L)
    assert d.action == "allow" and d.why == "no_open_problems"


# ------------------------------------------------------------------ 8. who sets inconclusive
def test_orchestrator_sets_inconclusive_with_reason(make_run):
    L = three(make_run)
    s = L.add_node("P1", "a hypothesis")
    a = L.add_node(s, "an approach under it")
    q = L.ask("need_info", "where is the reference trace?", node_id=a)
    with pytest.raises(LedgerError, match="orchestrator decides inconclusive"):
        L.set_status("P1", "inconclusive", reason="the worker thinks so", actor="worker")
    for short in ("", "short"):
        with pytest.raises(LedgerError, match="reason"):
            L.set_status("P1", "inconclusive", reason=short, actor="orchestrator")
    with pytest.raises(LedgerError, match="invalid status"):
        L.set_status(s, "inconclusive", reason="not a problem node at all", actor="orchestrator")
    prog = L.counter("progress")
    L.set_status("P1", "inconclusive", reason="three runs disagree by more than the effect", actor="orchestrator")
    assert L.counter("progress") == prog + 1
    ev = events(L, "status")[-1]
    assert ev["actor"] == "orchestrator" and ev["payload"]["to"] == "inconclusive"
    assert ev["payload"]["reason"].startswith("three runs") and set(ev["payload"]["closed"]) == {s, a}
    assert ev["payload"]["dropped"] == [q["qid"]]
    assert L.node(s)["status"] == L.node(a)["status"] == "abandoned"
    # settled like abandoned: no new work under it
    with pytest.raises(LedgerError):
        L.add_node("P1", "another idea for it")
    with pytest.raises(LedgerError):
        L.attach_evidence("P1", "more output", content="x")
    with pytest.raises(LedgerError):
        L.propose_done("P1", "x", [1])
    with pytest.raises(LedgerError):
        L.set_verify_cmd("P1", "true", actor="human")
    with pytest.raises(LedgerError):     # not twice
        L.set_status("P1", "inconclusive", reason="again with a reason", actor="human")
    L.reopen("P1", "one more try", actor="orchestrator")
    assert L.node("P1")["status"] == "in_progress"
    # the human too, also from pending_verification; not from done / abandoned / proposed
    e = L.attach_evidence("P2", "candidate output", content="maybe 3")[0]
    L.propose_done("P2", "maybe 3", [e])
    L.set_status("P2", "inconclusive", reason="the candidate is not enough evidence", actor="human")
    assert events(L, "status")[-1]["actor"] == "human"
    L.set_status("P3", "abandoned", reason="dropped by the human", actor="human")
    with pytest.raises(LedgerError, match="inconclusive is set from"):
        L.set_status("P3", "inconclusive", reason="from abandoned is refused", actor="human")
    L2 = make_run([{"title": "Only problem", "status": "done"}], problem_approval="human")
    with pytest.raises(LedgerError, match="inconclusive is set from"):
        L2.set_status("P1", "inconclusive", reason="from done is refused", actor="orchestrator")
    pid = L2.propose_problem("A proposed problem", "found while working")
    pid = pid if isinstance(pid, str) else pid.get("id")
    with pytest.raises(LedgerError, match="inconclusive is set from"):
        L2.set_status(pid, "inconclusive", reason="from proposed is refused", actor="orchestrator")
    # beacon (watchdog / gate) only from todo / in_progress / blocked; other actors never
    L3 = make_run()
    e = L3.attach_evidence("P1", "candidate output", content="maybe 4")[0]
    L3.propose_done("P1", "maybe 4", [e])
    with pytest.raises(LedgerError):
        L3.set_status("P1", "inconclusive", reason="budget spent on this one", actor="watchdog")
    for actor in ("lighthouse", "decider", "verifier"):
        with pytest.raises(LedgerError):
            L3.set_status("P2", "inconclusive", reason="not allowed for this actor", actor=actor)
    L3.set_status("P2", "inconclusive", reason="budget spent on this one", actor="gate")
    assert L.verify_integrity()[0] and L2.verify_integrity()[0] and L3.verify_integrity()[0]


def test_inconclusive_rechecks_status_inside_the_transaction(make_run):
    """A second process (another Ledger handle) settles the problem between set_status's check and its write
    transaction: the orchestrator's inconclusive must not overwrite it."""
    L = make_run(**EXP)
    other = Ledger.open(L.dir)
    real = L._mutate

    def racing(actor, etype, fn):
        L._mutate = real
        other.set_status("P1", "abandoned", reason="dropped by the human meanwhile", actor="human")
        return real(actor, etype, fn)
    L._mutate = racing
    with pytest.raises(LedgerError, match="P1 is abandoned"):
        L.set_status("P1", "inconclusive", reason="the effect is within the noise", actor="orchestrator")
    assert L.node("P1")["status"] == "abandoned" and L.verify_integrity()[0]


def _race(L, call):
    """Run `call` (another process's write) right before L's next write transaction."""
    real = L._mutate

    def racing(actor, etype, fn):
        L._mutate = real
        call()
        return real(actor, etype, fn)
    L._mutate = racing


def _with_evidence(L, pid):
    nid = L.add_node(pid, f"try {pid}", rationale="a hypothesis")
    nid = nid["id"] if isinstance(nid, dict) else nid
    L.attach_evidence(nid, f"output for {pid}", content=f"raw output {pid}")
    return [r["id"] for r in L.db.execute("SELECT id FROM evidence WHERE node_id LIKE ?", (pid + ".%",))]


def test_propose_done_does_not_reopen_a_concurrent_inconclusive(make_run):
    """Round 2 F01: the orchestrator settles the problem between propose_done's check and its write."""
    L = make_run(**EXP)
    other = Ledger.open(L.dir)
    ev = _with_evidence(L, "P1")
    _race(L, lambda: other.set_status("P1", "inconclusive", reason="the effect is within the noise",
                                      actor="orchestrator"))
    with pytest.raises(LedgerError, match="P1 is already inconclusive"):
        L.propose_done("P1", "answer", ev, actor="worker")
    assert L.node("P1")["status"] == "inconclusive" and L.verify_integrity()[0]


def test_verify_does_not_overwrite_a_concurrent_inconclusive(make_run):
    """Round 2 F01: the orchestrator settles a pending candidate while the human's verify is in flight."""
    L = make_run(**EXP)
    other = Ledger.open(L.dir)
    L.propose_done("P1", "answer", _with_evidence(L, "P1"), actor="worker")
    assert L.node("P1")["status"] == "pending_verification"
    _race(L, lambda: other.set_status("P1", "inconclusive", reason="the effect is within the noise",
                                      actor="orchestrator"))
    with pytest.raises(LedgerError, match="P1 is inconclusive, not pending_verification"):
        L.verify("P1", False, "not convincing", actor="human")
    assert L.node("P1")["status"] == "inconclusive"
    assert [L.node(i)["status"] for i in L.subtree_ids("P1")[1:]] == ["abandoned"]
    assert L.verify_integrity()[0]


class InterruptedRunner:
    """A session running (and spending) when the watch is stopped: the signal shield raises KeyboardInterrupt."""

    def __init__(self, partial=None):
        self.max_budget_usd, self.started, self.stopped, self.partial = None, 0, 0, partial

    def run(self, prompt, resume=None):
        self.started += 1
        raise KeyboardInterrupt

    def stop(self):
        self.stopped += 1

    def partial_result(self):
        return self.partial


def _watch_interrupted(L, partial=None):
    r = InterruptedRunner(partial)
    out = watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=lambda s: None, log=lambda *_: None)
    return out, r


def test_interrupted_session_counts_toward_budgets(make_run):
    """Round 2 F02: a watch stopped mid-session (ccbridge stop, a restart) still records that session's spend,
    so restarts do not leak the budget."""
    L = make_run(**EXP, budget_sessions=2)
    out, r = _watch_interrupted(L, SessionResult(session_id="s1", cost_usd=0.25, tokens=0))
    assert out["why"] == "interrupted" and r.started == 1 and r.stopped == 1
    assert Ledger.open(L.dir).spent() == {"sessions": 1, "usd": 0.25, "tokens": 0}
    out, r = _watch_interrupted(Ledger.open(L.dir))          # no result line yet: the session still counts
    assert out["why"] == "interrupted"
    L = Ledger.open(L.dir)
    assert L.spent()["sessions"] == 2 and L.budget_state()["exhausted"] == "budget_sessions"
    out, r = _watch_interrupted(L)
    assert out["why"] == "budget_sessions" and r.started == 0
    # the spend is recorded before the watch_end
    types = [e["type"] for e in L.events()]
    assert types.index("spend") < types.index("watch_end")


def test_interrupted_session_spend_without_partial_result(make_run):
    """A runner with no partial_result (or one that raises) still counts the session."""
    L = make_run(**EXP, budget_sessions=5)

    class Bare(InterruptedRunner):
        partial_result = None
    r = Bare()
    watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=lambda s: None, log=lambda *_: None)
    assert Ledger.open(L.dir).spent()["sessions"] == 1


def test_interrupted_session_default_mode_records_no_spend(make_run):
    L = make_run()
    out, r = _watch_interrupted(L, SessionResult(session_id="s1", cost_usd=0.25))
    assert out["why"] == "interrupted" and r.stopped == 1
    assert events(Ledger.open(L.dir), "spend") == []


def test_cli_runner_partial_result_reads_the_stream(tmp_path):
    from beacon.watchdog import CliRunner, _absorb
    r = CliRunner(str(tmp_path), str(tmp_path))
    assert r.partial_result() is None
    r.found = _new_found()
    _absorb(r.found, json.dumps({"type": "system", "subtype": "init", "session_id": "abc"}) + "\n")
    assert r.partial_result().session_id == "abc" and r.partial_result().cost_usd == 0.0
    _absorb(r.found, json.dumps({"type": "result", "subtype": "success", "session_id": "abc",
                                 "total_cost_usd": 0.4, "result": "ok", "num_turns": 2}) + "\n")
    res = r.partial_result()
    assert res.session_id == "abc" and res.cost_usd == 0.4


def test_settle_inconclusive_skips_a_blocked_proposal(make_run):
    L = make_run(**EXP, problem_approval="human")
    pid = L.propose_problem("A proposed problem", "found while working")
    pid = pid if isinstance(pid, str) else pid.get("id")
    L.set_status(pid, "blocked", reason="awaiting the orchestrator's decision")
    assert L.settle_inconclusive("budget_usd", "spent") == ["P1", "P2"]
    assert L.node(pid)["status"] == "blocked"
    with pytest.raises(LedgerError):
        L.settle_inconclusive("budget_usd", "spent", actor="worker")


def test_gate_settles_at_a_spent_budget(make_run):
    """Changes 4.1: an interactive stop on a run whose ledger already says exhausted."""
    L = make_run(**EXP, budget_sessions=1)
    a = L.add_node("P1", "an approach that is running")
    L.start(a)
    assert stop(L).why == "open_work"
    L.record_spend("s1", 1, 0.0, 0, False)
    d = stop(L)
    assert (d.action, d.why) == ("allow", "budget_exhausted") and "P1, P2" in d.report
    assert [p["status"] for p in L.problems()] == ["inconclusive", "inconclusive"]
    assert events(L, "budget_settle")[-1]["actor"] == "gate"
    assert L.verify_integrity()[0]


# ------------------------------------------------------------------ 9. stall stops without the lighthouse
def test_stall_experiment_stops_without_lighthouse(make_run):
    L = make_run(**EXP, k_stall=3, k_idle=99, max_lighthouse_calls=5)
    a = L.add_node("P1", "a running approach")
    L.start(a)
    lh = StubLighthouse()
    whys = []
    for i in range(3):          # evidence each stop keeps idle at 0; nothing concludes
        L.attach_evidence(a, f"output {i}", content=f"out {i}")
        whys.append(stop(L, lighthouse=lh))
    assert [d.why for d in whys] == ["open_work", "open_work", "stalled"] and whys[-1].action == "allow"
    assert lh.calls == []
    rep = whys[-1].report
    assert "3 stop(s) without a conclusion" in rep and f"Next node: {a}" in rep and "inconclusive" in rep
    # an orchestrator lead resets the counters
    L.add_node("P1", "the orchestrator's lead", actor="orchestrator")
    d = stop(L, lighthouse=lh)
    assert d.why == "open_work" and L.gate_state()["stall"] == 0 and lh.calls == []
    # idle and a near-done audit also stop it
    L2 = make_run(**EXP, k_idle=2)
    L2.start(L2.add_node("P1", "idle approach"))
    assert [stop(L2, lighthouse=lh).why for _ in range(2)] == ["open_work", "stalled"] and lh.calls == []
    # under the watchdog the run ends as gate_stalled
    L3 = make_run(**EXP)

    def stalled(L):
        gate_says(L, "allow", "stalled")
        return SessionResult(session_id="w1")
    out, r = run_watch(L3, [stalled, session("w2")])
    assert out["why"] == "gate_stalled" and len(r.calls) == 1


def test_human_requested_lighthouse_is_kept_in_experiment_mode(make_run):
    L = make_run(**EXP, k_stall=1)
    L.start(L.add_node("P1", "a running approach"))
    L.set_human_flag("lighthouse_request", {"note": ""}, actor="human")
    lh = StubLighthouse()
    d = stop(L, lighthouse=lh)
    assert lh.calls == ["human"] and d.why == "open_work"


# ------------------------------------------------------------------ 10. no follow-ups, no step-back
LEFTOVERS = "Done with the bench run.\n\nStill missing:\n- not tested on the second dataset\n- not enough evidence for X"


def test_experiment_no_followups_no_stepback(make_run):
    calls = []

    def extractor(text, cfg, context=None, calls_used=0):
        calls.append(text)
        return {"items": [], "source": "unavailable", "error": "no model", "attempted": False}
    L = make_run([{"title": "Only problem"}], **EXP)
    L.set_status("P1", "inconclusive", reason="not enough evidence for X", actor="orchestrator")
    n0 = len(L.nodes())
    d = stop(L, LEFTOVERS, followup=extractor)
    assert (d.action, d.why) == ("allow", "no_open_problems") and not calls and len(L.nodes()) == n0
    # the same in default mode blocks (the contrast the test relies on)
    D = make_run([{"title": "Only problem"}])
    D.set_status("P1", "abandoned", reason="dropped by the human", actor="human")
    assert stop(D, LEFTOVERS, followup=extractor).why == "leftovers_unrecorded"
    calls.clear()
    # the nudge: no STEP_BACK, the experiment line and the budget
    L2 = make_run(**EXP, k_stall=4, k_idle=99, budget_sessions=5)
    a = L2.add_node("P1", "a running approach")
    L2.start(a)
    for i in range(3):
        L2.attach_evidence(a, f"output {i}", content=f"o{i}")
        d = stop(L2, LEFTOVERS, followup=extractor)
    assert d.why == "open_work" and not calls
    head = STEP_BACK.split("(")[0]
    assert head not in d.reason
    assert "Experiment mode: stay within the locked plan" in d.reason and "0 of 5 session(s)" in d.reason
    D2 = make_run(k_stall=4, k_idle=99)
    a = D2.add_node("P1", "a running approach")
    D2.start(a)
    for i in range(3):
        D2.attach_evidence(a, f"output {i}", content=f"o{i}")
        d = stop(D2)
    assert head in d.reason and "Experiment mode" not in d.reason


# ------------------------------------------------------------------ 11. default mode unchanged
def _script(make_run, mode):
    """Scripted stop sequences through on_stop; -> [(why, action, gate state subset)] per sequence."""
    cfg = {} if mode == "absent" else {"experiment_mode": False}
    keep = ("stops", "forced", "stall", "idle", "lighthouse_calls", "lighthouse_dry", "leftover_nudges",
            "last_decision", "extension_used", "soft_cap")
    out = {}

    def snap(L, ds):
        g = L.gate_state()
        return [(d.action, d.why) for d in ds], {k: g.get(k) for k in keep}

    # stall to lighthouse_exhausted (no lighthouse)
    L = make_run(k_stall=2, k_idle=99, **cfg)
    a = L.add_node("P1", "a running approach")
    L.start(a)
    ds = []
    for i in range(3):
        L.attach_evidence(a, f"output {i}", content=f"o{i}")
        ds.append(stop(L))
    out["exhausted"] = snap(L, ds)
    # the lighthouse stub path to lighthouse_dry
    L = make_run(k_stall=1, k_idle=99, lighthouse_dry_max=2, **cfg)
    a = L.add_node("P1", "a running approach")
    L.start(a)
    lh = StubLighthouse(add=False)
    ds = []
    for i in range(3):
        L.attach_evidence(a, f"output {i}", content=f"o{i}")
        ds.append(stop(L, lighthouse=lh))
    out["dry"] = snap(L, ds) + (len(lh.calls),)
    # the leftovers block (no model to read the list)
    L = make_run([{"title": "Only problem"}], **cfg)
    L.set_status("P1", "abandoned", reason="dropped by the human", actor="human")

    def ex(text, cfg, context=None, calls_used=0):
        return {"items": [], "source": "unavailable", "error": "no model", "attempted": False}
    out["leftovers"] = snap(L, [stop(L, LEFTOVERS + f"\n({i})", followup=ex) for i in range(4)])
    # soft / hard budget
    L = make_run(soft_forced=2, hard_forced=3, k_stall=99, k_idle=99, **cfg)
    a = L.add_node("P1", "a running approach")
    L.start(a)
    ds = []
    for i in range(4):
        L.attach_evidence(a, f"output {i}", content=f"o{i}")
        ds.append(stop(L))
    out["budget"] = snap(L, ds)
    # rotation under the watchdog
    L = make_run(rotate_every=2, k_stall=99, k_idle=99, **cfg)
    a = L.add_node("P1", "a running approach")
    L.start(a)
    ds = []
    for i in range(3):
        L.attach_evidence(a, f"output {i}", content=f"o{i}")
        ds.append(stop(L, rotate=True))
    out["rotate"] = snap(L, ds)
    assert not L.events(etype="spend") and not L.events(etype="budget_settle")
    return out


EXPECTED_DEFAULT = {   # the decisions today's (pre-experiment) beacon makes for _script; measured on e055c76
    "exhausted": [("block", "open_work"), ("allow", "lighthouse_exhausted"), ("allow", "lighthouse_exhausted")],
    "dry": [("block", "open_work"), ("allow", "lighthouse_dry"), ("allow", "lighthouse_dry")],
    "leftovers": [("block", "leftovers_unrecorded")] * 3 + [("allow", "no_open_problems")],
    "budget": [("block", "open_work"), ("block", "open_work"), ("allow", "soft_budget"), ("allow", "soft_budget")],
    "rotate": [("block", "open_work"), ("block", "open_work"), ("allow", "rotate")],
}


@pytest.mark.parametrize("mode", ["absent", "false"])
def test_default_mode_unchanged(make_run, tmp_path, mode):
    from beacon import hooks
    from beacon.board import board_data
    from beacon.report import render_report
    got = _script(make_run, mode)
    assert {k: v[0] for k, v in got.items()} == EXPECTED_DEFAULT
    assert got == _script(make_run, "absent")          # same decisions and gate state either way
    cfg = {} if mode == "absent" else {"experiment_mode": False}
    # budgets set but the mode off: ignored by watch, gate, board, report and session start
    L = make_run(budget_sessions=1, budget_usd=0.5, budget_tokens=10, **cfg)
    out, r = run_watch(L, [session("s1", cost=3.0, tokens=99), session("s2", cost=3.0), session("s3")],
                       max_sessions=3)
    assert out["why"] == "max_sessions" and len(r.calls) == 3 and r.caps == [None] * 3
    L = Ledger.open(L.dir)
    assert not L.events(etype="spend") and not L.events(etype="budget_settle")
    assert L.budget_state()["exhausted"] == ""
    assert all(p["status"] == "todo" for p in L.problems())
    assert "experiment" not in board_data(L)
    rep = render_report(L)
    assert "## Budget" not in rep and "inconclusive" not in rep
    g = L.gate_state()       # the summary line exactly as before (e055c76), placeholders filled in
    assert (f"Problems: 0/{len(L.problems())} done. Gate: {g['stops']} stops, {g['forced']} forced continuations, "
            f"{g['lighthouse_calls']} lighthouse calls. Watch {L.rotation_line()}.") in rep and "{g[" not in rep
    ctx = hooks.session_start(L.dir, {"session_id": "s9", "source": "startup"})["hookSpecificOutput"]
    assert "Experiment mode" not in ctx["additionalContext"]
    a = L.add_node("P1", "a running approach")
    L.start(a)
    d = stop(L)
    assert d.why == "open_work" and "Experiment mode" not in d.reason


# ------------------------------------------------------------------ 12. graph.json and REPORT.md
def test_graph_and_report_render_inconclusive(make_run):
    from beacon import hooks
    from beacon.board import board_data
    from beacon.report import render_mermaid, render_report
    L = three(make_run, **EXP, budget_sessions=1, budget_usd=4)
    L.set_status("P1", "inconclusive", reason="the effect is within the noise", actor="orchestrator")
    L.record_spend("s1", 1, 1.25, 500, False)
    assert L.settle_inconclusive("budget_sessions", "spent 1 session(s)") == ["P2", "P3"]
    data = board_data(L)
    st = {n["id"]: (n["status"], n["reason"]) for n in data["nodes"]}
    assert st["P1"] == ("inconclusive", "the effect is within the noise")
    assert st["P2"][0] == "inconclusive" and "budget_sessions" in st["P2"][1]
    assert data["experiment"] == {"budget": {"budget_sessions": 1, "budget_usd": 4, "budget_tokens": 0},
                                  "spent": {"sessions": 1, "usd": 1.25, "tokens": 0},
                                  "exhausted": "budget_sessions"}
    rows = [e for e in data["events"] if e["op"] == "budget_settle"]
    assert rows == [dict(rows[0], actor="beacon", node=None, verdict="inconclusive (budget)",
                         why="budget_sessions: spent 1 session(s)")]
    st_rows = [e for e in data["events"] if e["op"] == "status" and e["node"] == "P1"]
    assert st_rows[-1]["verdict"] == "inconclusive" and st_rows[-1]["actor"] == "orchestrator"
    json.dumps(data)
    rep = render_report(L)
    assert "Problems: 0/3 done, 3 inconclusive." in rep
    assert "## Budget" in rep and "exhausted: budget_sessions" in rep and "spent: 1 session(s), $1.25" in rep
    assert "- P1 Measure effect one — by orchestrator: the effect is within the noise" in rep
    assert "- P2 Measure effect two — by gate" not in rep and "- P2 Measure effect two — by watchdog" in rep
    mer = render_mermaid(L)
    assert "classDef st_inconclusive fill:#fff4d6,stroke:#b7791f" in mer
    # the count shows in default mode too, only when K > 0
    D = make_run()
    assert "inconclusive" not in render_report(D)
    D.set_status("P1", "inconclusive", reason="decided by the orchestrator", actor="orchestrator")
    rep = render_report(D)
    assert "Problems: 0/2 done, 1 inconclusive." in rep and "## Budget" not in rep and "experiment" not in board_data(D)
    # session start in experiment mode
    L2 = make_run(**EXP, budget_sessions=4, budget_usd=12.5)
    ctx = hooks.session_start(L2.dir, {"session_id": "s1", "source": "startup"})["hookSpecificOutput"]
    text = ctx["additionalContext"]
    assert "Experiment mode: Budget spent: 0 of 4 session(s), $0.00 of $12.50." in text
    assert "inconclusive is an allowed outcome, decided by the orchestrator" in text


# ------------------------------------------------------------------ 13. chat
def test_chat_inconclusive(make_run):
    from beacon import chat
    L = make_run(**EXP)
    r = chat.handle(L, "beacon: inconclusive P1 the measurements cannot separate the two effects")
    assert L.node("P1")["status"] == "inconclusive" and "Do not work on it" in r["note"]
    ev = events(L, "status")[-1]
    assert ev["actor"] == "human" and ev["payload"]["reason"] == "the measurements cannot separate the two effects"
    assert chat.handle(L, "beacon: inconclusive P2")["show"].startswith("beacon: usage")
    assert chat.handle(L, "beacon: inconclusive P1 once more with a reason")["show"].startswith("beacon:")
    assert "beacon: inconclusive P2 <why>" in chat.handle(L, "beacon: help")["show"]
