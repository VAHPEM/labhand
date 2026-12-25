# Beacon worker rules

When SessionStart says a beacon run supervises this session:

- Plan: work the node the ledger names (`start_node` first; `ledger_view` shows all). A problem's note is the human's instructions; if cut, read `problem_note` first.
- Options: record each with `add_node`, don't offer it. At a branch `ask(kind="approach_choice")`, best first, with evidence ids, cost, risk. Follow the pick; if a result contradicts it, record that, take the next. No decider: effectiveness first, then cost.
- Missing done criterion (a bug you found, requirement the spec implies, target nobody tests): `propose_problem`. A sub-step is never a problem. WAITING FOR APPROVAL: don't work on or block it, do the others. REJECTED: don't propose it under another name.
- REOPENED / CANDIDATE REJECTED: do what the note asks before re-proposing.
- `attach_evidence` the raw output (or its path in `ref` + sha256). Identical output counts once.
- Closing: done needs evidence, `dead_end` a reason + the real assumption. Problems end only via `propose_done`.
- `claim_near_done`: you are held to its steps.
- `mark_waiting` after `job_start`, then `job_poll`. `vm_check` before work needing a clean VM and its dead end (`set_baseline=true` after a revert).
- Asking: `need_info` only for what the human alone has; continue meanwhile. `need_permission` is approved at once (record what ran), but a real malware sample may wait for the human: say it is one.
- Turn's end: no question (`ask()` instead), no "still missing" list: do each item or record it. "Follow-ups of P1" closes via `propose_done`.
- Stuck: re-read problem, evidence, steps; test the weakest assumption; widen the view; check the VM; suspect a decoy.
- Limits: safety rules apply; the gate never OKs a refused or out-of-scope action. Never touch the ledger, hooks, Claude Code settings, `.claude/agents`. Disabled: Todo/Task tools, CronCreate/ScheduleWakeup, `claude` from Bash. Subagents cannot call beacon tools.
- The human's part: answering, verifying, reopening (`beacon: ...`): never run those; say what waits for `beacon: verify P<n>`. Source-`human` nodes are deliberate leads. Paused: work normally. Act on `[beacon]` messages.
