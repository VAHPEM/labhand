"""The worker-rules block beacon writes into every worker's CLAUDE.md is loaded on every worker turn: it stays
small (<= 4 KB with its markers) and keeps every rule: the ledger's in beacon/WORKER.md (all a --supervised
setup writes), the rest in beacon/WORKER_ALONE.md; the long wording lives in beacon/README.md."""
import os
import re

from beacon.project import MARK_BEGIN, MARK_END, merge_claude_md, worker_rules

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def _flat(text):
    return re.sub(r"\s+", " ", text)


# One keyword (or a few) per rule: removing a rule removes its keyword.
LEDGER_KEYWORDS = {                    # beacon/WORKER.md
    "the ledger is the plan": ("the node the ledger names", "start_node", "ledger_view", "problem_note",
                               "the human's instructions"),
    "record every option": ("add_node", "don't offer it", 'ask(kind="approach_choice")', "best first",
                            "a result contradicts it", "effectiveness first, then cost"),
    "propose a problem": ("propose_problem", "never a problem", "a bug you found", "requirement the spec implies",
                          "target nobody tests", "WAITING FOR APPROVAL", "do the others",
                          "don't propose it under another name"),
    "reopened nodes": ("REOPENED", "CANDIDATE REJECTED", "before re-proposing"),
    "evidence": ("attach_evidence", "raw output", "sha256", "Identical output counts once"),
    "closing": ("done needs evidence", "dead_end", "assumption", "propose_done"),
    "near done": ("claim_near_done", "held to its steps"),
    "background job": ("job_start", "mark_waiting", "job_poll"),
    "vm honest": ("vm_check", "clean VM", "set_baseline=true"),
    "asking": ("need_info", "the human alone has", "need_permission", "record what ran",
               "a real malware sample may wait for the human",
               "no question (`ask()` instead)"),
    "no leftover list": ("still missing", "do each item or record it", "Follow-ups of P1"),
    "stuck": ("Stuck", "weakest assumption", "widen the view", "decoy"),
    "limits": ("safety rules apply", "out-of-scope", ".claude/agents", "Todo/Task tools",
               "CronCreate/ScheduleWakeup", "claude` from Bash", "Subagents cannot call beacon tools"),
    "the human's part": ("never run those", "beacon: verify P<n>", "deliberate leads", "Paused", "[beacon]"),
}
ALONE_KEYWORDS = {                     # beacon/WORKER_ALONE.md
    "full text": ("Worker rules in full",),
    "tokens": ("line range", "rg -n", "-q", "tail -n 20", "Never paste long output", "summarise + path",
               "1/3 of the context window", "checkpoint", "continues fresh from the ledger"),
    "tests": ("only related tests", "never the full suite", "once before merging"),
    "subagents": ("read-only fan-out", "return findings", "record them"),
}


def _missing(text, keywords):
    return [f"{rule}: {kw}" for rule, kws in keywords.items() for kw in kws if kw not in text]


def test_worker_rules_block_is_at_most_4_kb():
    block = merge_claude_md("", worker_rules())[0]
    assert block.startswith(MARK_BEGIN) and block.rstrip().endswith(MARK_END)
    assert len(block.encode("utf-8")) <= 4096, len(block.encode("utf-8"))


def test_worker_rules_ledger_part_is_at_most_2200_characters():
    assert len(_read("beacon", "WORKER.md")) <= 2200


def test_worker_rules_keep_every_rule_keyword():
    assert _missing(_flat(_read("beacon", "WORKER.md")), LEDGER_KEYWORDS) == []
    assert _missing(_flat(_read("beacon", "WORKER_ALONE.md")), ALONE_KEYWORDS) == []


def test_worker_rules_ledger_part_leaves_the_rest_to_the_supervisor():
    text = _flat(_read("beacon", "WORKER.md"))
    for kw in ("Tokens", "tail -n 20", "full suite", "related tests", "fan-out"):
        assert kw not in text, kw


def test_worker_rules_say_never_full_suite():
    text = _flat(_read("beacon", "WORKER_ALONE.md"))
    assert "run only related tests" in text and "never the full suite" in text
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
