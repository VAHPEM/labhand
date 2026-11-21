# -*- coding: utf-8 -*-
"""Measured 2026-11-21 (run t1121-205205-labhand-read-file-pages): the worker proposed P4
(problem_approval=human), then set P4 blocked "Proposed problem awaiting the orchestrator's accept/reject".
Accepting it did not make it workable, so the watchdog ended the next session at once with
no_open_problems, before the worker read the orchestrator's note. An accepted proposal is todo, whatever
the worker did to it while it waited."""
import json

import pytest

from beacon import tools
from beacon.gate import on_stop
from beacon.ledger import LedgerError
from beacon.watchdog import SessionResult, watch

WAIT = "Proposed problem awaiting the orchestrator's accept/reject"


def _blocked_proposal(make_run, done_first=True):
    """P1 done (so nothing else is open), P2 proposed by the worker and then blocked by it."""
    L = make_run([{"title": "Page through a file", "status": "done" if done_first else "todo"}],
                 k_stall=99, k_idle=99, problem_approval="human")
    pid = L.propose_problem("Second component needs its own fix", "found while paging; another module")["id"]
    L.set_status(pid, "blocked", reason=WAIT, actor="worker")
    assert L.node(pid)["status"] == "blocked"
    return L, pid


def _events(L, etype):
    return [(r["actor"], json.loads(r["payload"])) for r in
            L.db.execute("SELECT actor, payload FROM events WHERE type=? ORDER BY seq", (etype,))]


@pytest.mark.parametrize("actor", ["orchestrator", "human"])
def test_accept_unblocks_a_proposal_the_worker_blocked(make_run, actor):
    L, pid = _blocked_proposal(make_run)
    assert pid not in [p["id"] for p in L.open_problems()]
    assert [p["id"] for p in L.awaiting_human()["proposed"]] == [pid]       # still waits on the human
    assert "WAITING FOR APPROVAL" in L.render_tree()
    with pytest.raises(LedgerError):
        L.propose_done(pid, "done", [])                                     # not before it is accepted
    with pytest.raises(LedgerError):
        L.accept_problem(pid, actor="worker")
    L.accept_problem(pid, note="go ahead", actor=actor)
    n = L.node(pid)
    assert n["status"] == "todo" and n["blocked_by_question"] is None
    assert [p["id"] for p in L.open_problems()] == [pid]
    assert any(w["id"] == pid for w in L.workable())
    (who, ev), = _events(L, "accept_problem")
    assert who == actor and ev == {"id": pid, "accepted": True, "note": "go ahead", "from": "blocked", "to": "todo"}
    with pytest.raises(LedgerError):                                        # a second accept changes nothing
        L.accept_problem(pid, actor=actor)
    assert L.node(pid)["status"] == "todo" and len(_events(L, "accept_problem")) == 1
    assert L.verify_integrity()[0]


def test_accept_unblocks_records_the_accepting_actor_without_a_note(make_run):
    L, pid = _blocked_proposal(make_run)
    L.accept_problem(pid, actor="orchestrator")
    assert L.node(pid)["reason"] == "accepted by the orchestrator"
    assert _events(L, "accept_problem")[0][0] == "orchestrator"


def test_accept_unblocks_also_after_a_second_block(make_run):
    L, pid = _blocked_proposal(make_run)
    L.set_status(pid, "blocked", reason="still waiting for the orchestrator to decide", actor="worker")
    L.accept_problem(pid, actor="orchestrator")
    assert L.node(pid)["status"] == "todo"


def test_accept_unblocks_only_proposals_not_a_block_after_acceptance(make_run):
    L = make_run([{"title": "Page through a file", "status": "done"}], k_stall=99, k_idle=99,
                 problem_approval="human")
    pid = L.propose_problem("Second component needs its own fix", "found while paging; another module")["id"]
    L.accept_problem(pid, actor="orchestrator")
    L.set_status(pid, "blocked", reason="needs a VM that is down right now", actor="worker")
    with pytest.raises(LedgerError):                                        # accepted already: no second accept
        L.accept_problem(pid, actor="orchestrator")
    assert L.node(pid)["status"] == "blocked" and L.node(pid)["reason"] == "needs a VM that is down right now"
    assert not L.awaiting_human()["proposed"] and "WAITING FOR APPROVAL" not in L.render_tree()
    # an original checklist problem the worker blocked is not a proposal either
    L2 = make_run([{"title": "Page through a file"}], problem_approval="human")
    L2.set_status("P1", "blocked", reason="needs a VM that is down right now", actor="worker")
    with pytest.raises(LedgerError):
        L2.accept_problem("P1", actor="orchestrator")
    assert L2.node("P1")["status"] == "blocked"


def test_accept_unblocks_reject_is_unchanged(make_run):
    L, pid = _blocked_proposal(make_run)
    with pytest.raises(LedgerError):
        L.accept_problem(pid, accept=False, note="", actor="orchestrator")  # a rejection still needs a reason
    L.accept_problem(pid, accept=False, note="out of scope for this run", actor="orchestrator")
    assert L.node(pid)["status"] == "abandoned" and not L.open_problems()
    (who, ev), = _events(L, "reject_problem")
    assert who == "orchestrator" and ev["accepted"] is False and ev["from"] == "blocked" and ev["to"] == "abandoned"
    # a plain proposal is rejected as before
    pid2 = L.propose_problem("Third component needs another fix", "found while paging; yet another module")["id"]
    L.accept_problem(pid2, accept=False, note="out of scope for this run", actor="human")
    assert L.node(pid2)["status"] == "abandoned" and L.verify_integrity()[0]


def test_accept_unblocks_the_gate_pushes_on_the_accepted_problem(make_run):
    L, pid = _blocked_proposal(make_run)
    d = on_stop(L, {"session_id": "s", "last_assistant_message": "waiting for the orchestrator"})
    assert d.why == "awaiting_human"                                        # it waits on the human, not done
    L.accept_problem(pid, note="accepted, read the note", actor="orchestrator")
    d = on_stop(L, {"session_id": "s2", "last_assistant_message": "nothing left"})
    assert d.action == "block" and pid in d.reason


class _Runner:
    def __init__(self, L):
        self.L, self.calls = L, []

    def run(self, prompt, resume=None):
        self.calls.append(prompt)
        self.L.save_gate(self.L.gate_state(), {"action": "allow", "why": "no_open_problems"})
        return SessionResult(session_id="s1")

    def stop(self):
        pass


def test_accept_unblocks_the_watchdog_starts_the_session_after_acceptance(make_run):
    L, pid = _blocked_proposal(make_run)
    L.accept_problem(pid, note="accepted, read the note", actor="orchestrator")
    r = _Runner(L)
    watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=lambda s: None, log=lambda *_: None)
    assert r.calls, "the session after the acceptance was stopped before it ran"


def test_accept_unblocks_tool_text_says_not_to_block(make_run):
    L = make_run([{"title": "Page through a file"}], problem_approval="human")
    out = tools.propose_problem("Second component needs its own fix", "found while paging; another module", run=L.dir)
    assert "do not mark it blocked" in out
