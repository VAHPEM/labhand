"""The worker-rules block beacon writes into every worker's CLAUDE.md is loaded on every worker turn: it stays
small (<= 4 KB with its markers) and keeps every rule; the long wording lives in beacon/README.md."""
import os
import re

from beacon.project import MARK_BEGIN, MARK_END, merge_claude_md

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def _flat(text):
    return re.sub(r"\s+", " ", text)


# One keyword (or a few) per rule of the block: removing a rule removes its keyword.
RULE_KEYWORDS = {
    "the ledger is the plan": ("The ledger is the plan", "start_node", "ledger_view", "problem_note",
                               "(cut, N more chars)"),
    "record every option": ("Record every option", "add_node", 'ask(kind="approach_choice"', "best first",
                            "effectiveness first, then cost", "A or B?"),
    "propose a problem": ("propose_problem(title, rationale, evidence_ids)", "problem_approval=human",
                          "problem_approval=auto", "keep working on the other problems", "never a problem",
                          "a bug you found", "requirement the spec implies", "target nobody tests",
                          "do not propose it again under another name", "WAITING FOR APPROVAL"),
    "reopened nodes": ("REOPENED by", "CANDIDATE REJECTED by"),
    "evidence": ("attach_evidence", "raw output", "sha256", "identical output counts once"),
    "closing": ("set_status(done)", "dead_end", "assumption", "propose_done"),
    "near done": ("claim_near_done", "remaining_steps"),
    "background job": ("job_start", "mark_waiting", "job_poll"),
    "vm honest": ("vm_check", "set_baseline=true"),
    "asking": ('ask(kind="need_info")', 'ask(kind="need_permission")', "ask_before_running_real_samples",
               "real malware sample", "Never end a turn on a question"),
    "no leftover list": ("still missing", "Follow-ups of P1"),
    "stuck": ("Stuck", "weakest assumption", "decoy"),
    "tokens": ("Tokens", "line range", "rg -n", "only related tests", "never the full suite", "-q", "tail -n 20",
               "never paste long output", "summarise + path", "subagents", "read-only fan-out",
               "1/3 of the context window", "checkpoint", "continues fresh from the ledger"),
    "limits": ("safety rules apply in full", "out-of-scope", ".claude/agents", "Write/Edit/Bash",
               "TodoWrite/TaskCreate/TaskUpdate", "CronCreate/ScheduleWakeup", "claude` from Bash",
               "A subagent (Agent tool) cannot call the beacon tools"),
    "the human's part": ("beacon: verify P<n>", "deliberate leads", "Paused", "[beacon]", "prefer `ask()`"),
}


def test_worker_rules_block_is_at_most_4_kb():
    rules = _read("beacon", "WORKER.md")
    block = merge_claude_md("", rules)[0]
    assert block.startswith(MARK_BEGIN) and block.rstrip().endswith(MARK_END)
    assert len(block.encode("utf-8")) <= 4096, len(block.encode("utf-8"))


def test_worker_rules_keep_every_rule_keyword():
    text = _flat(_read("beacon", "WORKER.md"))
    missing = [f"{rule}: {kw}" for rule, kws in RULE_KEYWORDS.items() for kw in kws if kw not in text]
    assert not missing, missing


def test_worker_rules_say_never_full_suite():
    text = _flat(_read("beacon", "WORKER.md"))
    assert "only related tests (`-k`, touched/task-named), never the full suite" in text
    assert "(supervisor: once, pre-merge)" in text
    assert "full suite once at the end" not in text
    readme = _flat(_read("beacon", "README.md"))
    assert "Never run the full suite" in readme and "runs it once before merging" in readme
    assert not re.search(r"(whole|full) suite once at the end", readme)


def test_worker_rules_long_form_and_rotation_documented_in_readme():
    readme = _flat(_read("beacon", "README.md"))
    for phrase in ("Worker rules in full", "Token rules", "max_session_context_tokens", "context_rotate",
                   "1.5x the threshold", "no `--resume`", '"event": "rotate"', "--max-sessions",
                   "Subagents start cold", "one third of the window"):
        assert phrase in readme, phrase
    # the full wording of the long rules moved there (sentences the short block abbreviates)
    for phrase in ("The human is not asked", "Assumptions get audited", "If the checklist gave a verifier it runs "
                   "at once", "a separate component", "every unfinished item you list becomes a node you are kept "
                   "working on (marked ↻)", "The gate keeps you working; it never makes a refused or out-of-scope "
                   "action acceptable"):
        assert phrase in readme, phrase
