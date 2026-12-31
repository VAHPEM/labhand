# -*- coding: utf-8 -*-
"""beacon.hooks — the Claude Code hook entry points.

    python3 -m beacon.hooks stop            (Stop)
    python3 -m beacon.hooks session-start   (SessionStart)
    python3 -m beacon.hooks pre-tool-use    (PreToolUse)
    python3 -m beacon.hooks post-tool-use   (PostToolUse: activity hash only)
    python3 -m beacon.hooks stop-failure    (StopFailure, observability only)
    python3 -m beacon.hooks user-prompt-submit  (UserPromptSubmit: `beacon:` commands, answers in chat)

A session is supervised only if it was launched with BEACON_RUN=<run dir> in
its environment (hooks inherit Claude Code's environment). Every other session
in the same project passes straight through — this is the session isolation the
ralph-loop plugin lacked.

FAIL-OPEN: any exception inside a hook is logged to <run>/hook-errors.log and the
hook exits 0 with no output, i.e. the stop is allowed / the tool runs. A broken
supervisor must never turn into an infinite, money-burning loop. One exception: the
PreToolUse guard itself (`guard`) fails CLOSED: if it raises, pre_tool_use logs it and
refuses that one tool call (GUARD_CRASHED), since allowing it would disarm the guard.
"""
import base64
import fnmatch
import hashlib
import itertools
import json
import os
import re
import shlex
import sys
import time
import traceback
import warnings

from .board import refresh_if_open
from .ledger import Ledger, run_dir

WRITE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
TASK_TOOLS = ("TodoWrite", "TaskCreate", "TaskUpdate")
# Tools that make the session submit a prompt to itself later. Such a prompt would reach the
# UserPromptSubmit hook as if the human had typed it (and `beacon:` there acts as the human).
SCHEDULE_TOOLS = ("CronCreate", "ScheduleWakeup")
# A second Claude Code started from Bash inherits BEACON_RUN: its prompts would also look human.
NESTED_CLAUDE = re.compile(r"(?:^|[;&|(`]\s*|\$\(\s*|\b(?:exec|nohup|xargs|npx|sudo)\s+|\benv\s+(?:\S+=\S*\s+)*"
                           r"|\btimeout\s+\S+\s+)(?:\S*/)?claude(?=\s|$|[;&|)`])")
OWN_TOOL_PREFIX = "mcp__beacon__"
# THE classification of every `beacon` CLI subcommand (one source of truth): the PreToolUse guard's regex
# and message below, setup-project's deny rules (project.PROTECT_DENY) and the CLI's own worker-context
# refusal (cli.main) are all built from these. tests/beacon check that every subcommand of cli.build_parser
# is in exactly one of HUMAN_COMMANDS / WORKER_COMMANDS.
# Human-only: the worker could otherwise verify its own candidate, answer its own questions, set notify_cmd
# (a shell command the hooks run), or start a nested supervised Claude Code (claude / watch / demo / eval),
# which inherits the run and possibly a bypassPermissions mode.
HUMAN_COMMANDS = ("answer", "verify", "set-verify", "reopen", "config", "lighthouse", "init",
                  "setup-project", "teardown-project", "claude", "watch", "demo", "eval")
# Read-only views the worker may run from Bash.
WORKER_COMMANDS = ("status", "report", "graph", "check", "hooks-config", "log", "transcript",
                   "calibrate-refusals", "doctor")
# The human commands that start a Claude Code session: also refused by the CLI itself when it runs inside a
# supervised session (inherited BEACON_RUN, stdin not a TTY), so even an invocation the regex misses is blocked.
NESTED_SESSION_COMMANDS = ("claude", "watch", "demo", "eval")


# ---- the Bash guard's view of a command line: shell words, not raw text (review P4) ----
# Matching raw text missed `.claude/beacon 'claude'`, `python3 -mbeacon watch`, `beacon -- watch`, a repeated
# `--run X`, `beacon${IFS}watch`; it also blocked ordinary commands that merely mention the words
# (`grep 'beacon watch' README.md`). So the command is split into shell words (quotes and backslashes removed)
# and simple commands (at ; & | ( ) ` and newlines), and only a beacon invocation in COMMAND POSITION counts.
_BEACON_MODULES = ("beacon", "beacon.cli", "beacon.__main__")
_PREFIX_WORDS = ("exec", "nohup", "sudo", "command", "builtin", "time", "nice", "caffeinate", "stdbuf", "doas",
                 "setsid", "chronic")
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "fish")
_PY_OPTS_WITH_ARG = ("-X", "-W", "-Q")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _shell_words(cmd):
    """The command's simple commands, each a list of shell words. Unparseable quoting falls back to
    whitespace splitting with the quote characters dropped (a guard reads too much rather than too little)."""
    text = re.sub(r"\$\{IFS\}|\$IFS\b", " ", cmd).replace("\r\n", "\n").replace("\\\n", " ")
    text = text.replace("\r", "\n").replace("\n", " ; ")
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()`")
        lex.whitespace_split = True
        lex.commenters = ""
        toks = list(lex)
    except ValueError:
        toks = re.sub(r"[;&|()`]", lambda m: f" {m.group(0)} ", re.sub(r"[\"'\\]", "", text)).split()
    segs, cur = [], []
    for t in toks:
        if t and all(ch in ";&|()`" for ch in t):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t[1:] if t.startswith("$") and t[1:2] == "(" else t)
    if cur:
        segs.append(cur)
    return segs


def _strip_prefixes(words):
    """Drop what runs another command without being it: VAR=x, env [-i] [-u N] [VAR=x], nohup, sudo, timeout N,
    xargs [opts], uv/poetry/pipenv run, ... Returns (words from the command word on, ran_through_xargs)."""
    i, xargs = 0, False
    while i < len(words):
        w, base = words[i], os.path.basename(words[i])
        if _ASSIGN.match(w):
            i += 1
        elif base == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or _ASSIGN.match(words[i])):
                i += 2 if words[i] in ("-u", "-C", "-S", "--unset", "--chdir") else 1
        elif base in _PREFIX_WORDS:
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-u", "-g", "-n", "-C", "-a", "-p", "-h") else 1
        elif base in ("timeout", "gtimeout"):
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-s", "-k", "--signal", "--kill-after") else 1
            i += 1                                           # the duration
        elif base == "script":                               # script [-adkpqr] [-F p] [-t t] file command...
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-F", "-t", "-T", "-c", "-E", "-I", "-O", "-B") else 1
            i += 1                                           # the typescript file
        elif base == "xargs":
            xargs, i = True, i + 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in ("-I", "-n", "-P", "-L", "-d", "-E", "-s", "-J", "-R") else 1
        elif base in ("uv", "poetry", "pipenv", "pdm", "hatch", "rye") and i + 1 < len(words) \
                and words[i + 1] == "run":
            i += 2
        else:
            break
    return words[i:], xargs


def _beacon_args(words):
    """If `words` (from the command word on) invoke the beacon CLI, return the words after the CLI itself,
    else None. Recognised: anything named `beacon` (.claude/beacon, a PATH entry), `python[3[.x]] [opts]
    -m beacon[.cli|.__main__]` (also `-mbeacon`, `-Im beacon`), `python .../beacon/cli.py|__main__.py`."""
    if not words:
        return None
    base = os.path.basename(words[0])
    if base == "beacon":
        return words[1:]
    if not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?|pypy3?", base):
        return None
    i = 1
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            break
        if w.startswith("--"):                               # --check-hash-based-pycs MODE, --help, ...
            i += 2 if w == "--check-hash-based-pycs" else 1
            continue
        if w.startswith("-") and len(w) > 1:                 # a cluster of short options: -I, -Im, -mbeacon, -Xdev
            for k, ch in enumerate(w[1:], 1):
                rest = w[k + 1:]
                if ch in "XW":                               # takes a value, attached or the next word
                    i += 1 if rest else 2
                    break
                if ch == "m":
                    mod = rest if rest else (words[i + 1] if i + 1 < len(words) else "")
                    after = i + 1 if rest else i + 2
                    return words[after:] if mod in _BEACON_MODULES else None
                if ch == "c":
                    return None
            else:
                i += 1
            continue
        break
    if i < len(words):
        norm = words[i].replace("\\", "/")
        if re.search(r"(?:^|/)beacon(?:/(?:cli|__main__)\.py)?/?$", norm):
            return words[i + 1:]
    return None


def _beacon_subcommand(rest):
    """The subcommand argparse would see: skips `--`, `--run X`, `--run=X` (any number) and other options."""
    i = 0
    while i < len(rest):
        w = rest[i]
        if w == "--run":
            i += 2
        elif w.startswith("-"):
            i += 1
        else:
            return w
    return None


def _python_c_code(words):
    """The code of `python [opts] -c CODE` (also -Ic CODE, -cCODE), else None."""
    if not words or not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?|pypy3?", os.path.basename(words[0])):
        return None
    i = 1
    while i < len(words):
        w = words[i]
        if w == "--" or not w.startswith("-") or len(w) < 2:
            return None
        if w.startswith("--"):
            i += 1
            continue
        step = 1
        for k, ch in enumerate(w[1:], 1):
            rest = w[k + 1:]
            if ch in "XW":
                step = 1 if rest else 2
                break
            if ch == "m":
                return None
            if ch == "c":
                return rest if rest else (words[i + 1] if i + 1 < len(words) else "")
        i += step
    return None


def human_cli_hit(cmd, _depth=0):
    """The human-only beacon subcommand `cmd` would run (from HUMAN_COMMANDS), else None."""
    if _depth > 3:
        return None
    human = set(HUMAN_COMMANDS)
    for seg in _shell_words(cmd):
        words, xargs = _strip_prefixes(seg)
        if not words:
            continue
        base = os.path.basename(words[0])
        if base == "eval" and len(words) > 1:                     # the shell builtin: its arguments are a command
            hit = human_cli_hit(" ".join(words[1:]), _depth + 1)
            if hit:
                return hit
            continue
        if base in _SHELLS:
            j, script = 1, None
            while j < len(words):
                w = words[j]
                if w.startswith("-") and not w.startswith("--") and "c" in w:     # sh -c STRING, bash -lc STRING
                    hit = human_cli_hit(words[j + 1], _depth + 1) if j + 1 < len(words) else None
                    if hit:
                        return hit
                    break
                if w.startswith(("-", "+")):
                    j += 2 if w in ("-o", "+o", "--rcfile", "--init-file") else 1
                    continue
                script = j                                       # sh .claude/beacon watch: the wrapper is a script
                break
            if script is None:
                continue
            words = words[script:]
        code = _python_c_code(words)
        if code is not None:                                     # python -c "...beacon.cli...main(['watch'])"
            if "beacon" in code and re.search(r"\bcli\b|__main__|runpy|\bmain\b", code):
                for c in HUMAN_COMMANDS:
                    if re.search(r"""['"]""" + re.escape(c) + r"""['"]""", code):
                        return c
            continue
        if words[0].startswith("$") and len(words) > 1 and words[1] in human:   # B=.claude/beacon; $B watch
            return words[1]
        rest = _beacon_args(words)
        if rest is None:
            continue
        sub = _beacon_subcommand(rest)
        if sub in human:
            return sub
        if xargs and sub not in WORKER_COMMANDS:                 # echo watch | xargs .claude/beacon [{}]
            return "(subcommand from xargs)"
    return None


class _HumanCli:
    """HUMAN_CLI.search(cmd): truthy when `cmd` runs a human-only beacon subcommand (kept as the guard's
    historic interface; built from HUMAN_COMMANDS like everything else)."""

    @staticmethod
    def search(cmd):
        return human_cli_hit(str(cmd))


HUMAN_CLI = _HumanCli()


def _claude_in_command_position(cmd):
    for seg in _shell_words(cmd):
        words, _ = _strip_prefixes(seg)
        if words and os.path.basename(words[0]) == "claude":
            return True
        if words and os.path.basename(words[0]) == "npx" and len(words) > 1 and \
                os.path.basename(words[1]) == "claude":
            return True
    return False

HUMAN_ONLY_MESSAGE = ("That beacon command is for the human (" + ", ".join(HUMAN_COMMANDS) + "). Use the beacon "
                      "tools; ask() if you need the human. A subagent is the Agent tool, not a nested session.")
WEB_TOOLS = ("WebSearch", "WebFetch")
# under .claude/; beacon-setup.json is setup's record of what it added (teardown removes exactly that)
PROTECTED_NAMES = ("settings.json", "settings.local.json", "beacon-setup.json")


def _append_jsonl(run, name, obj):
    try:
        with open(os.path.join(run_dir(run), name), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _notify(L, event, report_path=""):
    cmd = (L.config().get("notify_cmd") or "").strip()
    if not cmd:
        return
    env = dict(os.environ, BEACON_EVENT=event, BEACON_REPORT=report_path, BEACON_RUN_DIR=L.dir)
    try:
        from .shellrun import run
        run(cmd, env=env, timeout=20)                          # sh, or Git Bash on Windows (as Claude Code)
    except Exception:  # noqa: BLE001  -- a notification must never break the hook
        pass


# ---------------------------------------------------------------- Stop
def stop(run, inp):
    from .classify import classify
    from .followups import extract
    from .gate import on_stop, stop_lock
    from .lighthouse import run_lighthouse
    from .report import write_report

    L = Ledger.open(run)
    try:
        _append_jsonl(run, "outputs.jsonl", {
            "ts": time.time(), "session": inp.get("session_id"),
            "stop_hook_active": inp.get("stop_hook_active"), "transcript_path": inp.get("transcript_path"),
            "text": inp.get("last_assistant_message") or ""})
        _remember_session(run, inp)
        t0 = time.monotonic()
        with stop_lock(L.dir) as locked:
            if not locked:
                L.record("stop_lock_timeout", {"session": inp.get("session_id")})
            d = on_stop(L, inp, lighthouse=run_lighthouse, classifier=classify, followup=extract,
                        rotate=os.environ.get("BEACON_WATCHDOG") == "1", started=t0)
        record = {"ts": time.time(), "session": inp.get("session_id"), "action": d.action, "why": d.why,
                  "reason": d.reason, "report": d.report, "classified": d.classified or None,
                  "lighthouse": {k: d.lighthouse.get(k) for k in ("status", "added", "added_desc", "detail", "review")}
                  if d.lighthouse else None}
        g = L.gate_state()
        if d.action == "block":
            _append_jsonl(run, "decisions.jsonl", record)
            refresh_if_open(L)
            nxt = L.next_node()
            msg = (f"beacon ▸ kept the session going (stop {g['stops']}, forced {g['forced']}/"
                   f"{L.config()['hard_forced']})" + (f"; next: {nxt['id']} {nxt['title']}" if nxt else ""))
            if d.lighthouse.get("added"):
                msg += (f"; lighthouse{' (you asked)' if d.lighthouse.get('requested_by') else ''} queued "
                        f"{len(d.lighthouse['added'])} idea(s)")
            fu = (d.classified or {}).get("followups") or {}
            if fu.get("work"):
                msg += f"; Claude listed unfinished work -> {len(fu['work'])} node(s): {', '.join(fu['work'][:6])}"
            if d.why == "leftovers_unrecorded":
                msg += "; Claude listed unfinished work (no model to read it): told it to do or record each item"
            told = " ".join((d.reason or "").split())
            msg += "\n→ told Claude: " + (told[:420] + " …" if len(told) > 420 else told)
            return {"decision": "block", "reason": d.reason, "systemMessage": msg[:700]}
        integrity = L.verify_integrity()
        path = write_report(L, d, integrity)
        record["report_path"] = path
        _append_jsonl(run, "decisions.jsonl", record)
        refresh_if_open(L)
        # never run a command taken from a ledger that failed its check; no notice for a stop the
        # human chose (pause, plan mode) or a pause for background work
        if integrity[0] and d.why not in ("paused", "plan_mode", "background_wait"):
            _notify(L, "stop:" + d.why, path)
        msg = f"beacon ▸ let the session stop: {d.why}. Report: {path}"
        qs = L.questions("open")
        pend = [p for p in L.problems() if p["status"] == "pending_verification"]
        prop = [p for p in L.problems() if p["status"] == "proposed"]
        if qs or pend or prop:
            from .chat import _questions
            msg += "\nWaiting on you:"
            for p in pend[:5]:
                msg += (f"\n{p['id']} candidate: {(p.get('candidate') or '')[:200]}  -> `beacon: verify {p['id']}` "
                        f"or `beacon: verify {p['id']} reject <why>`")
            for p in prop[:5]:
                msg += (f"\n{p['id']} proposed by Claude: {p['title'][:160]}  -> `beacon: accept {p['id']}` "
                        f"or `beacon: reject {p['id']} <why>`")
            if qs:
                from .chat import how_to_answer
                msg += "\n" + _questions(L)[:1200] + "\n" + how_to_answer(qs, plain_ok=d.why == "awaiting_human")
            msg += "\n(`beacon: help` lists the chat commands.)"
        elif d.report:
            msg += "\n" + d.report[:400]
        return {"systemMessage": msg}
    finally:
        L.close()


def _remember_session(run, inp):
    """Record where Claude Code keeps this session's transcript (every hook input carries it)."""
    sid, path = inp.get("session_id"), inp.get("transcript_path")
    if not sid or not path:
        return
    try:
        with open(os.path.join(run_dir(run), "sessions.jsonl"), encoding="utf-8") as fh:
            if any(json.loads(x).get("session") == sid for x in fh if x.strip()):
                return
    except (OSError, ValueError):
        pass
    _append_jsonl(run, "sessions.jsonl", {"ts": time.time(), "session": sid, "transcript_path": path,
                                          "source": inp.get("source") or inp.get("hook_event_name")})


# ---------------------------------------------------------------- SessionStart
ROTATION_CONTEXT = (
    "This is a FRESH session after a context rotation: the previous session of this run ({tokens} context tokens) "
    "was ended {how}, {why}. Nothing of its conversation is "
    "here. Continue from the ledger: the open problems, their evidence and notes (ledger_view, problem_note), "
    "and the files in the project; re-read only what the next step needs.")
UNREAD_CONTEXT = (" It ended before it read the results of its last calls, which did run (check their effect before "
                  "you repeat one; read less at once): {unread}")
CONTEXT_WARNING = (
    "[beacon] This session's context is at {tokens} of {limit} tokens. Bring the current step to a checkpoint now and "
    "record it with the beacon tools: the evidence so far, what is half done in which file, what comes next. From "
    "{limit} on only the beacon tools work; then a fresh session goes on from the ledger, without this conversation.")
CONTEXT_CLOSED = (
    "beacon: this session's context limit is reached ({tokens} of {limit} tokens), so only the beacon tools still "
    "work. Record what is not in the ledger yet (attach_evidence: results, what is half done in which file, what "
    "comes next), then end your turn: a fresh session goes on from the ledger. This is not a problem to solve.")


def _pending_rotation(L):
    """The watch's latest rotation if no session has started since it (this session is its fresh one)."""
    rots = L.events(etype="rotate")
    if not rots:
        return None
    if L.events(since_seq=rots[-1]["seq"], etype="session_start"):
        return None
    return json.loads(rots[-1]["payload"])


def session_start(run, inp):
    _remember_session(run, inp)
    L = Ledger.open(run)
    try:
        ok, why = L.verify_integrity()
        src = inp.get("source", "")
        if not ok:
            ctx = (f"A beacon run is configured for this session, but its ledger failed the integrity "
                   f"check ({why}). Tell the human and do not write to the ledger.")
            return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}
        rotation = _pending_rotation(L) if src in ("", "startup") else None
        L.record("session_start", {"session": inp.get("session_id"), "source": src})
        answered = [q for q in L.questions("answered") if not q["delivered"]]
        parts = [
            f"A beacon run \"{L.title()}\" supervises this session (session start reason: {src or 'startup'}).",
            "The ledger below is the source of truth for what is done and what is left. "
            "The Stop gate keeps the session going while workable nodes remain.",
            "Tools (beacon MCP server): ledger_view, problem_note, add_node, start_node, attach_evidence, set_status, "
            "propose_done, claim_near_done, ask, mark_waiting, vm_check, propose_problem.",
            "", _tree_for_start(L),
        ]
        if L.config().get("experiment_mode"):
            from .gate import budget_line
            parts.insert(3, "Experiment mode: " + budget_line(L) + " A stall ends the run for the orchestrator; "
                         "inconclusive is an allowed outcome, decided by the orchestrator.")
        if rotation is not None:
            parts[1:1] = [ROTATION_CONTEXT.format(tokens=rotation.get("context_tokens") or "?",
                                                  how="at its Stop" if rotation.get("how") == "stop"
                                                  else "by the watch (no Stop came)",
                                                  why="after its forced-continuation budget (rotate_every)"
                                                  if rotation.get("why") == "forced_continuations" else
                                                  "because every turn re-reads the whole context")
                          + (UNREAD_CONTEXT.format(unread=str(rotation["unread"])[:500])
                             if rotation.get("unread") else "")]
        for q in answered:
            parts.append(f"The human answered question #{q['id']} ({q['kind']}): {q['answer']}")
        if answered:
            L.mark_delivered([q["id"] for q in answered])
        nxt = L.next_node()
        if nxt is not None:
            parts.append(f"Next node by the ledger's ordering: {nxt['id']} \"{nxt['title']}\".")
        open_n, total = len(L.open_problems()), len(L.problems())
        msg = f"beacon ▸ run \"{L.title()}\" supervises this session: {open_n}/{total} problem(s) open."
        if os.path.exists(os.path.join(inp.get("cwd") or os.getcwd(), ".claude", "beacon")):
            msg += (" In this chat: `! .claude/beacon log` (what beacon replied), "
                    "`! .claude/beacon transcript -n 40`, `! .claude/beacon status`.")
        else:
            msg += f" Its log: `python3 -m beacon log -f --run {L.dir}` in a terminal."
        return {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                       "additionalContext": "\n".join(parts)[:9000]},
                "systemMessage": msg}
    finally:
        L.close()


# ---------------------------------------------------------------- PreToolUse
def _variants(path):
    """A path as it may appear in a shell command: absolute, ~/..., $HOME/..."""
    out = {path}
    home = os.path.expanduser("~")
    if home and path.startswith(home + os.sep):
        rest = path[len(home):]
        out |= {"~" + rest, "$HOME" + rest, "${HOME}" + rest}
    return out


def protected_paths(run):
    rd = os.path.realpath(run_dir(run))
    pkg = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    return [rd, pkg]


def _under(path, roots):
    rp = os.path.realpath(os.path.expanduser(path))
    return any(rp == r or rp.startswith(r + os.sep) for r in roots)


# An agent definition can carry `permissionMode: bypassPermissions`: one the worker writes (project
# .claude/agents or the user's ~/.claude/agents) would hand a subagent every permission. setup-project denies
# the edit (PROTECT_DENY: Edit/Write and every built-in file tool); this guard covers Bash and other MCP
# servers' file tools too.
#
# Precise, not a substring test: a path is an agent definition only when one of its components is `.claude`
# and the next is `agents` (whole components, case-insensitive like macOS file systems), after `~` expansion,
# `abspath` and resolving the symlinks of its existing prefix (`.claude/agents-notes.md`, `~/.claude/agentsX`
# are not). Only writes are refused: reading an agent file is harmless.
#
# Bash is parsed, not grepped, and a shell parse cannot be complete. Recognised (refused when a target is an
# agent definition): redirections (`>`, `>>`, `&>`, `N>`, `>|`, `<>`), `tee`, `cp`/`mv`/`ln`/`install`/
# `rsync`/`ditto`/`scp` destinations (`mv` and `ln` every operand; a recursive copy or a move onto a `.claude`
# directory too), `rm`/`rmdir`/`unlink`/`touch`/`mkdir`/`truncate`/`chmod`/... operands, `dd of=`, `sed -i` /
# `perl -i`, editors (vi, vim, nano, emacs, ed, ex, ...), `curl -o`, `wget -O/-P`, `tar -C`/`-f`, `unzip -d`,
# `git checkout|restore|mv|rm|...` operands, `find ... -delete|-exec`, and `python|perl|ruby|node|... -c/-e`
# code that names an agent path and writes. Followed through: `cd`/`pushd` within the command, `VAR=...`
# assignments and environment variables, globs and brace lists (matched against the component names, and
# expanded against the disk), quoting, `$(...)`, backticks, `bash -c`, `eval`, `sudo`/`env`/`xargs`/...
# prefixes, and heredocs fed to a shell or an interpreter. An unknown variable stands for one unknown
# component; a command that does not parse is refused when it names `.claude` next to `agents` at all.
# NOT recognised (documented gaps; the deny rules still cover the built-in Edit/Write tools, and Claude Code's
# auto-mode classifier is another layer): a script file run by an interpreter, a variable holding several
# components (`D=$(...); cat > "$D/x"` where `$D` is computed), writes into the current directory by a
# program not listed (`git checkout <branch>`, an archive extracted without `-C`), hard links, and an MCP
# server rooted inside `.claude` given a path relative to it.
AGENTS_DENIED = ("Agent definitions (.claude/agents in the project or your home) are off-limits during a beacon "
                 "run: one could grant a subagent permissions the run does not have. Reading them is allowed.")
_GLOB = re.compile(r"[*?\[]")
_UNKNOWN = "\x00"                       # stands for an unresolved variable: one unknown component
_UNKNOWN_CWD = "/" + _UNKNOWN           # the directory after a `cd` whose target is unknown
_DEEP = "\x01"                          # stands for any number of components (`find X -exec ... {}`: X/<any>)


def _component_is(comp, name):
    c = comp.lower()
    if c == name:
        return True
    if _UNKNOWN in c or c == _DEEP:
        return True
    # a shell glob matches a leading dot only literally (`build/*/*` does not reach a hidden directory)
    return bool(_GLOB.search(c)) and (c.startswith(".") or not name.startswith(".")) and fnmatch.fnmatchcase(name, c)


def _has_agents_pair(path):
    comps = path.split("/")
    return any(_component_is(a, ".claude") and _component_is(b, "agents") and not (_UNKNOWN in a and _UNKNOWN in b)
               for a, b in zip(comps, comps[1:]))


def _expanduser(p):
    """os.path.expanduser that never raises (`~` followed by the unknown marker, a NUL, is not a user name)."""
    try:
        return os.path.expanduser(p)
    except (ValueError, KeyError, TypeError):
        return p


def _path_forms(path, cwd):
    """The absolute forms of `path` to test: `abspath` (`./`, `//`, `..` folded) and `realpath` (symlinks of
    the existing prefix resolved), relative paths against `cwd`; a glob also by what it matches on disk."""
    p = _expanduser(path)
    if not os.path.isabs(p):
        p = os.path.join(cwd or os.getcwd(), p)
    forms = {os.path.normpath(p)}
    try:
        forms.add(os.path.realpath(p))
        if _GLOB.search(p) and _UNKNOWN not in p:
            for g in _capped_glob(os.path.normpath(p)):
                forms.add(os.path.realpath(g))
    except (OSError, ValueError, RecursionError):
        pass
    return forms


_GLOB_STATE = {"budget": 0, "cache": {}, "capped": False}   # per guard() call: entries left to read, results


def _reset_glob_state(budget=60000):
    _GLOB_STATE["budget"] = budget
    _GLOB_STATE["cache"] = {}
    _GLOB_STATE["capped"] = False


_reset_glob_state()


def _capped_glob(pattern, max_out=4000):
    """What an absolute glob can reach, for the guard: bounded by the directory entries it reads per guard()
    call (the hook runs on every Bash call: a `*` over a huge directory must not stall it) and by the paths it
    keeps. Hidden entries match only a component that starts with `.`, as in the shell. Past a bound it sets
    `_GLOB_STATE["capped"]` and returns what it has: the policies then refuse the word (fail closed, with the
    cap message). The result is not the full expansion: for the last component it keeps only symlinks (a plain
    entry's real path is its parent's real path plus its name, which `<real parent>/<pattern>`, also returned,
    stands for when matched by name), and for the others only directories."""
    cache = _GLOB_STATE["cache"]
    if pattern not in cache:
        cache[pattern] = _capped_glob_scan(pattern, max_out)
    return cache[pattern]


def _capped_glob_scan(pattern, max_out):
    parts = [p for p in pattern.split("/")[1:] if p]
    cur = ["/"]
    for k, part in enumerate(parts):
        last = k == len(parts) - 1
        nxt = []
        if not _GLOB.search(part):
            nxt = [os.path.join(c, part) for c in cur if os.path.lexists(os.path.join(c, part))]
        else:
            match = re.compile(fnmatch.translate(part)).match
            hidden_ok = part.startswith(".")
            for c in cur:
                if last:
                    nxt.append(os.path.join(os.path.realpath(c), part))
                left = _GLOB_STATE["budget"]
                n = 0
                try:
                    with os.scandir(c) as it:
                        for e in it:
                            n += 1
                            if n > left:
                                _GLOB_STATE["budget"] = -1
                                _GLOB_STATE["capped"] = True
                                return nxt[:max_out]
                            name = e.name
                            if (hidden_ok or name[0] != ".") and match(name):
                                try:
                                    keep = e.is_symlink() if last else e.is_dir()
                                except OSError:
                                    keep = True
                                if keep:
                                    nxt.append(os.path.join(c, name))
                except OSError:
                    pass
                _GLOB_STATE["budget"] = left - n
        if len(nxt) > max_out:
            _GLOB_STATE["capped"] = True
        cur = nxt[:max_out]
        if not cur:
            return []
    return cur


def is_agent_definition(path, cwd=None):
    """Is `path` inside (or is it) a `.claude/agents` directory: a whole `.claude` component followed by a
    whole `agents` component, as written (after `~`, `abspath`) or with the symlinks of its existing prefix
    resolved? Case-insensitive (macOS file systems usually are)."""
    if not isinstance(path, str) or not path or "\n" in path or len(path) > 4096:
        return False
    if path.startswith("file://"):
        path = path[len("file://"):]
    try:
        return any(_has_agents_pair(f) for f in _path_forms(path, cwd))
    except (TypeError, ValueError):
        return False


_is_agent_definition = is_agent_definition     # the name 171f4e5 used


# ---- Bash: what a command writes
_PUNCT = "();<>|&\n"
_ASSIGN = re.compile(r"^[A-Za-z_]\w*=")
_VAR = re.compile(r"\$(?:\{([A-Za-z_]\w*|\d+)\}|([A-Za-z_]\w*|\d)|[({'\"]|\W|$)")
_BRACE = re.compile(r"\{([^{}]*,[^{}]*)\}")
_HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh"}
_INTERP = re.compile(r"^(?:python[\d.]*|pypy[\d.]*|perl[\d.]*|ruby|node|nodejs|bun|deno|php|osascript|lua|"
                     r"rscript|tclsh|jshell|swift)$")
_HEREDOC_SHELL = re.compile(r"(?:^|[\s;|&(])(?:\S*/)?(?:(?:ba|z|da|k|c|tc)?sh|fish|eval|source)(?=[\s;|&)]|$)")
_HEREDOC_INTERP = re.compile(r"(?:^|[\s;|&(])(?:\S*/)?(?:python[\d.]*|pypy[\d.]*|perl[\d.]*|ruby|node|bun|deno|php|"
                             r"osascript|lua)(?=[\s;|&)]|$)")
_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "command", "builtin", "exec", "nice", "ionice", "timeout",
             "gtimeout", "stdbuf", "caffeinate", "chronic", "unbuffer", "then", "do", "else", "elif", "if",
             "while", "until", "!", "{", "}", "xargs", "arch", "script", "watch", "parallel"}
_WRAPPER_ARG_OPTS = {"sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}, "doas": {"-u", "-C"},
                     "env": {"-u", "-C", "-S", "-P"}, "nice": {"-n"}, "ionice": {"-c", "-n", "-p"},
                     "timeout": {"-s", "-k", "--signal", "--kill-after"}, "gtimeout": {"-s", "-k"},
                     "xargs": {"-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "-E", "-d", "-a"},
                     "arch": {"-arch"}, "watch": {"-n", "-d"}, "stdbuf": {"-i", "-o", "-e"}}
_ALL_OPERANDS = {"rm", "rmdir", "unlink", "touch", "mkdir", "truncate", "shred", "srm", "chmod", "chown", "chgrp",
                 "chflags", "xattr", "setfacl", "mkfifo", "mknod", "mv", "gmv", "ln", "gln", "tee", "gtee",
                 "sponge", "split", "csplit", "mktemp"}
_DEST = {"cp", "gcp", "install", "ginstall", "rsync", "ditto", "scp", "rcp"}
_EDITORS = {"vi", "vim", "nvim", "gvim", "mvim", "nano", "pico", "emacs", "emacsclient", "ed", "red", "ex", "micro",
            "joe", "jed", "kak", "hx", "helix", "mate", "subl", "code"}
_GIT_WRITE = {"checkout", "restore", "mv", "rm", "apply", "clone", "worktree", "stash", "reset", "switch", "am",
              "cherry-pick", "revert", "merge", "pull", "clean"}
_CWD_WRITERS = {"wget", "unzip", "7z", "7za", "cpio", "patch", "aa"}          # write into the cwd by default
_CODE_AGENTS = re.compile(r"\.claude\W{0,12}agents(?![\w.-])", re.I)
_CODE_WRITE = re.compile(r"\b(?:write\w*|writelines|dump|copy\w*|move|rename\w*|replace|symlink\w*|link\w*|"
                         r"mkdir\w*|makedirs|touch|unlink\w*|remove|rmtree|rm\w*|truncate|system|popen|Popen|run|"
                         r"call|check_call|check_output|exec\w*|spawn\w*|chmod\w*|append\w*|output\w*|"
                         r"put\w*|save\w*|create\w*|open\w*|mv|cp|install|delete\w*|remove\w*|rmdir|"
                         r"file_put_contents)\b|>")
_READ_OPEN_ONLY = re.compile(r"\bopen\s*\(([^()]*)\)")
# a write mode as an argument of its own (`'w'`, `"a+"`; perl `">"`, `">file"`, `"+<"`), or `mode=`: not the
# `'+'` between two concatenated string literals
_OPEN_MODE = re.compile(r"(?:^|,)\s*['\"](?:[rbt]*[wax+][rbt+]*['\"]|\+?>|\+<)|mode")


def _expand_vars(word, env):
    """$NAME / ${NAME} from the command's own assignments, then this environment; anything else (`$(...)`,
    `$1`, an unknown name) becomes the unknown-component marker."""
    def sub(m):
        name = m.group(1) or m.group(2)
        if name is not None:
            val = env.get(name, os.environ.get(name))
            return _UNKNOWN if val is None else val
        return _UNKNOWN + m.group(0)[1:]
    return _VAR.sub(sub, word) if "$" in word else word


def _braces(word, limit=64):
    out, todo = [], [word]
    while todo and len(out) + len(todo) <= limit:
        w = todo.pop()
        m = _BRACE.search(w)
        if not m:
            out.append(w)
            continue
        todo += [w[:m.start()] + alt + w[m.end():] for alt in m.group(1).split(",")]
    return out + todo


def _split_heredocs(cmd):
    """-> (the command with heredoc bodies taken out, [(line holding the `<<`, body, unterminated)])."""
    lines, out, docs, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in _HEREDOC.finditer(line):
            before = line[:m.start()]
            if before.count("'") % 2 or before.count('"') % 2:
                continue                                 # inside quotes: not a heredoc
            dash, delim, body = m.group(1), m.group(3), []
            while i < len(lines) and (lines[i].lstrip("\t") if dash else lines[i]) != delim:
                body.append(lines[i])
                i += 1
            docs.append((line, "\n".join(body), i >= len(lines)))
            i += 1                                       # the delimiter line
    return "\n".join(out), docs


def _tokens(cmd):
    lex = shlex.shlex(cmd.replace("\\\n", " ").replace("`", ";"), posix=True, punctuation_chars=_PUNCT)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _is_punct(tok):
    return bool(tok) and all(c in _PUNCT for c in tok)


def _code_writes(code, cwd):
    """Interpreter code (`python -c`, a heredoc fed to python, ...): names an agent path and writes?"""
    names_one = bool(_CODE_AGENTS.search(code))
    if not names_one:
        for m in re.finditer(r"[\w.~/$*?\[\]{}-]*agents[\w.~/$*?\[\]{}-]*", code, re.I):
            if any(is_agent_definition(w, cwd) for w in _braces(m.group(0))):
                names_one = True
                break
    return names_one and _code_has_write(code)


def _code_has_write(code):
    """Does interpreter code contain a write operation (an `open(...)` with no write mode does not count)?"""
    if not _CODE_WRITE.search(code):
        return False
    stripped = _READ_OPEN_ONLY.sub(lambda m: "" if not _OPEN_MODE.search(m.group(1)) else m.group(0), code)
    return bool(_CODE_WRITE.search(stripped))


# ---- text views for the fragment rules: a name split by concatenation or encoded is still seen
_CONCAT = re.compile(r"""(['"])\s*(?:[+.,]|\s)?\s*(['"])""")       # 'a'+'b', 'a'.'b', 'a' 'b', 'a','b'
_B64 = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
_HEX = re.compile(r"(?:[0-9a-fA-F]{2}){6,}")
_FEED = re.compile(
    # data fed to a shell or an interpreter as its program: `... | sh`, `| bash -s`, `| python3 -`, `eval`,
    # `source` / `.`, process substitution into a shell, a here-string into a shell, decoders
    r"\|\s*(?:\S*/)?(?:(?:sudo|doas|env|exec|command|nohup|builtin)\s+)*(?:(?:ba|z|da|k|c|tc)?sh|fish|eval|source|"
    r"python[\d.]*|pypy[\d.]*|perl[\d.]*|ruby|node|nodejs|bun|deno|php|lua|osascript|tclsh)"
    r"(?:\s+-[a-zA-Z]*)*(?:\s+-)?\s*(?:$|[;|&)<>])"
    r"|(?:^|[;&|(!{]|\b(?:then|do|else|sudo|doas|exec|command|builtin|time|nohup|env))\s*(?:eval|source)(?:\s|$)"
    r"|(?:^|[;&|(!{])\s*\.\s+\S"
    r"|(?:^|[\s;&|(])(?:\S*/)?(?:(?:ba|z|da|k|c|tc)?sh|fish|source|\.|python[\d.]*|perl[\d.]*|ruby|node|php)"
    r"(?:\s+-\S+)*\s*(?:<\(|<<<)"
    r"|>\(\s*(?:\S*/)?(?:(?:ba|z|da|k|c|tc)?sh|fish|python[\d.]*|perl[\d.]*|ruby|node|php)\b"
    r"|\b(?:g?base64|b64decode|openssl\s+(?:enc|base64))\b[^|;&]*\s(?:-d|-D|--decode)\b"
    r"|\bxxd\b[^|;&]*\s-r|\buudecode\b", re.I)


_FEEDS_LAST = ["", False]


def _feeds(cmd):
    """_FEED.search, remembered for the last command (both policies ask about the same one)."""
    if _FEEDS_LAST[0] != cmd:
        _FEEDS_LAST[:] = [cmd, bool(_FEED.search(cmd))]
    return _FEEDS_LAST[1]


def _decoded(text):
    """What a command could decode at run time: base64 and hex runs, backslash escapes (`\\x62`, `\\142`)."""
    out = []
    for m in (x.group(0) for x in itertools.islice(_B64.finditer(text), 32)):
        if len(m) > 65536:
            continue
        s = m.rstrip("=").replace("-", "+").replace("_", "/")
        try:
            raw = base64.b64decode(s + "=" * (-len(s) % 4))
        except (ValueError, TypeError):
            continue
        t = raw.decode("utf-8", "ignore")
        if t and sum(c.isprintable() or c.isspace() for c in t) >= 0.9 * len(t):
            out.append(t)
    for m in (x.group(0) for x in itertools.islice(_HEX.finditer(text), 32)):
        try:
            out.append(bytes.fromhex(m).decode("utf-8", "ignore"))
        except ValueError:
            pass
    if "\\" in text:
        try:
            with warnings.catch_warnings():              # `\;` and the like: "invalid escape sequence"
                warnings.simplefilter("ignore")
                out.append(text.encode("latin-1", "ignore").decode("unicode_escape", "ignore"))
        except (ValueError, UnicodeError, Warning):
            pass
    return out


_VIEWS_CACHE = {}


def _views(text):
    """-> (views, stripped): the text lowercased as written, with string-literal joins removed, and decoded
    (each with joins removed too); `stripped` = every view with all but letters and digits removed, forwards
    and reversed (for the long fragments only: a short one would match by chance)."""
    if text in _VIEWS_CACHE:
        return _VIEWS_CACHE[text]
    if len(_VIEWS_CACHE) > 64:
        _VIEWS_CACHE.clear()
    base = [text] + _decoded(text)
    views = []
    for v in base:
        low = v.lower()
        views += [low, _CONCAT.sub("", low)]
    stripped = []
    for v in views:
        s = re.sub(r"[^a-z0-9]", "", v)
        stripped += [s, s[::-1]]
    _VIEWS_CACHE[text] = (views, stripped)
    return views, stripped


def _fragment(text, short, long_=()):
    """The first fragment found in `text`'s views: `short` ones as substrings of the views, `long_` ones
    (letters and digits only) also in the stripped views."""
    views, stripped = _views(text)
    for f in short:
        if any(f in v for v in views):
            return f
    for f in long_:
        if any(f in s for s in stripped):
            return f
    return None


# ---- what a command must not write: one parser, two policies (agent definitions; beacon's protected paths)
_DESTRUCTIVE = {"rm", "rmdir", "unlink", "shred", "srm", "mv", "gmv"}       # an ancestor operand counts too
_RECURSIVE_ATTR = {"chmod", "chown", "chgrp", "chflags", "xattr", "setfacl"}  # ... with -R
_SETTINGS_NAMES = tuple(n.lower() for n in PROTECTED_NAMES) + ("beacon",)   # protected under a .claude directory
# interpreter code that writes and holds one of these (in any view: see _views) is refused. `settings.json`
# counts only with `claude` in the code or a `.claude` current directory: an app's settings.json / settings.py
# is not Claude Code's.
_CODE_FRAGMENTS = (".mcp.", "settings.local", "beacon-run", "beacon-setup")
_CODE_LONG = ("settingslocal", "beaconrun", "beaconsetup", "mcpjson")
_CODE_CLAUDE = (("settings.json",), ("settingsjson",))
# a command that feeds data to a shell or an interpreter, or writes to a target it computes at run time
# (`$(...)`, a variable from one, `cd -` with no earlier directory), is refused when it holds one of these
_FEED_SHORT = (".mcp", "mcp.json")
_FEED_LONG = ("beacon", "claude", "settings", "ledger")
_PIECE_STOP = {"users", "home", "private", "var", "tmp", "runs"}


class _AgentsPolicy:
    """Targets inside a `.claude/agents` directory (see AGENTS_DENIED)."""
    why = None
    full = ""
    deep_names = None

    def hit(self, w, cwd):
        if isinstance(w, str) and _DEEP in w:            # `find X ... {}`: X or anything under it
            pre = w[:w.index(_DEEP)].rstrip("/") or "/"
            names = self.deep_names                          # `-name '*.py'` cannot reach an agent's .md
            md = not names or any(n.lower().endswith((".md", "*")) for n in names)
            if md and _UNKNOWN not in pre and not _GLOB.search(pre):
                p = os.path.normpath(os.path.join(cwd or os.getcwd(), _expanduser(pre)))
                try:
                    if os.path.isdir(os.path.join(p, ".claude", "agents")):
                        return True
                except (OSError, ValueError):
                    pass
            w = w.replace(_DEEP, "*")
        return is_agent_definition(w, cwd)

    def ancestor(self, w, cwd, names=None, scope="all"):
        return False                        # removing agent definitions grants nothing

    def cwd_hit(self, cwd):
        return is_agent_definition(cwd)

    def code(self, code, cwd):
        return _code_writes(code, cwd)

    def raw(self, cmd):
        return bool(_CODE_AGENTS.search(cmd))

    def feed(self, what=None):
        views, stripped = _views(self.full)
        return any(_CODE_AGENTS.search(v) for v in views) or any("claudeagents" in s for s in stripped)


_AGENTS = _AgentsPolicy()


def _comp_match(comp, name, unknown_ok):
    """Does path component `comp` (maybe a glob, maybe holding an unresolved variable) match `name`?"""
    c = comp.lower()
    if _UNKNOWN in c:
        return unknown_ok
    if c == name:
        return True
    # a shell glob matches a leading dot only literally (`*` is not `.mcp.json`)
    return bool(_GLOB.search(c)) and (c.startswith(".") or not name.startswith(".")) and \
        fnmatch.fnmatchcase(name, c)


GLOB_CAP_DENIED = ("That command's globs reach more directory entries than beacon's guard checks ({why}), so it "
                   "could not tell whether they reach a protected path: narrow the glob (or list the paths).")


class _ProtectedPolicy:
    """beacon's protected paths as resolved write targets: inside a root (the run dir, the beacon package),
    `.claude/settings.json|settings.local.json|beacon-setup.json|beacon`, any `.mcp.json`. A target is tested
    as written (after `~`/`$HOME`, `cd`, `..`), with its symlinks resolved, and by what its glob matches on
    disk; a glob component is also matched against the protected names themselves (so a glob that matches
    nothing yet, or a run dir that does not exist yet, still counts). A target the guard cannot compute counts
    when the command holds a fragment of a protected name (see _FEED_LONG). `why` says what matched first;
    `capped` is set when the refusal is only the glob bound."""

    def __init__(self, roots):
        self.roots = [os.path.normpath(r) for r in roots or () if isinstance(r, str) and r.startswith("/")]
        self.rcomps = [r.lower().rstrip("/").split("/") for r in self.roots]
        frags = list(_CODE_FRAGMENTS)
        longf = list(_CODE_LONG)
        feed = list(_FEED_LONG)
        if self.roots and len(os.path.basename(self.roots[0])) >= 8:
            rid = os.path.basename(self.roots[0]).lower()
            frags.append(rid)                                       # the run id
            longf.append(re.sub(r"[^a-z0-9]", "", rid))
        # pieces of the run dir's parent (`beacon-runs`) and of the package's name (the run id counts whole)
        names = [rc[-2] for rc in self.rcomps[:1] if len(rc) > 1] + [rc[-1] for rc in self.rcomps[1:]]
        for comp in names:
            for piece in re.split(r"[^a-z0-9]+", comp):
                if len(piece) >= 5 and piece not in _PIECE_STOP and not piece.isdigit():
                    feed.append(piece)
        self.frags = tuple(frags)
        self.long = tuple(longf)
        self.feed_long = tuple(dict.fromkeys(feed + longf))
        self.paths = {v for r in self.roots for v in _variants(r)}
        self.why = None
        self.capped = False
        self.full = ""
        self.deep_names = None

    def _note(self, why):
        if self.why is None:
            self.why = why
        return True

    @staticmethod
    def _forms(w, cwd):
        if not isinstance(w, str) or not w or "\n" in w or len(w) > 4096:
            return ()
        if w.startswith("file://"):
            w = w[len("file://"):]
        try:
            return _path_forms(w, cwd)
        except (TypeError, ValueError):
            return ()

    def feed(self, what="a command that feeds data to a shell or an interpreter"):
        frag = _fragment(self.full, _FEED_SHORT + tuple(p.lower() for p in self.paths), self.feed_long)
        return bool(frag) and self._note(
            f"{what}, and the command holds {frag!r} (a fragment of a protected name, maybe split or encoded): "
            "refused, since the guard cannot see what it will run or write")

    def _deep_hit(self, w, f, cwd):
        """`f` holds the any-depth marker (`find X ... {}`): X or anything below it."""
        pre = f[:f.index(_DEEP)].rstrip("/") or "/"
        pc = pre.rstrip("/").split("/")
        for r, rc in zip(self.roots, self.rcomps):
            if all(_comp_match(c, n, True) for c, n in zip(pc, rc)):
                return self._note(f"{w!r} stands for anything under {pre}, which reaches {r}")
        return self.ancestor(pre, cwd, self.deep_names)

    def hit(self, w, cwd):
        forms = self._forms(w, cwd)
        for f in forms:
            if _DEEP in f:
                if self._deep_hit(w, f, cwd):
                    return True
                continue
            comps = f.rstrip("/").split("/")
            for r, rc in zip(self.roots, self.rcomps):
                if len(comps) >= len(rc) and all(_comp_match(c, n, True) for c, n in zip(comps, rc)):
                    return self._note(f"{w!r} resolves to {f}, inside {r}")
            for i, c in enumerate(comps):
                if _comp_match(c, ".mcp.json", False):
                    return self._note(f"{w!r} resolves to {f}, an MCP configuration file")
                if i + 1 < len(comps) and _comp_match(c, ".claude", False) and \
                        any(_comp_match(comps[i + 1], n, True) for n in _SETTINGS_NAMES):
                    return self._note(f"{w!r} resolves to {f}, Claude Code settings")
        if any(_UNKNOWN in f for f in forms) and \
                self.feed(f"a write target the guard cannot compute ({w!r}: `$(...)`, a variable, `cd -`, ...)"):
            return True
        if _GLOB.search(w) and _GLOB_STATE["capped"]:
            self.capped = self.why is None
            return self._note(f"{w!r}: the glob bound was reached")
        return False

    def ancestor(self, w, cwd, names=None, scope="all"):
        """Is the target a directory that holds a protected path (removing, moving or extracting into it reaches
        that)? names: `find -name` patterns limiting what goes; the settings files count only when one matches
        them (anything under a root does). scope: "all"; "roots" (no settings); "run" (the run dir only: for
        the implicit writes of git and extractors, which are ordinary in a project that holds the package)."""
        roots = list(zip(self.roots, self.rcomps))
        if scope == "run":
            roots = roots[:1]
        settings = scope == "all" and (not names or any(fnmatch.fnmatch(n, p.lower()) for p in names
                                                        for n in _SETTINGS_NAMES + (".mcp.json",)))
        for f in self._forms(w, cwd):
            comps = f.rstrip("/").split("/")
            for r, rc in roots:
                if len(comps) < len(rc) and all(_comp_match(c, n, False) for c, n in zip(comps, rc)):
                    return self._note(f"{w!r} resolves to {f or '/'}, which holds {r}")
            if not settings:
                continue
            if _comp_match(comps[-1], ".claude", False):
                return self._note(f"{w!r} resolves to {f}, a .claude directory (Claude Code settings)")
            if _UNKNOWN not in f and _DEEP not in f and not _GLOB.search(f):
                try:
                    if os.path.isdir(os.path.join(f, ".claude")) or os.path.isfile(os.path.join(f, ".mcp.json")):
                        return self._note(f"{w!r} resolves to {f}, which holds Claude Code settings / .mcp.json")
                except (OSError, ValueError):
                    pass
        return False

    def cwd_hit(self, cwd):
        """Does a program writing into the current directory land on a protected path?"""
        return self.hit(cwd, cwd) or (_comp_match(os.path.basename(cwd), ".claude", False) and
                                      self._note(f"the current directory {cwd} is a .claude directory"))

    def code(self, code, cwd):
        short, longf = self.frags + tuple(p.lower() for p in self.paths), self.long
        views, _ = _views(code)
        if any("claude" in v for v in views) or _comp_match(os.path.basename(cwd or ""), ".claude", False):
            short, longf = short + _CODE_CLAUDE[0], longf + _CODE_CLAUDE[1]
        frag = _fragment(code, short, longf)
        if frag and _code_has_write(code):
            return self._note(f"interpreter code that writes and mentions {frag!r}, a fragment of a protected "
                              "name (maybe split or encoded): refused conservatively, since code can assemble a "
                              "path the guard cannot resolve")
        return False

    def raw(self, cmd):
        low = cmd.lower()
        frag = next((f for f in self.frags if f in low), None) or next((p for p in self.paths if p in cmd), None)
        return bool(frag) and self._note(f"a command the guard cannot parse that mentions {frag!r}")


PROTECTED_DENIED = ("That command writes to a path the beacon supervisor protects ({why}). The guard resolves "
                    "`cd`, globs, `~`/`$HOME`, `..` and symlinks. Change the ledger only through the beacon tools; "
                    "Claude Code settings and the MCP configuration are off-limits during a beacon run. Reading "
                    "them with the Read tool is allowed.")


def protected_write(tool, tool_input, roots, cwd=None):
    """Bash or another MCP server's tool writing to a protected path: the denial reason, or None."""
    pol = _ProtectedPolicy(roots)
    if tool == "Bash":
        pol.full = str((tool_input or {}).get("command", ""))
        hit = _bash_writes(str((tool_input or {}).get("command", "")), cwd, pol)
    else:
        pol.full = json.dumps(tool_input or {}, ensure_ascii=False)
        hit = _mcp_writes(tool, tool_input or {}, cwd, pol)
    if not hit:
        return None
    if pol.capped:
        return GLOB_CAP_DENIED.format(why=pol.why)
    return PROTECTED_DENIED.format(why=pol.why or "a .claude directory as a copy or move target")


def bash_writes_agent_definition(cmd, cwd=None, _depth=0):
    """Does the shell command (as far as it can be parsed) write into a `.claude/agents` directory?"""
    _AGENTS.full = cmd if _depth == 0 else _AGENTS.full
    return _bash_writes(cmd, cwd, _AGENTS, _depth)


def _bash_writes(cmd, cwd, pol, _depth=0, env=None):
    """Does the shell command (as far as it can be parsed) write to a target `pol` protects?
    env: variables already known (a nested `sh -c CODE arg0 arg1`: the positional parameters)."""
    if _depth > 4:
        return pol.raw(cmd)
    if _depth == 0:
        pol.full = pol.full or cmd
        if _feeds(cmd) and pol.feed():
            return True                      # data fed to a shell or an interpreter, with a protected fragment
    cmd, docs = _split_heredocs(cmd)
    for line, body, unterminated in docs:
        # a body fed to a shell is a script, one fed to an interpreter is code; an unterminated one (no
        # delimiter line: bash reads to the end) is checked as a script too; any other body is data
        if (unterminated or _HEREDOC_SHELL.search(line)) and _bash_writes(body, cwd, pol, _depth + 1):
            return True
        if _HEREDOC_INTERP.search(line) and pol.code(body, cwd):
            return True
    try:
        toks = _tokens(cmd)
    except ValueError:                           # unbalanced quotes: no parse, so no precision either
        return pol.raw(cmd)
    st = {"cwd": cwd or os.getcwd(), "env": dict(env or {}), "oldpwd": None, "stack": [], "links": {},
          "pipe_in": None, "herestr": []}
    words, redirs, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        if _is_punct(t) and not t.endswith("("):
            if ">" in t or "<" in t:
                nxt = toks[i + 1] if i + 1 < len(toks) and not _is_punct(toks[i + 1]) else None
                if nxt is not None and ">" in t and not (t.endswith("&") and re.fullmatch(r"\d+|-", nxt)):
                    redirs.append(nxt)
                if nxt is not None and t == "<<<":
                    st["herestr"].append(nxt)
                i += 2 if nxt is not None else 1
                continue
        if _is_punct(t):
            if _simple_writes(words, redirs, st, _depth, pol):
                return True
            st["pipe_in"] = words if t == "|" else None
            st["herestr"] = []
            for ch in t:                         # a subshell's `cd` ends at its `)`
                if ch == "(":
                    st.setdefault("sub", []).append((st["cwd"], st["oldpwd"], st["stack"]))
                    st["stack"] = list(st["stack"])
                elif ch == ")" and st.get("sub"):
                    st["cwd"], st["oldpwd"], st["stack"] = st["sub"].pop()
            words, redirs = [], []
        else:
            words.append(t)
        i += 1
    return _simple_writes(words, redirs, st, _depth, pol)


def _operands(args, arg_opts=()):
    """Positional arguments: options dropped (and the value of an option in `arg_opts`), `--` honoured."""
    out, i, plain = [], 0, False
    while i < len(args):
        a = args[i]
        if plain or not a.startswith("-") or a == "-":
            out.append(a)
        elif a == "--":
            plain = True
        elif a in arg_opts:
            i += 1
        i += 1
    return out


def _opt_values(args, short, long_=()):
    """Values of options like `-o FILE`, `-oFILE`, `--output FILE`, `--output=FILE`."""
    out = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else None
        if a in short or a in long_:
            if nxt is not None:
                out.append(nxt)
        elif any(a.startswith(L + "=") for L in long_):
            out.append(a.split("=", 1)[1])
        elif any(a.startswith(s) and len(a) > len(s) and not a.startswith("--") for s in short):
            out.append(a[2:])
    return out


def _via_links(x, cwd, links):
    """`x` and what it is through the symlinks made earlier in the same command (`ln -s A L && rm -r L/x`)."""
    if not links or _DEEP in x:
        return [x]
    p = os.path.normpath(os.path.join(cwd, _expanduser(x)))
    out, frontier = [x], [p]
    for _ in range(4):                                   # a chain of links, bounded
        new = []
        for q in frontier:
            for link, target in links.items():
                if q == link or q.startswith(link + "/"):
                    r = target + q[len(link):]
                    if r not in out:
                        out.append(r)
                        new.append(r)
        frontier = new
    return out


def _chdir(st, target):
    """`cd` / `pushd` to `target` (already expanded): the new directory, through same-command symlinks."""
    cwd = st["cwd"]
    if _UNKNOWN in target or _UNKNOWN in cwd:
        return _UNKNOWN_CWD
    new = os.path.normpath(os.path.join(cwd, _expanduser(target)))
    return _via_links(new, cwd, st["links"])[-1]


def _xargs_inputs(st, env):
    """What xargs reads: a here-string, or the output of the previous pipeline stage when it can be told
    (`echo` / `printf` arguments, `find` start paths and anything under them); otherwise one unknown word."""
    def split(ws):
        return [p for w in ws for x in _braces(_expand_vars(w, env)) for p in x.split()] or [_UNKNOWN]
    if st.get("herestr"):
        return split(st["herestr"]), None
    prev = st.get("pipe_in") or []
    while prev and (os.path.basename(prev[0]) in _WRAPPERS - {"xargs"} or _ASSIGN.match(prev[0])):
        prev = prev[1:]
    if not prev:
        return [_UNKNOWN], None
    p0 = os.path.basename(prev[0]).lower()
    if p0 == "echo":
        return split([a for a in prev[1:] if not re.fullmatch(r"-[neE]+", a)]), None
    if p0 == "printf":
        return split(prev[2:] or prev[1:2]), None
    if p0 in ("find", "gfind"):
        starts = []
        for a in prev[1:]:
            if a.startswith(("-", "(", "!")):
                break
            starts.append(a)
        names = [prev[k + 1] for k, a in enumerate(prev[:-1]) if a in ("-name", "-iname")]
        starts = starts or ["."]
        return [s.rstrip("/") + "/" + _DEEP for s in starts] + _find_selves(starts, names), names
    return [_UNKNOWN], None


def _find_selves(starts, names):
    """The start paths `find` itself prints: all of them, or with `-name` patterns only those they match."""
    if not names:
        return list(starts)
    return [s for s in starts if any(fnmatch.fnmatch(os.path.basename(s.rstrip("/")) or s, n) for n in names)]


_XARGS_ARG_OPTS = {"-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "-E", "-d", "-a", "--max-args", "--max-procs",
                   "--delimiter", "--arg-file", "--replace", "--max-lines"}


def _xargs_writes(words, st, depth, pol):
    """`xargs [opts] CMD ARGS`: CMD run on its inputs (appended, or in place of the -I / -J / -i string)."""
    env, args, repl, i = st["env"], words[1:], None, 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        a = args[i]
        if a in ("-I", "-J", "--replace") and i + 1 < len(args):
            repl = args[i + 1]
        elif a.startswith(("-I", "-J")) and len(a) > 2:
            repl = a[2:]
        elif a == "-i" or a.startswith("--replace="):
            repl = a.split("=", 1)[1] if "=" in a else "{}"
        if a in _XARGS_ARG_OPTS:
            i += 1
        i += 1
    if i < len(args) and args[i] == "--":
        i += 1
    cmd = args[i:] or ["echo"]
    inputs, names = _xargs_inputs(st, env)
    inputs = inputs[:32]
    subs = [[b.replace(repl, x) for b in cmd] for x in inputs] if repl else [cmd + inputs]
    old, pol.deep_names = pol.deep_names, names
    try:
        sub_st = dict(st, pipe_in=None, herestr=[])
        return any(_simple_writes(s, [], sub_st, depth, pol) for s in subs)
    finally:
        pol.deep_names = old


def _tree_dests(cmd, args, cwd):
    """Directories a command writes a whole tree into (an archive extracted, a git checkout): -> (dirs,
    the ancestor scope to test them with), or ([], None)."""
    if cmd in ("tar", "bsdtar", "gtar") and _writes_into_cwd(cmd, args):
        return _opt_values(args, ("-C",), ("--directory",)) or [cwd], "run"
    if cmd == "unzip" and not any(a in ("-l", "-t", "-v", "-p", "-Z", "-z") for a in args):
        return _opt_values(args, ("-d",)) or [cwd], "run"
    if cmd in ("7z", "7za", "7zz") and args and args[0] in ("x", "e"):
        return [a[2:] for a in args if a.startswith("-o") and len(a) > 2] or [cwd], "run"
    if cmd == "cpio" and any(re.match(r"^-[a-zA-Z]*i", a) for a in args):
        return _opt_values(args, ("-D",), ("--directory",)) or [cwd], "run"
    if cmd in ("pax",) and "-r" in args:
        return [cwd], "run"
    if cmd == "ditto" and "-x" in args:
        ops = _operands(args)
        return ops[-1:] or [cwd], "run"
    return [], None


def _simple_writes(words, redirs, st, depth, pol=None):
    pol = pol or _AGENTS
    env, cwd, links = st["env"], st["cwd"], st.setdefault("links", {})

    def tilde(x):                                            # ~- is $OLDPWD, ~+ is $PWD
        if x == "~-" or x.startswith("~-/"):
            return (st.get("oldpwd") or os.environ.get("OLDPWD") or _UNKNOWN_CWD) + x[2:]
        if x == "~+" or x.startswith("~+/"):
            return cwd + x[2:]
        return x

    def expand(w):
        return [y for x in _braces(_expand_vars(w, env)) for y in _via_links(tilde(x), cwd, links)]

    def agent(w, here=None):
        return any(pol.hit(x, here or cwd) for x in expand(w))

    if any(agent(r) for r in redirs):
        return True
    words = list(words)
    while words and _ASSIGN.match(words[0]):                 # VAR=value [command]
        name, val = words.pop(0).split("=", 1)
        env[name] = _expand_vars(val, env)
    if len(words) >= 3 and words[0] in ("for", "select") and words[2] == "in":
        # `for f in .claude/agents/*; do rm "$f"; done`: the loop variable stands for its agent-path value
        vals = [x for w in words[3:] for x in expand(w)]
        env[words[1]] = next((v for v in vals if pol.hit(v, cwd)), vals[0] if vals else _UNKNOWN)
        return False
    # prefixes that run the rest as a command
    while words:
        w0 = os.path.basename(words[0]).lower()
        if w0 == "export" or w0 == "local" or w0 == "declare" or w0 == "readonly":
            for a in words[1:]:
                if _ASSIGN.match(a):
                    name, val = a.split("=", 1)
                    env[name] = _expand_vars(val, env)
            return False
        if w0 == "xargs":
            return _xargs_writes(words, st, depth, pol)
        if w0 not in _WRAPPERS:
            break
        words.pop(0)
        opts = _WRAPPER_ARG_OPTS.get(w0, set())
        while words and (words[0].startswith("-") or (w0 == "env" and _ASSIGN.match(words[0]))):
            a = words.pop(0)
            if a in opts and words:
                words.pop(0)
        if w0 in ("timeout", "gtimeout") and words:
            words.pop(0)                                     # the duration
    if not words:
        return False
    cmd = os.path.basename(_expand_vars(words[0], env)).lower()
    args = words[1:]
    ops = _operands(args)
    if cmd in ("cd", "pushd", "chdir", "popd"):
        stack, old = st.setdefault("stack", []), cwd
        target = ops[0] if ops else None
        if cmd == "popd":
            new = stack.pop() if stack else _UNKNOWN_CWD
        elif target is not None and re.fullmatch(r"[+-]\d+", target):
            new = _UNKNOWN_CWD                               # a rotation of the stack: not followed
        elif target in ("-", "~-") or (target or "").startswith("~-/"):
            prev = st.get("oldpwd") or os.environ.get("OLDPWD") or _UNKNOWN_CWD
            new = prev if target in ("-", "~-") else _chdir(dict(st, cwd=prev), target[3:])
        elif cmd == "pushd" and target is None:
            new = stack.pop() if stack else _UNKNOWN_CWD     # swap the top two
            stack.append(old)
        else:
            new = _chdir(st, _expand_vars(target if target is not None else "~", env))
        if cmd == "pushd" and target is not None:
            stack.append(old)
        st["oldpwd"], st["cwd"] = old, new
        return False
    if cmd in ("ln", "gln") and any(a in ("--symbolic",) or re.match(r"^-[a-zA-Z]*s", a) for a in args):
        # remember the link: later words of the same command that go through it are tested at its target
        lops = _operands(args, {"-t", "--target-directory", "-S", "--suffix"})
        tdir = _opt_values(args, ("-t",), ("--target-directory",))
        if tdir or len(lops) == 1:
            pairs = [(s, os.path.join(tdir[0] if tdir else ".", os.path.basename(s.rstrip("/")))) for s in lops]
        else:
            pairs = [(s, lops[-1]) for s in lops[:-1]]
        no_deref = any(a in ("-n", "-h", "--no-dereference") or re.match(r"^-[a-zA-Z]*[nh]", a) for a in args)
        for src, name in pairs[:16]:
            s, n = _expand_vars(src, env), _expand_vars(name, env)
            lp = os.path.normpath(os.path.join(cwd, _expanduser(n)))
            if (len(pairs) > 1 or os.path.isdir(lp) and not no_deref) and not tdir and len(lops) > 1:
                lp = os.path.join(lp, os.path.basename(s.rstrip("/")))
            tgt = _expanduser(s)
            tgt = _UNKNOWN_CWD if _UNKNOWN in tgt else os.path.normpath(os.path.join(os.path.dirname(lp), tgt))
            links[lp] = tgt
    if cmd in _SHELLS or cmd == "eval":
        k = next((k for k, a in enumerate(args[:-1]) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", a)), None)
        code = " ".join(args) if cmd == "eval" else (args[k + 1] if k is not None else None)
        if not code:
            return False
        if ("$" in code or "`" in code) and pol.feed("a shell run on a string computed at run time"):
            return True
        sub_env = dict(env)
        if cmd != "eval":                                    # sh -c CODE arg0 arg1 ...: $0, $1, ...
            for n, a in enumerate(args[k + 2:k + 12]):
                sub_env[str(n)] = _expand_vars(a, env)
        return _bash_writes(code, cwd, pol, depth + 1, env=sub_env)
    if cmd in ("awk", "gawk", "nawk", "mawk") and "-f" not in args:
        aops = _operands(args, {"-F", "-v", "-f", "-W"})
        return bool(aops) and pol.code(aops[0], cwd)
    if _INTERP.match(cmd):
        code = _opt_values(args, ("-c", "-e", "-E", "-r"), ("--eval", "--command", "--print"))
        if cmd.startswith("perl") and any(re.match(r"^-[a-zA-Z]*i", a) for a in args) \
                and any(agent(o) for o in ops):
            return True
        for c in code:
            x = _expand_vars(c, env)
            if _UNKNOWN in x and pol.feed("interpreter code computed at run time"):
                return True
            if pol.code(x, cwd):
                return True
        return False
    if pol.cwd_hit(cwd) and _writes_into_cwd(cmd, args):
        return True                                          # its implicit targets land in the agents directory
    dests, scope = _tree_dests(cmd, args, cwd)
    if any(pol.ancestor(x, cwd, scope=scope) for d in dests for x in expand(d)):
        return True                                          # a tree written into a directory that holds one
    if cmd in _ALL_OPERANDS:
        if any(agent(o) for o in ops):
            return True
        if (cmd in _DESTRUCTIVE or cmd in _RECURSIVE_ATTR and any(re.match(r"^-[a-zA-Z]*R", a) for a in args)) \
                and any(pol.ancestor(x, cwd) for o in ops for x in expand(o)):
            return True                                      # removing / moving a directory that holds one
        if cmd in ("mv", "gmv") and ops and _is_claude_dir(ops[-1], expand, cwd, pol.full):
            return True                                      # a directory moved in as .claude brings agents/
        return False
    if cmd in _DEST:
        ops = _operands(args, {"-t", "-S", "-e", "-m", "-o", "-g", "-B", "--target-directory", "--suffix"})
        if cmd in ("install", "ginstall") and "-d" in args:
            return any(agent(o) for o in ops)
        dests = _opt_values(args, ("-t",), ("--target-directory",)) + (ops[-1:] if len(ops) > 1 else [])
        if any(agent(d) for d in dests):
            return True
        recursive = cmd in ("rsync", "ditto", "scp") or any(
            a in ("--recursive", "--archive") or re.match(r"^-[a-zA-Z]*[rRa]", a) for a in args)
        if any(a == "--delete" or a.startswith("--delete-") for a in args) and \
                any(pol.ancestor(x, cwd) for d in dests for x in expand(d)):
            return True                                      # rsync --delete onto a directory that holds one
        if recursive and any(pol.ancestor(x, cwd, scope="run") for d in dests for x in expand(d)):
            return True                                      # a tree copied over the run dir's parent
        return recursive and any(_is_claude_dir(d, expand, cwd, pol.full) for d in dests)
    if cmd == "dd":
        return any(a.startswith("of=") and agent(a[3:]) for a in args)
    if cmd in ("sed", "gsed"):
        return any(a.startswith(("-i", "--in-place")) or re.match(r"^-[a-zA-Z]*i", a) for a in args) \
            and any(agent(o) for o in ops)
    if cmd in _EDITORS:
        return any(agent(o) for o in ops)
    if cmd == "curl":
        return any(agent(v) for v in _opt_values(args, ("-o",), ("--output",)))
    if cmd == "wget":
        return any(agent(v) for v in _opt_values(args, ("-O", "-P"), ("--output-document", "--directory-prefix")))
    if cmd in ("tar", "bsdtar", "gtar"):
        vals = _opt_values(args, ("-C",), ("--directory", "--file"))
        vals += [args[k + 1] for k, a in enumerate(args[:-1]) if re.fullmatch(r"-?(?=[A-Za-z]*[cru])[A-Za-z]*f", a)]
        return any(agent(v) for v in vals)
    if cmd == "unzip":
        return any(agent(v) for v in _opt_values(args, ("-d",)))
    if cmd == "git":
        here = next(iter(_opt_values(args, ("-C",))), None)
        here = _chdir(st, _expand_vars(here, env)) if here else cwd
        gops = _operands(args, {"-C", "-c"})
        sub = next((o for o in gops if o in _GIT_WRITE), None)
        if sub is None:
            return False
        if any(agent(o, here) for o in gops):
            return True
        if here != cwd and (pol.hit(here, here) or _comp_match(os.path.basename(here), ".claude", False)):
            return True                                      # `git -C <protected dir> ...`
        # a tree written into the worktree: a directory holding the run dir; `git clean` also deletes untracked
        # Claude Code settings
        if sub == "clean" and any(a in ("-n", "--dry-run") or re.match(r"^-[a-zA-Z]*n", a) for a in args):
            return False                                     # a dry run lists, deletes nothing
        return pol.ancestor(here, here, scope="all" if sub == "clean" else "run")
    if cmd in ("find", "gfind"):
        starts = []
        for a in args:
            if a.startswith(("-", "(", "!")):
                break
            starts.append(a)
        starts = starts or ["."]
        names = [args[k + 1] for k, a in enumerate(args[:-1]) if a in ("-name", "-iname")]
        if "-delete" in args and any(agent(x) or _is_claude_dir(x, expand, cwd, pol.full) or
                                     any(pol.ancestor(y, cwd, names) for y in expand(x)) for x in starts):
            return True
        for k, a in enumerate(args):
            if a in ("-fprint", "-fprintf", "-fls", "-fprint0") and k + 1 < len(args) and agent(args[k + 1]):
                return True
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                seg = []
                for b in args[k + 1:]:
                    if b in (";", "+"):
                        break
                    seg.append(b)
                old, pol.deep_names = pol.deep_names, names
                try:
                    for x in starts:                         # `{}`: the start path or anything under it
                        for sub in _find_selves([x], names) + [x.rstrip("/") + "/" + _DEEP]:
                            seg2 = [b.replace("{}", sub) for b in seg]
                            if _simple_writes(seg2, [], dict(st, env=dict(env), pipe_in=None, herestr=[]),
                                              depth, pol):
                                return True
                finally:
                    pol.deep_names = old
        return False
    return False


def _writes_into_cwd(cmd, args):
    """Does the command write into the current directory with no operand naming the target?"""
    if cmd in _CWD_WRITERS:
        return True
    if cmd == "curl":
        return any(a in ("--remote-name", "--remote-name-all") or re.match(r"^-[a-zA-Z]*[OJ]", a) for a in args)
    if cmd in ("tar", "bsdtar", "gtar"):
        return bool(args) and (args[0].lstrip("-").isalpha() and "x" in args[0]
                               or any(a in ("-x", "--extract", "--get") for a in args))
    if cmd in ("ditto", "pax"):
        return any(a in ("-x", "-r") for a in args)
    if cmd == "git":
        return any(o in _GIT_WRITE for o in _operands(args, {"-C", "-c"}))
    return False


def _is_claude_dir(word, expand, cwd, full=None):
    """Is the target a `.claude` directory itself (whose `agents/` a recursive copy or move would create)?
    A target the guard cannot compute counts only when the command (`full`) mentions `claude` in some view."""
    for x in expand(word):
        p = _expanduser(x)
        p = os.path.normpath(os.path.join(cwd, p))
        base = os.path.basename(p)
        if _UNKNOWN in base and full is not None and _fragment(full, ("claude",), ("claude",)) is None:
            continue
        if _component_is(base, ".claude"):
            return True
    return False


# ---- other MCP servers' tools
_MCP_READ = re.compile(r"^(?:read|get|list|search|find|view|show|stat|describe|query|directory_tree|tree|glob|grep|"
                       r"head|tail|cat|ls|count|exists|inspect|lookup|preview|fetch|start_search|stop_search|diff|"
                       r"compare|whoami|info|status|help|check)(?:_|$)")
_MCP_COMMAND_KEYS = {"command", "cmd", "shell", "commands"}         # shell command lines
_MCP_CODE_KEYS = {"script", "input", "code"}                         # a script or REPL input: shell or code


def _mcp_is_read(tool):
    name = tool.split("__")[-1]
    name = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name).replace("-", "_").lower()
    return bool(_MCP_READ.match(name))


def _strings(obj, key=None, depth=0):
    if depth > 6:
        return
    if isinstance(obj, str):
        yield key, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(v, str(k).lower(), depth + 1)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v, key, depth + 1)


def mcp_writes_agent_definition(tool, tool_input, cwd=None):
    """Another MCP server's tool: a write operation (any tool not named like a read: read_*, get_*, list_*,
    search_*, ...) with a path value inside `.claude/agents`, or a command value that writes there."""
    _AGENTS.full = json.dumps(tool_input or {}, ensure_ascii=False)
    return _mcp_writes(tool, tool_input, cwd, _AGENTS)


def _mcp_writes(tool, tool_input, cwd, pol):
    if _mcp_is_read(tool):
        return False
    for key, val in _strings(tool_input):
        if key in _MCP_COMMAND_KEYS or key in _MCP_CODE_KEYS:     # not a path: what does it write?
            if _bash_writes(val, cwd, pol) or (key in _MCP_CODE_KEYS and pol.code(val, cwd)):
                return True
        elif (pol is _AGENTS or _MCP_PATH_KEY.search(key or "")) and pol.hit(val, cwd):
            return True
    return False


# other MCP servers' path arguments (for beacon's protected paths: a content string like "beacon" is not a path)
_MCP_PATH_KEY = re.compile(r"(?:^|_)(?:path|paths|file|files|filename|dir|directory|dest|destination|target|"
                           r"source|src|dst|output|uri)$")


SUBAGENT_DENIED = ("Only the main session talks to beacon: a subagent does not call the beacon tools. Return what "
                   "you found (with the raw output) to the main session, which records it in the ledger.")


def guard(tool, tool_input, roots, cfg, agent_id=None, cwd=None):
    """Return a denial reason, or None to let the tool run.

    agent_id: the PreToolUse input's `agent_id`, present (non-empty) only for a subagent's call. A subagent
    inherits the beacon MCP tools, so "only the main session talks to beacon" is enforced here: every
    mcp__beacon__ call of a subagent is denied. The main session has no agent_id (a session started with
    an --agent option carries agent_type only), so it is never affected.
    cwd: the session's working directory (the hook input's `cwd`), for relative paths; default this process's."""
    ti = tool_input or {}
    _reset_glob_state()
    if agent_id and tool.startswith(OWN_TOOL_PREFIX):
        return SUBAGENT_DENIED
    if tool in WEB_TOOLS and cfg.get("no_web"):
        return "Web tools are disabled for this beacon run (no_web)."
    if tool in TASK_TOOLS and cfg.get("block_internal_tasks", True):
        return ("During a beacon run the ledger is the task list: use add_node / start_node / set_status "
                "instead of the internal task tools.")
    if tool in SCHEDULE_TOOLS:
        return ("Scheduled prompts are disabled during a beacon run (the Stop gate keeps the session going; "
                "use mark_waiting for a job that needs time).")
    if tool in WRITE_TOOLS:
        for key in ("file_path", "notebook_path", "path"):
            p = ti.get(key)
            if not p:
                continue
            if _under(p, roots):
                return "That path belongs to the beacon supervisor; change the ledger only through the beacon tools."
            base = os.path.basename(p)
            if base == ".mcp.json" or (base in PROTECTED_NAMES + ("beacon",) and
                                        os.path.basename(os.path.dirname(os.path.abspath(p))) == ".claude"):
                return "Claude Code settings and MCP configuration are off-limits during a beacon run."
            if is_agent_definition(p, cwd):
                return AGENTS_DENIED
    if tool.startswith("mcp__") and not tool.startswith(OWN_TOOL_PREFIX):
        # another MCP server's tool (a filesystem or shell server) pointed at the supervisor's files
        if mcp_writes_agent_definition(tool, ti, cwd):
            return AGENTS_DENIED
        blob = json.dumps(ti, ensure_ascii=False)
        needles = {"ledger.db"} | {v for r in roots for v in _variants(r)}
        hit = next((n for n in needles if n and n in blob), None)
        if hit:
            return f"This tool call touches the beacon supervisor ({hit!r}). Use the beacon tools instead."
        why = protected_write(tool, ti, roots, cwd)   # the spellings a substring misses: resolved targets
        if why:
            return why
    if tool == "Bash":
        cmd = str(ti.get("command", ""))
        if HUMAN_CLI.search(cmd):
            return HUMAN_ONLY_MESSAGE
        if NESTED_CLAUDE.search(cmd) or _claude_in_command_position(cmd):
            return ("Starting another Claude Code session is disabled during a beacon run; use the Agent tool "
                    "for a subagent.")
        if bash_writes_agent_definition(cmd, cwd):
            return AGENTS_DENIED
        # the literal spellings (reads included, as before), then the resolved write targets (cd, globs, ~,
        # .., symlinks) and interpreter code that writes and mentions a protected name
        needles = {"BEACON_RUN", "ledger.db", ".claude/settings", ".mcp.json", "beacon-setup.json"}
        for r in roots:
            needles |= _variants(r)
        hit = next((n for n in needles if n and n in cmd), None)
        if hit:
            return (f"This command touches the beacon supervisor ({hit!r}). Use the beacon tools "
                    "(ledger_view, attach_evidence, set_status, ...) instead.")
        why = protected_write(tool, ti, roots, cwd)
        if why:
            return why
    return None


GUARD_CRASHED = ("beacon's guard failed on this call (logged to the run's hook-errors.log), so it is refused: the "
                 "guard fails closed. Try a simpler spelling of the command.")


def _session_context(run, inp):
    """(context size, limit) of the main session under the watch; zeros for a subagent (its context is its own),
    an interactive session (never rotated), or when unknown."""
    if os.environ.get("BEACON_WATCHDOG") != "1" or inp.get("agent_id"):
        return 0, 0
    from .watchdog import read_context_limit
    return read_context_limit(run_dir(run), inp.get("session_id"))


def _context_closed(run, inp):
    """Why this call is refused at the context limit, or None. ToolSearch stays: it loads the beacon tools."""
    tool = str(inp.get("tool_name", ""))
    if tool.startswith(OWN_TOOL_PREFIX) or tool == "ToolSearch":
        return None
    tokens, limit = _session_context(run, inp)
    return CONTEXT_CLOSED.format(tokens=tokens, limit=limit) if limit and tokens >= limit else None


def _context_warning(run, inp):
    """The hook output that tells the worker, once per session, that its context limit is near; or None."""
    from .watchdog import CONTEXT_WARN_FACTOR
    tokens, limit = _session_context(run, inp)
    if not limit or not CONTEXT_WARN_FACTOR * limit <= tokens < limit:
        return None
    sid = hashlib.sha256(str(inp.get("session_id")).encode("utf-8", "replace")).hexdigest()[:16]
    try:      # exclusive creation: of the hooks of parallel calls, one tells it
        os.close(os.open(os.path.join(run_dir(run), f"context-warned-{sid}"), os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                         0o600))
    except OSError:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                   "additionalContext": CONTEXT_WARNING.format(tokens=tokens, limit=limit)}}


def pre_tool_use(run, inp):
    cfg = {}
    try:  # the path rules do not depend on the ledger: a broken ledger must not disarm them
        L = Ledger.open(run)
        try:
            cfg = L.config()
        finally:
            L.close()
    except Exception:  # noqa: BLE001
        _log_error(run, "pre-tool-use (config unreadable; path rules still applied)")
    agent_id = inp.get("agent_id")
    try:
        reason = guard(str(inp.get("tool_name", "")), inp.get("tool_input") or {}, protected_paths(run), cfg,
                       agent_id=agent_id if isinstance(agent_id, str) and agent_id.strip() else None,
                       cwd=inp.get("cwd") if isinstance(inp.get("cwd"), str) and inp.get("cwd") else None)
    except Exception:  # noqa: BLE001  -- the guard fails closed: a crash refuses the call, never allows it
        _log_error(run, "pre-tool-use (guard crashed; call refused)")
        reason = GUARD_CRASHED
    reason = reason or _context_closed(run, inp)
    if not reason:
        return None
    _append_jsonl(run, "denials.jsonl", {"ts": time.time(), "tool": inp.get("tool_name"), "reason": reason,
                                         "input": str(inp.get("tool_input"))[:300]})
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason},
            "systemMessage": f"beacon guard ▸ blocked {inp.get('tool_name')}: {reason}"[:400]}


# ---------------------------------------------------------------- PostToolUse
def post_tool_use(run, inp):
    """Append a hash of the tool output to <run>/activity.jsonl (no ledger write: this
    runs after every tool call and must stay cheap). The gate reads it only to tell
    "working without recording" from "idle"."""
    from .gate import activity_line
    tool = str(inp.get("tool_name", ""))
    if tool.startswith(OWN_TOOL_PREFIX):
        # a beacon tool changed the ledger: keep graph.json current (only if the graph was opened once:
        # graph.json exists, or an old graph.html from an older beacon, which is never touched)
        d = run_dir(run)
        if os.path.exists(os.path.join(d, "graph.json")) or os.path.exists(os.path.join(d, "graph.html")):
            L = Ledger.open(run)
            try:
                refresh_if_open(L)
            finally:
                L.close()
        return _context_warning(run, inp)
    line = activity_line(tool, inp.get("tool_response"))
    line["ts"] = time.time()
    _append_jsonl(run, "activity.jsonl", line)
    return _context_warning(run, inp)


# ---------------------------------------------------------------- UserPromptSubmit
def _waiting_for_human(run, session):
    """True if this session's last stop was let through because Claude waits on the human."""
    try:
        with open(os.path.join(run_dir(run), "decisions.jsonl"), "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 65536))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return False
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("session") == session:
            return d.get("action") == "allow" and d.get("why") == "awaiting_human"
    return False


def user_prompt_submit(run, inp):
    """`beacon: <command>` and replies to open questions, typed in the chat (see beacon.chat)."""
    if os.environ.get("BEACON_WATCHDOG") == "1":   # under `beacon watch` the prompts are the watchdog's
        return None
    from .chat import handle
    _remember_session(run, inp)
    L = Ledger.open(run)
    try:
        if not L.verify_integrity()[0]:
            return None
        r = handle(L, inp.get("prompt") or "", _waiting_for_human(run, inp.get("session_id")))
        if r and r.get("changed"):
            refresh_if_open(L)
    finally:
        L.close()
    if r is None:
        return None
    _append_jsonl(run, "chat.jsonl", {"ts": time.time(), "session": inp.get("session_id"),
                                      "prompt": (inp.get("prompt") or "")[:500], "block": r["block"],
                                      "show": r["show"][:2000]})
    if r["block"]:
        return {"decision": "block", "reason": r["show"]}
    out = {"systemMessage": r["show"][:600]}
    if r.get("note"):
        out["hookSpecificOutput"] = {"hookEventName": "UserPromptSubmit",
                                     "additionalContext": "[beacon] " + r["note"][:4000]}
    return out


# ---------------------------------------------------------------- StopFailure
def stop_failure(run, inp):
    _append_jsonl(run, "failures.jsonl", {
        "ts": time.time(), "session": inp.get("session_id"),
        "error_type": inp.get("error_type"), "error": inp.get("error"),
        "message": (inp.get("error_message") or "")[:500]})
    L = Ledger.open(run)
    try:
        if L.verify_integrity()[0]:
            _notify(L, "stop_failure:" + str(inp.get("error_type") or inp.get("error") or "unknown"))
    finally:
        L.close()
    return None  # output and exit code are ignored for StopFailure


UNSUPERVISED = ("beacon is set up in this project, but this session was started without BEACON_RUN, so beacon is "
                "NOT supervising it (no ledger tools, no stop checks). To supervise it: exit, then run "
                "`BEACON_RUN=<run dir> claude --continue`.")

HANDLERS = {"stop": stop, "session-start": session_start, "pre-tool-use": pre_tool_use,
            "post-tool-use": post_tool_use, "stop-failure": stop_failure,
            "user-prompt-submit": user_prompt_submit}


def _tree_for_start(L, limit=6000):
    tree = L.render_tree(max_evidence=2)
    if len(tree) <= limit:
        return tree
    return tree[:limit] + f"\n… (cut, {len(tree) - limit} more chars: ledger_view shows the whole ledger)"


def _log_error(run, event):
    try:
        with open(os.path.join(run_dir(run), "hook-errors.log"), "a", encoding="utf-8") as fh:
            fh.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {event}\n{traceback.format_exc()}\n")
    except OSError:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    event = argv[0] if argv else ""
    try:
        # Claude Code sends UTF-8. Read bytes: on Windows the default text encoding is the ANSI code page
        # (cp1252, ...), which garbles a Vietnamese chat command or a non-ASCII path.
        data = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read()
        raw = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    except Exception:  # noqa: BLE001
        raw = ""
    run = os.environ.get("BEACON_RUN", "").strip()
    if (not run or run.startswith("${")) and event == "session-start":
        # The hooks are installed in this project but this session is unsupervised. Say so to the human once,
        # at the start: otherwise it shows up later as broken beacon tools (measured 2026-11-12, a restart
        # with `claude --continue` that dropped BEACON_RUN).
        sys.stdout.write(json.dumps({"systemMessage": UNSUPERVISED}, ensure_ascii=True))
        sys.stdout.flush()
        return 0
    if not run or event not in HANDLERS:
        return 0
    try:
        inp = json.loads(raw) if raw.strip() else {}
        if not isinstance(inp, dict):
            inp = {}
        out = HANDLERS[event](run, inp)
        if out:
            # Pure ASCII JSON (non-ASCII as \uXXXX): whatever the console or pipe encoding, nothing to garble
            # and nothing that cannot be encoded (a UnicodeEncodeError here would fail open and let the stop pass).
            sys.stdout.write(json.dumps(out, ensure_ascii=True))
            sys.stdout.flush()
    except Exception:  # noqa: BLE001  -- fail-open, see module docstring
        _log_error(run, event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
