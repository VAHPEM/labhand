# beacon experiment mode (design, implemented)

Design for section 7 of the Eureka product contract: an opt-in **experiment mode** per beacon run, with hard
run budgets, a new terminal problem status `inconclusive`, and the "never give up" pressure switched off. The
default (Factory) mode stays exactly as today. No new model calls: every change below is ledger, gate or
watchdog logic (beacon's model budgets stay 0 in ccbridge runs; the orchestrator plays lighthouse / decider /
verifier).

**Status: implemented** (tests: `tests/beacon/test_experiment.py`, plus `tests/beacon/test_board.py` and
`tests/beacon/test_no_model_calls.py`; user-facing summary: "Experiment mode" in `beacon/README.md`).

Line references under "Current behaviour" are to the tree this design was written against (branch point
`789f47f`); from "Changes" on they point at the implemented code.

## Current behaviour

### Run budgets and their config keys

- **Where they live.** Two places. Ledger config (`DEFAULT_CONFIG`, `beacon/ledger.py:78`), set at
  `beacon init --set KEY=VALUE` (`beacon/cli.py:142`, values coerced by `_coerce` at `beacon/cli.py:80`:
  `true`/`false`, int, float, else string) or later by `beacon config KEY=VAL` (`beacon/cli.py:276`, needs a
  terminal) / `Ledger.set_config` (`beacon/ledger.py:1352`, unknown keys refused, a few enum keys validated).
  And `beacon watch` command-line flags (`beacon/cli.py:314`, flags at `beacon/cli.py:562`-`564`), which are
  **not** stored in the ledger.
- **Forced continuations** (ledger config): `soft_forced` 30 (`beacon/ledger.py:79`), `hard_forced` 40, plus a
  one-time near-done extension (`near_done_extension`). Checked in the Stop gate at `beacon/gate.py:530`-`541`.
- **Sessions** (watch flag): `--max-sessions` default 20 (`beacon/cli.py:562`); checked at the top of each
  watch loop iteration, `sessions - limited_total >= max_sessions` -> `end("max_sessions")`
  (`beacon/watchdog.py:685`). Rate-limited sessions do not count.
- **Cost** (watch flags): `--max-cost-usd` (`beacon/cli.py:564`), checked between sessions against the sum of
  per-session costs (`beacon/watchdog.py:689`); `--session-budget-usd` is passed to `claude --max-budget-usd`
  per session (`beacon/watchdog.py:349`). `--max-hours`, `--max-wait-hours`, `--session-timeout-min` likewise.
  All default to none.
- **Context rotation**: `max_session_context_tokens` 300000 (`beacon/ledger.py:107`, validated by
  `_check_context_tokens` at `beacon/ledger.py:177`, on create and on `set_config`); `rotate_every` 15 forced
  continuations per session (`beacon/ledger.py:103`). Applied by the gate only under the watchdog
  (`rotate=True`), `beacon/gate.py:582`-`596`; the watch then starts a fresh session (`ROTATE_WHYS`,
  `beacon/watchdog.py:54`, handling at `beacon/watchdog.py:724`-`743`). A fresh session counts toward
  `--max-sessions`.
- **Model budgets**: `max_lighthouse_calls`, `max_classifier_calls`, `max_decider_calls`, `max_followup_calls`,
  all 0 by default (`beacon/ledger.py:83` and following).

### Cost information available per session

- The watchdog reads Claude Code's stream-json. The `result` line's `total_cost_usd` becomes
  `SessionResult.cost_usd` (`beacon/watchdog.py:113`, filled at `beacon/watchdog.py:543`); a resumed session
  reports the conversation's running total, so the watch keeps the max per session id
  (`beacon/watchdog.py:703`). The run total is `sum(costs.values())`, held **in memory only** for one
  `beacon watch` process (written to `watch.jsonl` session / end lines, never to the ledger).
- Tokens: only the context size (`context_tokens`, `beacon/watchdog.py:125`, from the latest main-session
  assistant message's usage, parsed in `_absorb` at `beacon/watchdog.py:490`). The `result` line's own `usage`
  is not read. An interactive session (no watchdog) has no cost information at all.

### The Stop gate

`on_stop` (`beacon/gate.py:362`), called by the Stop hook `stop()` (`beacon/hooks.py:324`) with
`rotate = BEACON_WATCHDOG == "1"` (`beacon/hooks.py:342`-`343`). Order of decisions:
integrity -> plan mode -> paused -> possible refusal (`beacon/gate.py:444`) -> follow-up reading
(`beacon/gate.py:453`) -> a human-requested lighthouse (`beacon/gate.py:473`) -> **no open problems**
(`beacon/gate.py:511`: `allow no_open_problems`, or `awaiting_human` when questions / pending verification /
proposals remain; or `block leftovers_unrecorded` at `beacon/gate.py:517`) -> background wait
(`beacon/gate.py:525`) -> hard / soft budget (`beacon/gate.py:530`-`541`) -> prose-question classification ->
nothing workable (`beacon/gate.py:579`, `awaiting_human`) -> context / forced-continuation rotation -> stall /
lighthouse (`beacon/gate.py:597`-`630`) -> otherwise `block open_work` with a nudge (`beacon/gate.py:637`).
"Settled" for the gate means "not in `OPEN`": `Ledger.open_problems()` (`beacon/ledger.py:580`) keeps
`todo` / `in_progress`; `Ledger.workable()` (`beacon/ledger.py:594`) walks only open chains.

### Continuation pressure and follow-ups

- Every stop with open work is blocked (`beacon/gate.py:637`) with `build_nudge` (`beacon/gate.py:175`), up to
  the soft / hard budget.
- From `k_stall - 1` stops without a conclusion (or 2 idle stops) the nudge carries `STEP_BACK`
  (`beacon/gate.py:166`, emitted at `beacon/gate.py:186`-`194`): "widen the view", other approach classes.
- A final message that lists unfinished work is read (`beacon/gate.py:453`, `beacon/followups.py`) and its
  items become nodes; with no model (the ccbridge case) the worker is blocked up to 3 times per run with
  `leftovers_unrecorded` even when no problem is open (`beacon/gate.py:511`-`517`).
- Near-done grace: near-done evidence stands in for a conclusion for `near_done_grace` (6) stops
  (`beacon/ledger.py:87`, used at `beacon/gate.py:391`-`397`).

### Stall detection and the lighthouse path

- Counters per stop (`beacon/gate.py:386`-`400`): `stall` +1 when the `progress` counter did not move (no
  `done` / `dead_end` / `superseded` by worker, verifier or human actors, `beacon/ledger.py:847`-`856`, nor a
  verification), unless the worker is waiting on a job / background task or in near-done grace; `idle` +1
  without new evidence or activity.
- Orchestrator leads: an `add_node` / `reopen` / `pick` event by actor `orchestrator` since the last stop
  resets `stall`, `idle`, `lighthouse_dry` (`beacon/gate.py:404`-`410`).
- At `stall >= k_stall` (4), `idle >= k_idle` (2) or a near-done audit (`_near_done_audit`,
  `beacon/gate.py:118`, invoked at `beacon/gate.py:597`): with a lighthouse budget left, a lighthouse call
  (`beacon/lighthouse.py`) adds ideas and the run goes on; `lighthouse_dry_max` dry rounds ->
  `allow lighthouse_dry` (`beacon/gate.py:624`). With budget 0 (the default and the ccbridge case):
  `allow lighthouse_exhausted` (`beacon/gate.py:608`), which ends a watched run as `gate_lighthouse_exhausted`;
  the orchestrator then adds a lead and restarts.

### Problem / node statuses and who may set them

- `PROBLEM_STATUSES` (`beacon/ledger.py:44`): todo, in_progress, pending_verification, done, blocked,
  abandoned, proposed. `NODE_STATUSES` (`beacon/ledger.py:50`): todo, in_progress, done, dead_end, blocked,
  superseded, abandoned. `OPEN` = todo, in_progress; `CLOSED` (nodes) = done, dead_end, superseded, abandoned
  (`beacon/ledger.py:55`). The `status` column has no CHECK constraint (schema at `beacon/ledger.py:240`).
- Actors (`ACTORS`, `beacon/ledger.py:64`); `HUMAN_ACTORS = ("human", "orchestrator")` (`beacon/ledger.py:67`).
- `Ledger.set_status` (`beacon/ledger.py:812`): the **worker** (and lighthouse) cannot touch a closed or
  pending node, may set a problem only `blocked` (`beacon/ledger.py:828`-`830`), never `abandoned` / `todo` /
  `pending_verification` (`beacon/ledger.py:831`). **Human / orchestrator** pass those checks: they can set any
  valid status (reason required for dead_end / blocked / superseded / abandoned, `beacon/ledger.py:835`).
  A problem becomes `done` through `propose_done` (`beacon/ledger.py:862`) + a verify command or
  `verify` by a human actor (`_settle`, `beacon/ledger.py:920`, which also supersedes open descendants and drops
  their questions). `reopen` (`beacon/ledger.py:1235`) is human actors only, from any status.
  `beacon: abandon NODE why` in the chat sets `abandoned` as `human` (`beacon/chat.py:231`).
- "Closed problem" checks are spelled `("done", "abandoned")` in several places: `add_node`
  (`beacon/ledger.py:667`), `attach_evidence` (`beacon/ledger.py:722`), `propose_done` (`beacon/ledger.py:869`),
  `set_verify_cmd` (`beacon/ledger.py:970`), the lighthouse's queueing (`beacon/lighthouse.py:299`).

### How a run ends

- Interactive: the gate's `allow` lets the session stop; the hook writes `REPORT.md`, `decisions.jsonl`, runs
  `notify_cmd` (`beacon/hooks.py:367`-`374`).
- Watched (`watch`, `beacon/watchdog.py:589`): loop top checks integrity, `not L.open_problems()` ->
  `no_open_problems` (`beacon/watchdog.py:683`), then the session / hour / cost limits
  (`beacon/watchdog.py:685`-`690`); after a session, any gate `allow` whose why is not a rotation ends the run as
  `gate_<why>` (`beacon/watchdog.py:724`); fatal / usage-limit / failure paths end it otherwise. `_end` writes
  `REPORT.md`, `watch.jsonl`'s end line and the ledger event `watch_end` (`record_watch_end`,
  `beacon/ledger.py:1298`). `GATE_FINAL` (`beacon/watchdog.py:79`) lists the terminal gate whys (documentation;
  not used for control flow).

### graph.json status rendering

`board_data` (`beacon/board.py:26`) writes each node's raw `status` string (`beacon/board.py:45`); schema
`beacon.graph/1` (`beacon/board.py:155`). Decision events (`DECISION_EVENTS`, `beacon/board.py:86`;
`_verdict_why`, `beacon/board.py:92`) render a `status` event as verdict = `to`, why = `reason`; actors other than
worker / human / orchestrator show as `beacon`. Colours are the ccbridge board's (separate repo); `REPORT.md`'s
mermaid graph has its own `_STATUS_STYLE` (`beacon/report.py:9`) and counts only `done` (`beacon/report.py:28`).

## Changes

All changes are guarded by `exp = bool(cfg.get("experiment_mode"))`, except the new status, which is inert
unless someone sets it (see "Default mode unchanged" below).

### 1. New problem status `inconclusive` (`beacon/ledger.py`)

- `PROBLEM_STATUSES += ("inconclusive",)` (not in `NODE_STATUSES`: it is a verdict on a problem).
- New constant `SETTLED_PROBLEM = ("done", "abandoned", "inconclusive")`; replace the literal
  `("done", "abandoned")` at `add_node`, `attach_evidence`, `propose_done`, `set_verify_cmd` and
  `beacon/lighthouse.py:299` (there: treat `inconclusive` like `abandoned`, i.e. `optional=True, wait=True`).
  `OPEN` is unchanged, so `open_problems()`, `workable()`, `next_node()`, the gate's `no_open_problems` and the
  watch's loop end already treat it as settled.
- `set_status(..., "inconclusive", reason, actor)`:
  - only on a problem (`invalid status` for a node, as today);
  - allowed actors: `HUMAN_ACTORS + ("watchdog", "gate")`; the worker stays refused by the existing rule in
    `set_status` (`beacon/ledger.py:839`) (its message gains: "say why in a note; the orchestrator decides inconclusive");
  - from `todo`, `in_progress`, `blocked`, `pending_verification` (the last only for human actors: they may
    judge a candidate not enough); refused from `done`, `abandoned`, `proposed`, `inconclusive`;
  - reason required (`MIN_REASON`), added to the reason-required tuple in `set_status`;
  - inside the same transaction, like `_settle` on accept: every open / blocked descendant becomes `abandoned`
    with reason `"<P> inconclusive: <reason>"`, and `_drop_questions(cur, pid, ...)` marks its open questions
    obsolete; the event payload adds `closed` and `dropped` lists;
  - counts as progress (`counts_as_progress` gains `inconclusive`, `beacon/ledger.py:883`), so a stall counter does not fire on the
    stop right after the orchestrator decided.
- New `Ledger.settle_inconclusive(why, detail, actor)` (`beacon/ledger.py:1012`): one `_mutate` event `budget_settle` that sets every
  problem in `("todo", "in_progress", "blocked")` to `inconclusive` (same descendant / question handling),
  payload `{"why": "budget_sessions"|"budget_usd"|"budget_tokens", "detail", "spent", "budget", "problems":
  [...]}`. `pending_verification` and `proposed` are left as they are (they wait on the orchestrator, see Risks).
  Returns the list of problems it settled.
- `reopen()` works from `inconclusive` unchanged (orchestrator only).
- Races between processes: `set_status(inconclusive)`, `propose_done` (`mark_pending`) and `verify` each re-read
  the problem's status inside their write transaction, so a concurrent verdict is never overwritten: an
  inconclusive problem is not reopened by a late `propose_done` and not reset by a late `verify` (review
  round 2, F01).

### 2. Persisted spend (`beacon/ledger.py`, `beacon/watchdog.py`)

- `SessionResult` gains `tokens: int` (`beacon/watchdog.py:128`): from the `result` line's `usage`,
  `input_tokens + output_tokens + cache_creation_input_tokens + cache_read_input_tokens`; `_session_result`
  fills it (`beacon/watchdog.py:577`) through `result_tokens` (`beacon/watchdog.py:131`).
- New `Ledger.record_spend(session, n, cost_usd, tokens, limited, actor="watchdog")` (`beacon/ledger.py:1035`): event `spend` (audit only,
  in the hash chain) after every session in `watch()` (`beacon/watchdog.py:765`), only when
  `experiment_mode` is on (default runs write no new event).
- New `Ledger.spent()` (`beacon/ledger.py:1041`) -> `{"sessions": int, "usd": float, "tokens": int}`: from the `spend` events; sessions =
  count of events with `limited` false; usd / tokens = sum over session ids of the max per id (resumed sessions
  report running totals). Because it lives in the ledger, a restarted
  `beacon watch` (ccbridge restarts after a lead) keeps counting. A session cut off by stopping the watch
  (the `KeyboardInterrupt` path of `watch()`, after the runner's stop and before `watch_end`) is recorded too,
  from the returned result or `CliRunner.partial_result()` (the stream so far), else with cost 0: it always
  counts as a session (review round 2, F02).
- New `Ledger.budget_state()` (`beacon/ledger.py:1056`) -> `{"budget": {...}, "spent": {...}, "exhausted": "" | "budget_sessions" |
  "budget_usd" | "budget_tokens"}`. Exhausted when a nonzero budget is reached: `spent.sessions >=
  budget_sessions`, `spent.usd >= budget_usd`, or (only for sessions whose cost was 0 / absent)
  `spent.tokens >= budget_tokens`. Always `""` when `experiment_mode` is off.

### 3. Watchdog (`beacon/watchdog.py`, `watch()`)

At the loop top, after the integrity and `not L.open_problems()` checks and before
`max_sessions` (`beacon/watchdog.py:720`-`731`):

```python
if exp:
    b = L.budget_state()
    if b["exhausted"]:
        settled = L.settle_inconclusive(b["exhausted"], detail, actor="watchdog")
        return end(b["exhausted"], f"{detail}; set inconclusive: {', '.join(settled) or 'none'}")
```

So at a budget the run ends at the next checkpoint (a session boundary) instead of starting another session;
`REPORT.md`, `watch.jsonl` end line (`why: budget_sessions` ...) and `watch_end` record it.
Also, in experiment mode only:

- **Per-session cap**: before `runner.run`, `runner.max_budget_usd = min(--session-budget-usd or inf,
  budget_usd - spent.usd)` when `budget_usd > 0`, so Claude Code itself stops a session that would overrun the
  money budget (`claude --max-budget-usd`, `beacon/watchdog.py:371`; the cap is set at `beacon/watchdog.py:744`).
- **classify_end** (`beacon/watchdog.py:299`, the branch at `:309`): a `result` with `subtype == "error_max_budget_usd"` returns
  `"max_budget"` (new kind, not transient, not fatal); `watch()` treats it as a clean session end (no retry,
  no backoff) and the next loop top ends the run on the budget. This branch is harmless in default mode
  (only reachable with `--session-budget-usd`), where it replaces today's misclassification as `unfinished` /
  `crash`; see Risks.
- `GATE_FINAL` gains `stalled` and `budget_exhausted` (`beacon/watchdog.py:79`).
- As built: a session that the CLI stopped at the run's remaining `budget_usd` (kind `max_budget`, cap below
  `--session-budget-usd`) ends the run with `budget_usd` at the next loop top even if its reported cost is a
  few cents under the remaining budget (the CLI said the budget was reached; no retry). The
  `error_max_budget_usd` subtype is measured (see Risks 4) and matched alone; the result line carries no text
  (`MAX_BUDGET_SUBTYPE`, `beacon/watchdog.py:85`).

### 4. Stop gate (`beacon/gate.py`, `on_stop`)

In experiment mode only:

1. **Budget at a stop.** Right after the possible-refusal check (`beacon/gate.py:484`-`496`): if
   `L.budget_state()["exhausted"]` and open problems remain, `L.settle_inconclusive(..., actor="gate")` and
   `finish("allow", "budget_exhausted", report=...)`. Under the watchdog this only fires when the ledger already
   says exhausted (e.g. an interactive resume of a spent run); the normal path is the watchdog's.
2. **No follow-up pressure.** The follow-up block (`beacon/gate.py:501`) is skipped as if
   `followup_policy == "off"`, so a final message listing what is not known yields no nodes and never triggers
   `leftovers_unrecorded`. "Not enough evidence for X" is a result here, not work.
3. **Stall stops, no lighthouse.** Before the `postponed` branch (`beacon/gate.py:658`; `exp_stalled` at `beacon/gate.py:598` also keeps the
   question classifier from running at such a stop):

   ```python
   if exp and (g["stall"] >= k_stall or g["idle"] >= k_idle or audit):
       return finish("allow", "stalled", report=stall_report(L, g, audit))
   ```

   No lighthouse call even if `max_lighthouse_calls > 0`; `stall_report` (new, pure function, `beacon/gate.py:194`) names the
   counters, the last conclusion's seq, open nodes, the next node, any audited near-done nodes, and tells the
   orchestrator its two moves: `inconclusive` with a reason, or a lead within the locked plan (`add_node` /
   `reopen` / `pick` as orchestrator, which already resets the counters).
   A watched run ends as `gate_stalled`. A **human-requested** lighthouse (`beacon/gate.py:521`) is kept: it is
   an explicit request, not pressure, and its budget is 0 in ccbridge runs anyway.
4. **No step-back pressure in the nudge.** `build_nudge` (`beacon/gate.py:212`, `STEP_BACK` at `:234`, `EXPERIMENT_LINE` at `:175`) omits `STEP_BACK` in
   experiment mode (the stall now ends the run instead) and adds one line: "Experiment mode: stay within the
   locked plan; if the evidence cannot settle a problem within the budget, say so with the evidence (the
   orchestrator may set it inconclusive)", plus the remaining budget from `budget_state()`.

Unchanged in experiment mode: integrity, plan mode, pause, refusal, awaiting_human, soft / hard budgets,
rotation, the orchestrator-lead reset.

### 5. Session start, report, chat (`beacon/hooks.py`, `beacon/report.py`, `beacon/chat.py`)

- `session_start` (`beacon/hooks.py:432`, the line at `:455`): in experiment mode, one more context part: "Experiment mode:
  budget N sessions / X USD, spent ...; a stall ends the run for the orchestrator; inconclusive is an allowed
  outcome, decided by the orchestrator."
- `report.py`: `_STATUS_STYLE["inconclusive"] = "fill:#fff4d6,stroke:#b7791f"` (`beacon/report.py:14`); the
  summary line adds `, K inconclusive` only when K > 0 (`beacon/report.py:49`); in experiment mode a
  `## Budget` section (budget, spent, exhausted) and a `## Inconclusive` list (problem, actor, reason).
- `chat.py`: `beacon: inconclusive P<n> <why>` (human actor), next to `abandon` (`beacon/chat.py:238`); listed
  in `beacon: help`.

### Default mode provably unchanged

- Every new branch in gate, watchdog, hooks and report is under `experiment_mode` (default `False`), except:
  (a) the `inconclusive` status, which no default code path sets (only an explicit human / orchestrator call);
  (b) `SETTLED_PROBLEM`, which equals today's tuple for every existing status; (c) the report's
  `K inconclusive` text, shown only when K > 0; (d) `classify_end`'s `error_max_budget_usd` kind (see Risks).
- No `spend` events, no new graph.json keys and no new session-start text in default runs, so existing
  ledgers, hash chains and graph.json files are byte-for-byte as before for the same inputs.
- Proof by test: the whole existing `tests/beacon` suite passes unchanged, plus a parametrised test that runs
  the same scripted stop sequences through `on_stop` with `experiment_mode` absent and `False` and asserts
  identical decisions and gate state (see Tests plan).

## Config keys

Added to `DEFAULT_CONFIG` (`beacon/ledger.py:84`); old ledgers get the defaults through `Ledger.config()`
(`beacon/ledger.py:501`, `dict(DEFAULT_CONFIG)` updated with the stored config), so no migration.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `experiment_mode` | bool | `false` | turns on everything in "Changes" |
| `budget_sessions` | int >= 0 | `0` (none) | max non-rate-limited sessions for the run, across watch restarts |
| `budget_usd` | number >= 0 | `0` (none) | max USD-equivalent (`total_cost_usd` summed) |
| `budget_tokens` | int >= 0 | `0` (none) | fallback when a session's cost is absent / 0: max tokens (result `usage`, all four fields) |

Validation: new `_check_experiment(cfg)` beside `_check_context_tokens` (`beacon/ledger.py:194`), called in
`Ledger.create` and `set_config`: `experiment_mode` must be a bool; budgets non-negative numbers, not bool
(`budget_sessions` / `budget_tokens` int); otherwise `LedgerError`. Budgets are read only when
`experiment_mode` is true; `beacon init` prints a warning if a budget is set without it. `--max-sessions` and
`--max-cost-usd` of `beacon watch` keep working and the stricter limit wins.

How ccbridge sets them (it already creates runs with `beacon init RUN CHECKLIST --set ...`):

```bash
python3 -m beacon init RUN checklist.md --set experiment_mode=true \
    --set budget_sessions=4 --set budget_usd=12.5 --set budget_tokens=0
```

`_coerce` (`beacon/cli.py:80`) already turns `true` / `4` / `12.5` into the right types. To change a live run's
remaining budget the orchestrator calls `Ledger.set_config(key, value, actor="orchestrator")` through its ledger
helper (event `config`, shown on the board's decision list). ccbridge passes the REQ's **remaining** budget at
run creation; beacon does not know about REQs.

## Ledger and graph

- **Schema**: none. `nodes.status` is free text (no CHECK); `SCHEMA_VERSION` stays 1; no migration of
  existing ledgers. An older beacon reading a ledger with `inconclusive` treats it as not open (it is not in
  `OPEN`) and as not closed in its `("done", "abandoned")` checks: harmless for reading.
- **New event types** (in the hash chain): `spend` (actor `watchdog`; `{session, n, cost_usd, tokens,
  limited}`), `budget_settle` (actor `watchdog` or `gate`; `{why, detail, spent, budget, problems}`).
  `status` events to `inconclusive` carry the actor in the event row (`human`, `orchestrator`, `watchdog`,
  `gate`) and `{id, from, to: "inconclusive", reason, closed, dropped}`.
- **Board decision list**: `DECISION_EVENTS` (`beacon/board.py:88`) gains `budget_settle`; `_verdict_why`
  renders it as verdict `inconclusive (budget)`, why = `why: detail`, node = null (one row), and the per-problem
  `status` changes are visible on the nodes. Actor `watchdog` / `gate` shows as `beacon` (existing mapping).
- **graph.json**: node `status` already passes through raw, so `"status": "inconclusive"` appears with no code
  change; `reason` holds the why. In experiment mode only, a top-level key `"experiment": {"budget": {...},
  "spent": {...}, "exhausted": ""}` from `budget_state()` (absent in default runs; schema name stays
  `beacon.graph/1`, the change is additive). The ccbridge board renders `inconclusive` as settled-not-done
  (its own colour, e.g. amber, with the reason on hover) and the budget bar from `experiment`: ccbridge's side.
- **REPORT.md / mermaid**: see Changes section 5.

## Tests plan

New file `tests/beacon/test_experiment.py` (VM-free, no Claude Code, no network; uses the fake runner pattern of
`tests/beacon/test_watchdog.py` and the ledger fixtures of `tests/beacon/test_gate.py`):

1. `test_config_defaults_and_validation`: defaults present; `create` / `set_config` refuse
   `experiment_mode="yes"`, `budget_sessions=-1`, `budget_usd=True`; `beacon init --set` coerces types.
2. `test_budget_sessions_ends_cleanly`: experiment run, `budget_sessions=2`, fake runner ending each session
   without a gate allow; watch returns `why == "budget_sessions"` after exactly 2 sessions; every
   todo / in_progress / blocked problem is `inconclusive` with actor `watchdog` and a reason; descendants
   `abandoned`; open questions obsolete; `REPORT.md` and `watch_end` written; a `pending_verification`
   problem is left as is.
3. `test_budget_usd_and_tokens`: cost 3.0 per session, `budget_usd=5` -> ends after 2 with `budget_usd`;
   session cap passed as `--max-budget-usd` = remaining (2.0) on session 2; cost 0 with tokens ->
   `budget_tokens`.
4. `test_spend_survives_watch_restart`: two `watch()` calls on the same ledger; the second starts with the
   first's spend and stops at the budget.
5. `test_rate_limited_sessions_not_counted`: a rate-limited session writes `spend` with `limited=true` and does
   not count toward `budget_sessions`.
6. `test_max_budget_result_is_clean_end`: `classify_end` on `subtype=error_max_budget_usd` -> `max_budget`; no
   retry; run ends on the budget at the next loop top.
7. `test_stop_gate_accepts_inconclusive`: one problem set `inconclusive` by `orchestrator`, the other done ->
   `on_stop` returns `allow no_open_problems`; with an open problem left, `block open_work` as before.
8. `test_orchestrator_sets_inconclusive_with_reason`: orchestrator / human succeed and the event records actor
   and reason; empty or short reason refused; worker refused (problem rule); from `done` / `abandoned` /
   `proposed` refused; on a node refused; `reopen` from inconclusive works; `add_node` / `attach_evidence` /
   `propose_done` on an inconclusive problem refused like on `abandoned`.
9. `test_stall_experiment_stops_without_lighthouse`: experiment mode, `max_lighthouse_calls=5`, a lighthouse
   stub that records calls; `k_stall` stops without progress -> `allow stalled`, stub never called, report
   names the next node; under the watchdog the run ends `gate_stalled`; an orchestrator `add_node` resets it.
10. `test_experiment_no_followups_no_stepback`: a final message listing unknowns creates no nodes and no
    `leftovers_unrecorded` block; the nudge has no `STEP_BACK` text and has the experiment line.
11. `test_default_mode_unchanged`: parametrised over `experiment_mode` absent / `False`: the same scripted
    stop sequences (stall to `lighthouse_exhausted`, lighthouse stub path to `lighthouse_dry`, leftovers block,
    soft / hard budget, rotation) give identical decisions and gate state; no `spend` / `budget_settle` events;
    `board_data` has no `experiment` key; watch with budgets set but mode off ignores them.
12. `test_graph_and_report_render_inconclusive`: `board_data` node status `inconclusive`, `budget_settle` in the
    decision list, `experiment` key present in experiment mode; `REPORT.md` counts and styles it.
13. `test_chat_inconclusive`: `beacon: inconclusive P1 <why>` sets it as `human`.

Existing files to extend lightly: `tests/beacon/test_board.py` (status passthrough), `tests/beacon/test_no_model_calls.py`
(experiment mode makes no model call with every model budget at 0, and none at a stall even with budgets > 0).
Run: `python3 -m pytest -q -p no:cacheprovider tests/beacon/test_experiment.py`, then all of `tests/beacon`.

## Write set

The implementing worker owns:

- `beacon/ledger.py` (status, constants, `set_status`, `settle_inconclusive`, `record_spend`, `spent`,
  `budget_state`, config keys and validation)
- `beacon/gate.py` (experiment branches, `stall_report`, nudge line)
- `beacon/watchdog.py` (`SessionResult.tokens`, spend recording, budget end, per-session cap, `max_budget`
  kind, `GATE_FINAL`)
- `beacon/lighthouse.py` (settled check at line 299 only)
- `beacon/board.py` (`experiment` key, `budget_settle` decision row)
- `beacon/report.py` (style, counts, budget / inconclusive sections)
- `beacon/hooks.py` (session-start experiment line)
- `beacon/chat.py` (`inconclusive` command, help)
- `beacon/cli.py` (init warning for budgets without the mode)
- `beacon/README.md` (an "Experiment mode" section; the config keys), `beacon/EXPERIMENT.md` (mark as
  implemented, fix line references)
- `tests/beacon/test_experiment.py` (new), `tests/beacon/test_board.py`, `tests/beacon/test_no_model_calls.py`

Not touched: `beacon/WORKER.md` / the worker rules (the experiment line comes through SessionStart and the
nudge), `beacon/project.py`, `beacon/tools.py` / `beacon/mcp_server.py` (the worker gets no new tool).

## Risks

1. **Should the worker be able to set `inconclusive`?** Recommended: no (contract: orchestrator or beacon). The
   worker says it in its message / an `ask(need_info)` with evidence ids; a stall then stops the run and the
   orchestrator decides. Keeps the "worker cannot settle its own problem" invariant.
2. **Which problems does a budget settle?** Recommended: `todo`, `in_progress`, `blocked`. `pending_verification`
   keeps its candidate for the orchestrator to verify (a result found on the last session must not be thrown
   away); `proposed` stays a proposal. The report lists both under "Needs you".
3. **Budget only at session boundaries.** A single long session can overrun `budget_tokens` (no live cost in
   the stream). Recommended: accept; money is capped inside the session by `--max-budget-usd` = remaining;
   context rotation (300k) bounds one session's growth. A live token check (cumulative usage from assistant
   messages, ended like the context ceiling) is a later option.
4. **`error_max_budget_usd` exact subtype.** Not measured in this repo. Recommended: the implementer measures
   it once with `claude -p --max-budget-usd 0.01` and pins it in a fixture; until then also match the result
   text ("budget"). Its handling is new in default mode too, but only changes a case today misread as a crash.
   As built: measured on 2026-11-30 outside a beacon run (a run refuses to start the CLI from a worker's shell):
   `claude -p --max-budget-usd 0.01 --output-format stream-json --verbose "say ok"` ends with a result line
   `subtype=error_max_budget_usd`, `is_error=true`, `result=null` (no text at all), `total_cost_usd=0.1468554`,
   `num_turns=1`, exit code 1. `classify_end` matches the subtype alone; the values are pinned in the fixture
   `MAX_BUDGET_RESULT` in `tests/beacon/test_experiment.py`. The per-session cap overshoots by up to one turn
   (0.15 USD spent on a 0.01 cap): the CLI checks the cap between turns, so `budget_usd` is a soft ceiling,
   exceeded by at most one turn's cost of the last session.
5. **Tokens definition.** Recommended: all four `usage` fields of the `result` line (conservative: cache reads
   count toward usage limits), max per session id like cost. If ccbridge prefers billed-equivalent tokens it can
   set `budget_usd` instead; Claude Code reports `total_cost_usd` even on a subscription.
6. **Stall threshold in experiment mode.** `k_stall` 4 / `k_idle` 2 unchanged; ccbridge can tune them with
   `--set`. Recommended: keep defaults; a stall ends the run, so a lower value wastes less budget but stops
   earlier on slow measurements.
7. **Follow-ups off in experiment mode.** Recommended: off (unknowns are the result). If ccbridge wants lists
   kept as notes, a later `followup_policy=propose` in experiment mode puts them to the orchestrator without
   blocking.
8. **Older beacon on a new ledger.** Not a concern for ccbridge (one beacon per machine); harmless for reading
   (Ledger and graph above).
