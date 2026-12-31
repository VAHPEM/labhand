# -*- coding: utf-8 -*-
"""beacon.watchdog — keep an unattended run alive.

The Stop gate can only act while Claude Code is running. When a turn ends on a
rate limit or an overloaded API, Claude Code fires StopFailure (whose output is
ignored) and the session is over. The watchdog sits outside Claude Code:

    while the ledger has open problems and the budgets allow:
        run the worker headless (claude -p ... --output-format stream-json)
        rate limit / overloaded / server error  -> wait (until the announced reset,
                                                   else exponential backoff), then
                                                   resume the same session
        auth / billing / bad config             -> stop: a human has to fix it
        the gate allowed the stop for a reason   -> stop and report (no open problems,
          only a human can move on (awaiting_human, budgets, lighthouse dry,
          possible refusal, integrity)
        the gate asked to rotate                 -> fresh session from the ledger
          (rotate_every forced continuations,      (long contexts degrade, and every turn
          or the context reached                   re-reads the whole context: cost)
          max_session_context_tokens)
        the context is about to pass 1.1x that   -> the watch ends the session (SIGINT
                                                   first) and starts a fresh one

It uses the Claude Code CLI as a subprocess, the same engine the Agent SDK
drives, so beacon stays dependency-free and the gate, lighthouse and guards run
unchanged as the project's hooks. Never with --bare: bare mode skips the
project's hooks and .mcp.json, i.e. the whole supervisor.

Auth: the CLI uses whatever Claude Code is logged in with; ANTHROPIC_API_KEY in
the environment takes precedence. For long unattended automation an API key is
the clean path (see beacon/README.md).
"""
import datetime
import json
import os
import re
import signal
import subprocess
import threading
import time
import zoneinfo
from dataclasses import asdict, dataclass, field

from .ledger import Ledger

FRESH_PROMPT = ("A beacon run supervises this session. Call ledger_view, then work the node the ledger "
                "names next. Record evidence and close nodes through the beacon tools.")
ROTATED_PROMPT = ("A beacon run supervises this session. It is a fresh session after a context rotation: the previous "
                  "one grew too long and ended at a checkpoint. Call ledger_view, then continue from the ledger "
                  "(open problems, evidence, notes) with the node it names next.")
RESUME_PROMPT = ("The previous turn was cut off by an API error. Call ledger_view, then carry on with the "
                 "node you were working on.")

ROTATE_WHYS = ("rotate", "context_rotate")   # gate decisions that end a session for a fresh one, not the run
# How a session ends near max_session_context_tokens (README "Context rotation"; the numbers were measured there):
# from CONTEXT_WARN_FACTOR on the worker is told once to record its progress; from the limit on only beacon's tools
# run, so it records and stops, and the gate rotates it; if the tool results just handed over would take the next
# turn past CONTEXT_CEILING_FACTOR, the watch ends the session before that turn.
CONTEXT_WARN_FACTOR = 0.8
CONTEXT_CEILING_FACTOR = 1.1
CONTEXT_MIN_ROOM = 0.25         # of the limit: what a fresh session gets when it already starts near the limit
CEILING_IDLE_S = 10.0           # past the ceiling with no tool running: the time its Stop gets before the cut
BYTES_PER_TOKEN = 2.25          # of tool results, to project the next turn's context
IMAGE_TOKENS = 1600
CONTEXT_FILE = "context.json"   # in the run dir: the running session's context size and limit, read by the hooks

FATAL = {"auth", "billing", "config", "disk"}
RESUMABLE = {"rate_limit", "overloaded", "server_error", "timeout", "terminated"}
TRANSIENT = RESUMABLE | {"max_turns", "crash", "unfinished"}
# Measured on Claude Code 2.1.322: when it cannot read the organization's settings at startup
# it turns the user's hooks off for the session ("Hooks not running: ...") and denies every
# tool call a PreToolUse hook would have checked. The supervisor is then absent: say so.
_HOOKS_OFF = re.compile(r"hooks? (you set up )?aren't running|Hooks not running", re.I)


def hooks_disabled(notices):
    return next((n for n in notices or [] if _HOOKS_OFF.search(n)), None)


# A usage limit whose reset is further away than this ends the run (why "usage_limit") instead of sleeping
# for days; so does a limit without an announced reset that has lasted this long.
USAGE_LIMIT_MAX_WAIT_S = 6 * 3600.0
# Long waits sleep in chunks and re-read the clock: a Mac asleep during the wait does not stretch it.
WAIT_CHUNK_S = 300.0

GATE_FINAL = {"no_open_problems", "awaiting_human", "hard_budget", "soft_budget", "lighthouse_dry",
              "lighthouse_exhausted", "possible_refusal", "integrity", "stalled", "budget_exhausted"}
# The CLI stopped a session at its --max-budget-usd. Not transient (a retry would stop at once again), not
# fatal: a clean session end; in experiment mode the next loop top ends the run on the budget.
# Measured 2026-11-30 (CLI print mode, --max-budget-usd 0.01): subtype error_max_budget_usd, is_error true,
# result null (no text at all), exit code 1. Matched on the subtype alone.
MAX_BUDGET_SUBTYPE = "error_max_budget_usd"

# system/api_retry `error` categories -> our kinds
_API_CATEGORY = {
    "rate_limit": "rate_limit", "overloaded": "overloaded", "server_error": "server_error",
    "unknown": "server_error", "max_output_tokens": "server_error",
    "authentication_failed": "auth", "oauth_org_not_allowed": "auth", "account_on_hold": "auth",
    "cloud_credential_error": "auth", "billing_error": "billing",
    "invalid_request": "config", "model_not_found": "config",
}
_TEXT_KIND = [
    # Claude Code >= 2.1.314/317 prints these and exits 1 (it used to exit 0 silently): retrying cannot help
    (re.compile(r"no space left|disk (is )?full|ENOSPC|EDQUOT|quota exceeded", re.I), "disk"),
    (re.compile(r"unknown option|error: option|invalid (value|choice) for|unrecognized argument|failed to parse "
                r"(settings|config|\.mcp\.json)|could not start|bubblewrap is required", re.I), "config"),
    # "You've hit your 5-hour limit · resets 12pm (Asia/Saigon)" (Claude Code, measured 2026-11-16)
    (re.compile(r"rate.?limit|usage limit|limit reached|\b429\b|hit (?:your|the) [\w\s-]{0,30}?limit", re.I),
     "rate_limit"),
    (re.compile(r"overloaded|\b529\b", re.I), "overloaded"),
    (re.compile(r"credit balance|billing", re.I), "billing"),
    (re.compile(r"invalid api key|authenticat|unauthori[sz]ed|\b401\b|\b403\b|/login|oauth|auth login|"
                r"setup-token|credentials? (have |has )?expired", re.I), "auth"),
    (re.compile(r"\b5\d\d\b|server error|internal error|connection (reset|error|refused)", re.I), "server_error"),
]


@dataclass
class SessionResult:
    session_id: str = ""
    exit_code: int = 0
    is_error: bool = False
    error_kind: str = ""          # "" = clean end
    subtype: str = ""
    cost_usd: float = 0.0
    num_turns: int = 0
    text: str = ""
    reset_at: float = 0.0         # epoch seconds of an announced rate-limit reset, 0 if none
    reset_text: str = ""          # the reset as the message wrote it ("resets 12pm (Asia/Saigon)"), "" if none
    api_retries: int = 0
    notices: list = field(default_factory=list)   # system/informational messages from Claude Code
    credential_expires_at: float = 0.0            # epoch seconds, 0 if Claude Code did not say
    context_tokens: int = 0       # the session's context at its latest assistant message (see context_tokens())
    context_ceiling: bool = False  # the runner ended it at CONTEXT_CEILING_FACTOR x max_session_context_tokens
    context_projected: int = 0    # ... the context its next turn would have had
    unread: str = ""              # ... the tool calls whose results no turn read
    tokens: int = 0               # the result line's usage: input + output + cache creation + cache read tokens


def result_tokens(usage):
    """All four usage fields of a result line (input, output, cache creation, cache read). 0 if none."""
    if not isinstance(usage, dict):
        return 0
    n = 0
    for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
        try:
            n += max(0, int(usage.get(k) or 0))
        except (TypeError, ValueError):
            pass
    return n


def context_tokens(usage):
    """A session's context size from one assistant message's usage: everything the API read for that turn
    (input_tokens + cache_read_input_tokens + cache_creation_input_tokens). 0 if there is no usage."""
    if not isinstance(usage, dict):
        return 0
    n = 0
    for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        try:
            n += max(0, int(usage.get(k) or 0))
        except (TypeError, ValueError):
            pass
    return n


def write_context(run_dir, session_id, tokens, now=None, limit=0, ended=None):
    """Record the running session's context size and limit for the hooks (atomic replace; errors ignored).
    ended: set when the runner cuts the session, so that a watch that dies before it records the rotation leaves
    a trace of it (_unrecorded_rotation)."""
    path = os.path.join(run_dir, CONTEXT_FILE)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"session": session_id, "tokens": int(tokens), "ts": now or time.time(), "limit": int(limit),
                       **({"ended": ended} if ended else {})}, fh)
        os.replace(tmp, path)
    except OSError:
        pass


def _context_file(run_dir):
    try:
        with open(os.path.join(run_dir, CONTEXT_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def read_context_limit(run_dir, session_id):
    """(context size, limit) the watch last wrote for `session_id`; zeros if unknown (no watch, another session)."""
    d = _context_file(run_dir)
    if not session_id or d.get("session") != session_id:
        return 0, 0
    try:
        return max(0, int(d.get("tokens") or 0)), max(0, int(d.get("limit") or 0))
    except (TypeError, ValueError):
        return 0, 0


def read_context(run_dir, session_id):
    """The context size the watch last saw for `session_id`, 0 if unknown (no watch, another session)."""
    return read_context_limit(run_dir, session_id)[0]


# A rate limit makes the watch wait until the announced reset plus this margin.
RATE_LIMIT_MARGIN_S = 60.0
# A time-of-day reset that passed less than this long ago is taken as just passed (clock skew between this
# Mac and the API), not as the same time tomorrow: the watch then retries after a short backoff.
RESET_SKEW_S = 600.0
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"), 1)}
_RESET_HEAD = r"reset\w*\s+(?:at\s+|on\s+)?"
_RESET_DATE = (r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+"
               r"(?:at\s+)?)?")
_RESET_TZ = r"(?:\s*\(\s*([A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)*)\s*\))?"
_RESET_12H = re.compile(_RESET_HEAD + _RESET_DATE + r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b" + _RESET_TZ, re.I)
_RESET_24H = re.compile(_RESET_HEAD + _RESET_DATE + r"(\d{1,2}):(\d{2})\b()(?!\s*[ap]m)" + _RESET_TZ, re.I)
_RESET_IN = re.compile(r"reset\w*\s+in\s+(?:(\d+)\s*h\w*)?\s*(?:(\d+)\s*m\w*)?", re.I)


def _zone(name):
    if not name:
        return None
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return None             # not an IANA name: the Mac's own time zone


def _wall(tz, day, hour, minute):
    """Epoch seconds of the wall-clock time `day` hour:minute in `tz` (None = this Mac's zone). DST: a time in
    the spring-forward gap or the autumn overlap resolves with fold=0 (the earlier offset)."""
    return datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).timestamp()


def reset_info(text, now=None):
    """-> (epoch seconds, the reset text as written) for the reset a limit message announces, else (0.0, "").

    Understands 'resets in 2h 15m', 'resets 3am', 'reset at 15:30', 'resets 12pm (Asia/Saigon)',
    'resets 3:30am (Europe/Paris)', 'resets Nov 18, 9am (Europe/Paris)'. A time zone in parentheses is used
    when it is an IANA name, else this Mac's zone. Without a date it is the next such time in that zone
    (a time that passed less than RESET_SKEW_S ago counts as just passed and is returned as it is); with a
    date, this year's or, once that has passed, next year's."""
    now = time.time() if now is None else now
    t = text or ""
    m = _RESET_IN.search(t)
    if m and (m.group(1) or m.group(2)):
        return now + 3600 * int(m.group(1) or 0) + 60 * int(m.group(2) or 0), m.group(0).strip()
    m = _RESET_12H.search(t) or _RESET_24H.search(t)
    if not m:
        return 0.0, ""
    mon, mday, hour, minute, ampm, tzname = m.groups()
    hour, minute, ampm = int(hour), int(minute or 0), (ampm or "").lower()
    if ampm:
        if not 1 <= hour <= 12:
            return 0.0, ""
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    if hour > 23 or minute > 59:
        return 0.0, ""
    tz = _zone(tzname)
    today = datetime.datetime.fromtimestamp(now, tz).date()
    try:
        if mon:
            target = _wall(tz, today.replace(month=_MONTHS[mon.lower()[:3]], day=int(mday)), hour, minute)
            if target <= now - RESET_SKEW_S:
                target = _wall(tz, today.replace(year=today.year + 1, month=_MONTHS[mon.lower()[:3]],
                                                 day=int(mday)), hour, minute)
        else:
            target = _wall(tz, today, hour, minute)
            if target <= now - RESET_SKEW_S:
                target = _wall(tz, today + datetime.timedelta(days=1), hour, minute)
    except ValueError:                    # Feb 30, Feb 29 in a common year
        return 0.0, ""
    return target, m.group(0).strip()


def parse_reset(text, now=None):
    """Best effort: the announced reset as epoch seconds, 0.0 if none (see reset_info)."""
    return reset_info(text, now)[0]


def _epoch(value):
    """credential_expires_at as epoch seconds (number, numeric string or ISO-8601), else 0."""
    if value in (None, ""):
        return 0.0
    try:
        v = float(value)
        return v / 1000.0 if v > 1e12 else v       # milliseconds or seconds
    except (TypeError, ValueError):
        pass
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _result_api_kind(result):
    """The error kind a result event states itself (Claude Code >= 2.1.3xx: api_error_status / api_error_type /
    api_error, measured 2026-11-16 on a usage-limit session), else ""."""
    try:
        status = int(result.get("api_error_status") or 0)
    except (TypeError, ValueError):
        status = 0
    typ = str(result.get("api_error_type") or "")
    err = str(result.get("api_error") or "")
    if status == 429 or typ == "rate_limit_error" or err in ("usage_limit_reached", "rate_limit"):
        return "rate_limit"
    if status == 529 or typ == "overloaded_error":
        return "overloaded"
    if status == 401 or typ == "authentication_error":
        return "auth"
    if typ == "billing_error":
        return "billing"
    if status >= 500:
        return "server_error"
    return ""


def classify_end(result, retry_errors, exit_code, stderr_tail="", timed_out=False, now=None, stream_errors=()):
    """Turn what a session left behind into a SessionResult.error_kind. stream_errors: the `error` field of
    the stream's API-error messages ("rate_limit", ...), oldest first."""
    if timed_out:
        return "timeout"
    text = ((result or {}).get("result") or "") + "\n" + (stderr_tail or "")
    if result is not None and not result.get("is_error") and exit_code == 0:
        return ""
    if result is not None and result.get("subtype") == "error_max_turns":
        return "max_turns"
    if result is not None and result.get("subtype") == MAX_BUDGET_SUBTYPE:
        return "max_budget"
    if result is None and exit_code in (143, -15, 130, -2):
        return "terminated"
    stated = _result_api_kind(result) if result is not None else ""
    if stated:
        return stated
    if stream_errors:
        return _API_CATEGORY.get(stream_errors[-1], "server_error")
    if retry_errors:
        return _API_CATEGORY.get(retry_errors[-1], "server_error")
    for rx, kind in _TEXT_KIND:
        if rx.search(text):
            return kind
    if result is not None and exit_code == 0:
        return "unfinished"       # is_error without a recognisable cause
    return "crash"


def backoff(kind, attempt, reset_at=0.0, now=None):
    now = time.time() if now is None else now
    attempt = max(1, attempt)
    if kind == "rate_limit":
        if reset_at and reset_at > now:
            return reset_at - now + RATE_LIMIT_MARGIN_S     # a minute of slack after the announced reset
        return min(3600.0, 300.0 * 2 ** (attempt - 1))
    if kind in ("overloaded", "server_error"):
        return min(900.0, 30.0 * 2 ** (attempt - 1))
    return min(600.0, 15.0 * 2 ** (attempt - 1))


class CliRunner:
    """One headless Claude Code session per run() call."""

    # After the Stop gate lets a headless session stop, Claude Code should exit at once. A background task keeps
    # it alive and wakes it with each "<task-notification>" (measured 2026-11-13: after soft_budget at 12:29 a
    # `find /` the worker had started kept the session running turns until 12:59). That is not a time limit on
    # the work: the gate already ended it. After this grace the session is stopped.
    END_GRACE_S = 120
    POLL_S = 2.0
    CUT_POLL_S = 0.2         # a cut must come before the next turn's answer, so it does not wait for POLL_S

    def __init__(self, cwd, run, claude="claude", permission_mode=None, no_prompts=False, model=None,
                 max_budget_usd=None, timeout_s=None, extra_args=(), beacon_env=True, end_grace_s=None):
        self.end_grace_s = self.END_GRACE_S if end_grace_s is None else float(end_grace_s)
        self.cwd, self.run_dir, self.claude, self.beacon_env = cwd, run, claude, beacon_env
        self.permission_mode, self.no_prompts, self.model = permission_mode, no_prompts, model
        self.max_budget_usd, self.timeout_s, self.extra_args = max_budget_usd, timeout_s, list(extra_args)
        self.proc = None
        self.counter = 0
        self.found = None        # the running (or last) session's stream state, for partial_result()
        self.context_limit = 0   # max_session_context_tokens; the watch sets it before each session (0 = off)
        self._context_lock = threading.Lock()    # the stream's reader and _wait both write CONTEXT_FILE

    def command(self, prompt, resume=None):
        cmd = [self.claude, "-p", prompt, "--output-format", "stream-json", "--verbose"]
        if resume:
            cmd += ["--resume", resume]
        if self.permission_mode:
            cmd += ["--permission-mode", self.permission_mode]
        if self.no_prompts:
            cmd += ["--permission-prompts", "none"]
        if self.model:
            cmd += ["--model", self.model]
        if self.max_budget_usd:
            cmd += ["--max-budget-usd", str(self.max_budget_usd)]
        return cmd + self.extra_args

    def run(self, prompt, resume=None):
        self.counter += 1
        logdir = os.path.join(self.run_dir, "sessions")
        os.makedirs(logdir, mode=0o700, exist_ok=True)
        stem = os.path.join(logdir, f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{self.counter:03d}")
        env = dict(os.environ)
        if self.beacon_env:
            env.update(BEACON_RUN=self.run_dir, BEACON_WATCHDOG="1")
        else:  # an unsupervised (baseline) session must not inherit a run from our environment
            env.pop("BEACON_RUN", None)
            env.pop("BEACON_WATCHDOG", None)
        found = self.found = _new_found()
        found["limit"] = int(self.context_limit or 0)

        def reader(stream, log):
            seen, limit = 0, found["limit"]
            for line in stream:
                log.write(line)
                log.flush()
                _absorb(found, line)
                if found["context_tokens"] != seen and found["session_id"]:
                    if not seen and limit > 0 and not resume:
                        # A limit near a fresh session's start would close its tools at once, session after
                        # session: it always gets some room to work.
                        limit = max(limit, int(found["context_tokens"] + CONTEXT_MIN_ROOM * limit))
                        found["limit"] = limit
                    seen = found["context_tokens"]
                    with self._context_lock:         # a turn may still come after the cut: `ended` must stay
                        write_context(self.run_dir, found["session_id"], seen, limit=limit, ended=found["ended"])
                if limit > 0 and not found["cut"] and found["results"] and not found["open_tools"]:
                    n = projected_context(found)
                    if n >= CONTEXT_CEILING_FACTOR * limit:
                        found["cut"] = n

        timed_out = False
        with open(stem + ".jsonl", "w", encoding="utf-8") as log, \
                open(stem + ".stderr", "w", encoding="utf-8") as err:
            # the prompt is not echoed in the stream; keep it so `beacon transcript` shows what was sent
            log.write(json.dumps({"type": "user", "beacon": "prompt", "resume": resume,
                                  "message": {"role": "user", "content": prompt}}, ensure_ascii=False) + "\n")
            log.flush()
            self.proc = subprocess.Popen(self.command(prompt, resume), cwd=self.cwd, env=env,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                         text=True, encoding="utf-8", errors="replace",
                                         start_new_session=True, **_default_signals_kw())
            t = threading.Thread(target=reader, args=(self.proc.stdout, log), daemon=True)
            t.start()
            timed_out, gate_ended, ceiling = self._wait(found)
            t.join(10)
            code = self.proc.returncode
            self.proc = None
        try:
            with open(stem + ".stderr", encoding="utf-8", errors="replace") as fh:
                stderr_tail = fh.read()[-2000:]
        except OSError:
            stderr_tail = ""
        return _session_result(found, code, stderr_tail, timed_out, gate_ended, self.end_grace_s,
                               context_ceiling=ceiling)

    def partial_result(self):
        """What the current (or last) session's stream showed so far, as a SessionResult (a session cut off by
        stopping the watch: its result line, if written, carries the cost and usage); None before any run."""
        if self.found is None:
            return None
        return _session_result(self.found, -1)

    def _wait(self, found):
        """Wait for the session; -> (timed_out, gate_ended, context_ceiling). Stops it on timeout_s (if set),
        END_GRACE_S after the gate's latest "allow" for this session if it has not exited by then, or at the
        context ceiling (_past_ceiling)."""
        deadline = None if self.timeout_s is None else time.monotonic() + float(self.timeout_s)
        path = os.path.join(self.run_dir, "decisions.jsonl")
        try:
            offset = os.path.getsize(path)
        except OSError:
            offset = 0
        allowed_at = None
        while True:
            poll_end = time.monotonic() + self.POLL_S
            while time.monotonic() < poll_end and not found["cut"]:
                try:
                    self.proc.wait(timeout=min(self.CUT_POLL_S, self.POLL_S))
                    return False, False, False
                except subprocess.TimeoutExpired:
                    pass
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                self.stop()
                return True, False, False
            if self._past_ceiling(found, now):
                with self._context_lock:
                    found["ended"] = {"projected": found["cut"] or found["context_tokens"], "unread": _unread(found)}
                    write_context(self.run_dir, found["session_id"], found["context_tokens"], limit=found["limit"],
                                  ended=found["ended"])
                self.stop()
                return False, False, True
            offset, allowed = _new_allow(path, offset, found.get("session_id") or "")
            if allowed:
                allowed_at = now                    # the latest allow counts: each wake-up gets the full grace
            if allowed_at is not None and now - allowed_at >= self.end_grace_s:
                self.stop()
                return False, True, False

    def _past_ceiling(self, found, now):
        """The session must end now: the results it just got take its next turn past the ceiling (the reader set
        found["cut"]), or it is past the ceiling, runs no tool and did not reach a Stop for CEILING_IDLE_S.
        While a tool runs the context does not grow, so the tool is left to finish."""
        if found["cut"]:
            return True
        limit = found["limit"]                       # the raised one for a fresh session that started near it
        return (limit > 0 and found["context_tokens"] >= CONTEXT_CEILING_FACTOR * limit and not found["open_tools"]
                and not found["results"] and found["result"] is None and now - found["seen_at"] >= CEILING_IDLE_S)

    def stop(self):
        """SIGINT first (Claude Code ends the turn cleanly), then SIGTERM, then SIGKILL."""
        p = self.proc
        if p is None or p.poll() is not None:
            return
        for sig, wait in ((signal.SIGINT, 30), (signal.SIGTERM, 30)):
            try:
                os.killpg(p.pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    p.send_signal(sig)
                except OSError:
                    return
            try:
                p.wait(timeout=wait)
                return
            except subprocess.TimeoutExpired:
                continue
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            p.kill()
        p.wait()


def _restore_default_signals():
    """preexec_fn of a child that stop() ends with SIGINT, then SIGTERM: both at their default disposition.
    A beacon started as a background job of a non-interactive shell (`nohup beacon ... &`) inherits SIGINT
    ignored, and an ignored disposition survives fork and exec: the child (Python keeps an inherited ignore)
    then ignores the graceful SIGINT and the session ends a full stop() step late (measured: 32 s for a 2 s
    test). Runs in the forked child before exec: only async-signal-safe calls (signal() resets one slot)."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_DFL)


def _default_signals_kw():
    """Popen keyword arguments that start a child stop() signals with SIGINT / SIGTERM at their defaults
    (POSIX only: Windows has no preexec_fn and no inherited SIG_IGN; stop() falls back to send_signal there)."""
    return {"preexec_fn": _restore_default_signals} if os.name == "posix" else {}


def _new_found():
    return {"session_id": "", "result": None, "retries": [], "notices": [], "expires": None, "errors": [],
            "resets_at": 0.0, "context_tokens": 0,
            # the main session's latest turn: its message id, output tokens and bytes, its tool calls (id -> what)
            # and those still running, the results that came back since, and when its latest event came
            "turn": None, "out_tokens": 0, "out_bytes": 0, "calls": {}, "open_tools": set(), "results": 0,
            "in_bytes": 0, "images": 0, "seen_at": 0.0, "cut": 0, "ended": {}, "limit": 0}


def _size(content):
    """(UTF-8 bytes, images) of a message's or tool result's content, as far as the model reads it."""
    if isinstance(content, str):
        return len(content.encode("utf-8", "replace")), 0
    n = images = 0
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") in ("image", "document"):
            images += 1                              # base64 data: its length says nothing about its tokens
        elif b.get("type") == "tool_result":
            m, i = _size(b.get("content"))
            n, images = n + m, images + i
        elif b.get("type") == "tool_use":
            n += len(json.dumps(b.get("input"), ensure_ascii=False, default=str).encode("utf-8", "replace"))
        else:
            n += len(str(b.get("text") or b.get("thinking") or "").encode("utf-8", "replace"))
    return n, images


def _absorb_turn(found, typ, message):
    """Follow what the main session's next turn will read: its latest message, and the results since."""
    content = message.get("content")
    blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    n, images = _size(content)
    found["seen_at"] = time.monotonic()
    if typ == "user":
        found["in_bytes"] += n
        found["images"] += images
        for b in blocks:
            if b.get("type") == "tool_result":
                found["open_tools"].discard(b.get("tool_use_id"))
                found["results"] += 1
        return
    if message.get("id") is None or message["id"] != found["turn"]:     # one message can span several lines
        found.update(turn=message.get("id"), results=0, in_bytes=0, images=0, out_tokens=0, out_bytes=0, calls={},
                     open_tools=set())
    found["out_bytes"] += n
    usage = message.get("usage")
    try:
        found["out_tokens"] = max(found["out_tokens"], int((usage or {}).get("output_tokens") or 0))
    except (AttributeError, TypeError, ValueError):
        pass
    for b in blocks:
        if b.get("type") == "tool_use":
            found["calls"][b.get("id")] = f"{b.get('name')} {json.dumps(b.get('input'), ensure_ascii=False)}"[:160]
            found["open_tools"].add(b.get("id"))


def projected_context(found):
    """The context of the session's next turn: the latest one's, its output, and the results that came since."""
    out = max(found["out_tokens"], found["out_bytes"] / BYTES_PER_TOKEN)
    return int(found["context_tokens"] + out + found["in_bytes"] / BYTES_PER_TOKEN + IMAGE_TOKENS * found["images"])


def _encodable(text):
    """A tool input can hold a lone surrogate (an unpaired escape in its JSON), which neither a UTF-8 file nor the
    ledger can store: it becomes "?"."""
    return str(text or "").encode("utf-8", "replace").decode("utf-8")


def _unread(found):
    return _encodable("; ".join(found["calls"].values())[:500]) if found["results"] else ""


def _limit_reset(info):
    """resetsAt of a rejected rate_limit_info (epoch seconds or ms), else 0."""
    if not isinstance(info, dict) or info.get("status") != "rejected":
        return 0.0
    try:
        v = float(info.get("resetsAt") or 0)
    except (TypeError, ValueError):
        return 0.0
    return v / 1000.0 if v > 1e12 else v


def _absorb(found, line):
    """Take what matters from one stream-json line into `found`."""
    try:
        ev = json.loads(line)
    except ValueError:
        return
    if not isinstance(ev, dict):
        return
    if ev.get("session_id"):
        found["session_id"] = ev["session_id"]
    typ = ev.get("type")
    if typ in ("assistant", "user") and not ev.get("parent_tool_use_id") and isinstance(ev.get("message"), dict):
        # the main session's turn (a subagent's messages carry parent_tool_use_id and have their own context)
        _absorb_turn(found, typ, ev["message"])
        n = context_tokens(ev["message"].get("usage")) if typ == "assistant" else 0
        if n:
            found["context_tokens"] = n
    if typ == "system" and ev.get("subtype") == "api_retry":
        found["retries"].append(str(ev.get("error") or "unknown"))
    elif typ == "system" and ev.get("subtype") == "informational":
        found["notices"].append(str(ev.get("content") or "")[:800])
    elif typ == "rate_limit_event":
        found["resets_at"] = _limit_reset(ev.get("rate_limit_info")) or found["resets_at"]
    elif typ == "assistant" and ev.get("error") and (ev.get("is_api_error_message") or ev.get("api_error")):
        found["errors"].append(str(ev["error"]))
        params = ev.get("api_error_params")
        if isinstance(params, dict):
            found["resets_at"] = _limit_reset(params.get("rate_limit_info")) or found["resets_at"]
    elif typ == "result":
        found["result"] = ev
        found["cut"] = 0                             # the session ended by itself: nothing left to cut
        if ev.get("credential_expires_at"):
            found["expires"] = ev["credential_expires_at"]


def _session_result(found, code, stderr_tail="", timed_out=False, gate_ended=False, end_grace_s=0.0, now=None,
                    context_ceiling=False):
    res = found["result"]
    kind = "" if (gate_ended or context_ceiling) else classify_end(res, found["retries"], code, stderr_tail,
                                                                   timed_out, stream_errors=found["errors"])
    if context_ceiling:
        found["notices"].append(f"beacon: the session's context reached {found['context_tokens']} tokens (its next "
                                f"turn: about {found['ended'].get('projected', 0)}) with no Stop to rotate it, so "
                                "beacon ended it (a fresh session continues from the ledger)")
    if gate_ended:
        found["notices"].append(f"beacon: the Stop gate had let this session stop; it was still running "
                                f"{end_grace_s:.0f} s later (background work), so beacon ended it")
    text = (res or {}).get("result") or stderr_tail
    reset_at, reset_text = 0.0, ""
    if kind == "rate_limit":
        # the stream's resetsAt is exact; the text ("resets 12pm (Asia/Saigon)") is the fallback
        reset_at, reset_text = reset_info(text, now)
        reset_at = found["resets_at"] or reset_at
    return SessionResult(
        session_id=found["session_id"] or (res or {}).get("session_id", ""), exit_code=code if code is not None else -1,
        is_error=bool((res or {}).get("is_error")) or kind != "", error_kind=kind,
        subtype=(res or {}).get("subtype", ""), cost_usd=float((res or {}).get("total_cost_usd") or 0.0),
        num_turns=int((res or {}).get("num_turns") or 0), text=str(text)[-2000:],
        reset_at=reset_at, reset_text=reset_text, api_retries=len(found["retries"]),
        notices=found["notices"][:20], credential_expires_at=_epoch(found["expires"]),
        context_tokens=int(found["context_tokens"]), context_ceiling=bool(context_ceiling),
        context_projected=int(found["ended"].get("projected") or 0), unread=found["ended"].get("unread") or "",
        tokens=result_tokens((res or {}).get("usage")))


def read_session_log(path, exit_code=0, now=None):
    """Classify a saved session (sessions/<stem>.jsonl, the .stderr beside it if present) as the runner would."""
    found = _new_found()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            _absorb(found, line)
    try:
        with open(os.path.splitext(path)[0] + ".stderr", encoding="utf-8", errors="replace") as fh:
            stderr_tail = fh.read()[-2000:]
    except OSError:
        stderr_tail = ""
    return _session_result(found, exit_code, stderr_tail, now=now)


def _new_allow(path, offset, session_id):
    """Read decisions.jsonl from `offset`: -> (new offset, did the gate let `session_id` stop?)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read()
    except OSError:
        return offset, False
    end = data.rfind(b"\n") + 1                 # a half-written last line is read next time
    allowed = False
    for line in data[:end].splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("action") == "allow" and (not session_id or d.get("session") == session_id):
            allowed = True
    return offset + end, allowed


def _last_gate(L, since_seq):
    ev = L.events(since_seq=since_seq, etype="gate")
    return json.loads(ev[-1]["payload"]) if ev else None


def _unrecorded_rotation(L):
    """The rotation a watch that died left unrecorded: its last session ended for a fresh one (the gate's decision,
    or the runner's cut in context.json) and no `rotate` event names it. None if there is none."""
    starts = [json.loads(e["payload"]).get("session") for e in L.events(etype="session_start")]
    done = {r.get("session") for r in L.rotations()}

    def last(sid):
        return bool(sid) and sid not in done and (not starts or starts[-1] == sid)

    d, gate = _context_file(L.dir), _last_gate(L, 0) or {}
    tokens = d.get("tokens") if isinstance(d.get("tokens"), int) else 0
    rot = {"n": 0, "threshold": int(L.config().get("max_session_context_tokens") or 0), "recovered": True}
    sid = gate.get("session")
    if gate.get("action") == "allow" and gate.get("why") in ROTATE_WHYS and last(sid):
        return {**rot, "session": sid, "context_tokens": tokens if d.get("session") == sid else 0, "how": "stop",
                "why": "context" if gate["why"] == "context_rotate" else "forced_continuations"}
    sid, ended = d.get("session"), d.get("ended")
    if isinstance(ended, dict) and last(sid) and not (gate.get("session") == sid and gate.get("action") == "allow"):
        return {**rot, "session": sid, "context_tokens": tokens, "how": "ceiling", "why": "context",
                "projected": ended.get("projected") or 0, "unread": _encodable(ended.get("unread"))}
    return None


def watch(run, runner, *, max_sessions=20, max_hours=None, max_cost_usd=None, max_transient=12,
          max_wait_s=None, clock=time.time, sleep=time.sleep, log=print):
    """Returns {"why", "sessions", "cost_usd", "detail"}. No time or cost limit by default (the human's choice):
    max_hours / max_cost_usd / max_wait_s = None means none; a rate-limit wait lasts until the announced reset.

    A rate-limited session (usage limit) is a pause, not a failure: the watch waits until the announced reset
    plus RATE_LIMIT_MARGIN_S (no announced reset: a backoff capped at 1 h) and resumes. It does not count
    toward max_transient (too_many_failures), the crash backoff or max_sessions. A reset more than
    USAGE_LIMIT_MAX_WAIT_S away, or a limit without a reset lasting that long, ends the run as "usage_limit"."""
    from .gate import Decision
    from .hooks import _notify, _pending_rotation
    from .report import write_report

    L = Ledger.open(run)
    started, sessions, transient, no_gate = clock(), 0, 0, 0
    limited_total, limited_streak, limited_since = 0, 0, None
    warned = {}
    costs, resume = {}, None
    rotations, rotated, first = 0, False, True
    base_budget = getattr(runner, "max_budget_usd", None)   # --session-budget-usd, kept across sessions
    capped_by_budget = False   # experiment mode: the last session stopped at the run's remaining budget_usd

    def jlog(obj):
        obj = dict(obj, ts=clock())
        try:
            with open(os.path.join(L.dir, "watch.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def sleep_until(until):
        """Sleep until clock() reaches `until`, in chunks; a run whose problems all closed meanwhile wakes."""
        planned, slept = until - clock(), 0.0
        while slept < planned:
            left = min(planned - slept, until - clock())
            if left <= 0:
                return
            step = min(left, WAIT_CHUNK_S)
            sleep(step)
            slept += step
            if slept < planned and not L.open_problems():
                return

    shield = _EndShield()

    def end(why, detail="", before=None):
        """The end sequence, shielded: a SIGINT / SIGTERM that arrives while it runs (the runner's stop, the
        integrity check, the report, the ledger's watch_end) is deferred, not raised; see _EndShield."""
        with shield:
            try:
                if before:
                    before()
                out = _end(why, detail)
                shield.settle()  # written: from here on a signal is only recorded, so nothing can escape
                if shield.deferred:
                    log(f"[beacon watch] {len(shield.deferred)} signal(s) received during the end sequence were "
                        "deferred until it finished.")
            except _ForcedEnd as e:  # a further signal past the bound: record what we can, exit as interrupted
                _kill_session(runner)
                jlog({"event": "end", "why": why, "forced": True, "signal": e.signum, "sessions": sessions,
                      "deferred_signals": list(shield.deferred), "detail": detail})
                log(f"[beacon watch] stopped: {why}; the end sequence was cut short by signal {e.signum} "
                    f"({len(shield.deferred)} signal(s) during it).")
                forced = True
            else:
                forced = False
        if forced:
            raise SystemExit(130)
        return out

    def _end(why, detail=""):
        integrity = L.verify_integrity()
        path = write_report(L, Decision("allow", f"watchdog:{why}", report=detail), integrity)
        if integrity[0]:
            _notify(L, f"watch:{why}", path)
        out = {"why": why, "sessions": sessions, "rotations": rotations, "cost_usd": round(sum(costs.values()), 4),
               "detail": detail}
        jlog({"event": "end", **out, **({"deferred_signals": list(shield.deferred)} if shield.deferred else {})})
        if integrity[0]:
            try:
                L.record_watch_end(why, detail)
            except Exception as e:  # noqa: BLE001 - the report is written; the run still ends
                log(f"[beacon watch] could not record the end in the ledger: {e}")
        log(f"[beacon watch] stopped: {why} after {sessions} session(s). Report: {path}")
        L.close()
        return out

    if not os.environ.get("ANTHROPIC_API_KEY"):
        log("[beacon watch] note: no ANTHROPIC_API_KEY in the environment; the worker uses the Claude Code "
            "login, i.e. your subscription limits.")
    in_session = None  # experiment mode: the session running now, whose spend is not recorded yet
    try:
        shield.install()  # from here every SIGINT / SIGTERM goes to the shield; see _EndShield
        while True:
            ok, why = L.verify_integrity()
            if not ok:
                return end("integrity", why)
            if not L.open_problems():
                return end("no_open_problems")
            if first:
                # A watch that died between a session's end and the next one's start: go on as it would have, once.
                first = False
                rot = _unrecorded_rotation(L)
                if rot:
                    rotations += 1
                    L.record("rotate", rot, actor="watchdog")
                    jlog({"event": "rotate", **rot})
                    log(f"[beacon watch] session {rot['session']} had ended for a rotation the last watch did not "
                        "record; the next session starts fresh from the ledger")
                rotated = _pending_rotation(L) is not None
            cfg = L.config()
            experiment = bool(cfg.get("experiment_mode"))
            if experiment:
                b = L.budget_state()
                why_b = b["exhausted"] or ("budget_usd" if capped_by_budget else "")
                if why_b:
                    sp, bu = b["spent"], b["budget"]
                    detail = (f"spent {sp['sessions']} session(s), ${sp['usd']:.2f}, {sp['tokens']} tokens; budget "
                              f"{bu['budget_sessions']} session(s), ${float(bu['budget_usd']):.2f}, "
                              f"{bu['budget_tokens']} tokens")
                    settled = L.settle_inconclusive(why_b, detail, actor="watchdog")
                    return end(why_b, f"{detail}; set inconclusive: {', '.join(settled) or 'none'}")
            if sessions - limited_total >= max_sessions:
                return end("max_sessions")
            if max_hours and clock() - started > max_hours * 3600:
                return end("max_hours")
            if max_cost_usd and sum(costs.values()) >= max_cost_usd:
                return end("max_cost", f"estimated ${sum(costs.values()):.2f}")
            seq0 = L.last_seq()
            sessions += 1
            cap = base_budget
            if experiment and cfg.get("budget_usd"):
                left = round(float(cfg["budget_usd"]) - b["spent"]["usd"], 6)
                cap = left if not base_budget else min(float(base_budget), left)
            if cap != getattr(runner, "max_budget_usd", None):
                try:
                    runner.max_budget_usd = cap
                except AttributeError:
                    pass
            limit = int(L.config().get("max_session_context_tokens") or 0)
            try:
                runner.context_limit = limit
            except AttributeError:
                pass
            log(f"[beacon watch] session {sessions}" + (f" (resuming {resume})" if resume else
                                                        " (fresh, after a rotation)" if rotated else " (fresh)"))
            in_session = {"n": sessions, "res": None} if experiment else None
            res = runner.run(RESUME_PROMPT if resume else ROTATED_PROMPT if rotated else FRESH_PROMPT, resume=resume)
            if in_session is not None:
                in_session["res"] = res
            rotated = False
            if res.session_id:  # a resumed session reports the conversation's running total
                costs[res.session_id] = max(costs.get(res.session_id, 0.0), res.cost_usd)
            capped_by_budget = False
            if experiment:
                capped_by_budget = (res.error_kind == "max_budget" and cap is not None and cap != base_budget)
                if L.verify_integrity()[0]:
                    L.record_spend(res.session_id, sessions, res.cost_usd, getattr(res, "tokens", 0) or 0,
                                   res.error_kind == "rate_limit")
                in_session = None
            gate = _last_gate(L, seq0)
            jlog({"event": "session", "n": sessions, "resume": resume, "result": asdict(res), "gate": gate})
            if res.error_kind != "rate_limit":
                limited_streak, limited_since = 0, None
            exp = getattr(res, "credential_expires_at", 0.0) or 0.0
            if exp and exp - clock() < 3 * 86400 and not warned.get("expiry"):
                warned["expiry"] = True
                msg = (f"Claude Code login expires in {max(0.0, (exp - clock()) / 3600):.0f} h: run `claude auth login` "
                       "(or `claude setup-token`) before an unattended run stops on it.")
                log(f"[beacon watch] warning: {msg}")
                jlog({"event": "warning", "kind": "credential_expiry", "detail": msg})
                if L.verify_integrity()[0]:
                    _notify(L, "watch:credential_expiry")
            if res.error_kind in FATAL:
                return end(f"fatal_{res.error_kind}", res.text[-500:])
            off = hooks_disabled(res.notices)
            if off and gate is None:
                return end("hooks_disabled", "Claude Code did not run the hooks in this session, so the beacon "
                                             "supervisor was absent. Its notice: " + off[:500])
            gate_allow = bool(gate and gate.get("action") == "allow")
            if gate_allow and gate.get("why") not in ROTATE_WHYS:
                return end(f"gate_{gate.get('why')}")
            if getattr(res, "context_ceiling", False) or gate_allow:
                # A rotation: this session ends, a fresh one (no --resume) continues from the ledger. Not a
                # failure; the fresh session counts toward max_sessions like any other new session.
                transient, no_gate = 0, 0
                rotations += 1
                rot = {"n": sessions, "session": res.session_id,
                       "context_tokens": int(getattr(res, "context_tokens", 0) or 0), "threshold": limit,
                       "how": "stop" if gate_allow else "ceiling",
                       "why": "context" if (not gate_allow or gate.get("why") == "context_rotate")
                       else "forced_continuations"}
                if rot["how"] == "ceiling":
                    rot.update(projected=int(getattr(res, "context_projected", 0) or 0),
                               unread=getattr(res, "unread", "") or "")
                jlog({"event": "rotate", **rot})
                if L.verify_integrity()[0]:
                    L.record("rotate", rot, actor="watchdog")
                log(f"[beacon watch] rotation {rotations}: session {res.session_id or '?'} ended at "
                    f"{rot['context_tokens']} context tokens ({rot['why']}, at the {rot['how']}); "
                    "the next session starts fresh from the ledger")
                resume, rotated = None, True
                continue
            if res.error_kind == "rate_limit":
                limited_total += 1
                limited_streak += 1
                now = clock()
                limited_since = now if limited_since is None else limited_since
                reset_at, reset_text = float(res.reset_at or 0.0), getattr(res, "reset_text", "") or ""
                if reset_at - now > USAGE_LIMIT_MAX_WAIT_S:
                    return end("usage_limit", f"Usage limit reached; it resets at {_stamp(reset_at)}"
                                              + (f" (\"{reset_text}\")" if reset_text else "")
                                              + f", {(reset_at - now) / 3600:.1f} h from now: more than "
                                              f"{USAGE_LIMIT_MAX_WAIT_S / 3600:.0f} h, so the run stops instead "
                                              "of waiting. Start `beacon watch` again after the reset.")
                wait = backoff("rate_limit", limited_streak, reset_at, now)
                until = now + wait
                if reset_at <= now and until - limited_since > USAGE_LIMIT_MAX_WAIT_S:
                    return end("usage_limit", f"Usage limit reached and no reset time announced (or it has "
                                              f"passed); rate-limited for {(now - limited_since) / 3600:.1f} h "
                                              f"over {limited_streak} session(s), the next try would pass "
                                              f"{USAGE_LIMIT_MAX_WAIT_S / 3600:.0f} h, so the run stops. Last "
                                              f"message: {res.text[-300:]}")
                if max_wait_s and wait > max_wait_s:
                    return end("wait_too_long", f"rate_limit: next attempt in {wait / 3600:.1f} h"
                                                + (f" ({reset_text})" if reset_text else ""))
                log(f"[beacon watch] rate_limit: waiting {wait:.0f} s, until {_stamp(until)}"
                    + (f" ({reset_text})" if reset_text else ""))
                jlog({"event": "wait", "kind": "rate_limit", "seconds": round(wait, 1), "until": int(until + 0.999),
                      "reset": reset_text})
                sleep_until(until)
                resume = res.session_id or None
                continue
            if res.error_kind in TRANSIENT:
                transient += 1
                if transient > max_transient:
                    return end("too_many_failures", f"{transient} consecutive failures, last: {res.error_kind}")
                wait = backoff(res.error_kind, transient, res.reset_at, clock())
                if max_wait_s and wait > max_wait_s:
                    return end("wait_too_long", f"{res.error_kind}: next attempt in {wait / 3600:.1f} h")
                log(f"[beacon watch] {res.error_kind}: waiting {wait:.0f} s")
                jlog({"event": "wait", "kind": res.error_kind, "seconds": wait})
                sleep(wait)
                resume = res.session_id if (res.error_kind in RESUMABLE and res.session_id) else None
                continue
            transient = 0
            if res.error_kind == "max_budget":
                # The CLI stopped the session at --max-budget-usd: a clean end (no retry, no backoff). Its Stop hook
                # may not have run, so it does not count as a session without the gate.
                log("[beacon watch] the session stopped at its --max-budget-usd")
                resume = None
                continue
            # A clean end that the gate never allowed: the Stop hook is not running.
            no_gate = no_gate + 1 if gate is None else 0
            if no_gate >= 2:
                return end("no_gate", "Two sessions ended without the Stop gate deciding. Check the hooks "
                                      "(`beacon hooks-config`) and that BEACON_RUN reaches them.")
            resume = None
    except KeyboardInterrupt:
        # The end sequence starts here: the runner's stop (up to a minute: SIGINT, SIGTERM, then SIGKILL of
        # the session tree) is part of it. The shield's handler switched to deferring before it raised, so a
        # second signal from here on (even in this line, before end() is entered) is deferred too.
        stop = getattr(runner, "stop", None)
        if in_session is None:
            return end("interrupted", before=stop)

        def stop_and_spend():  # experiment mode: the cut-off session still counts toward the budgets
            if stop:
                stop()
            _record_interrupted_spend(L, runner, in_session, log)

        return end("interrupted", before=stop_and_spend)
    finally:
        shield.uninstall()


def _record_interrupted_spend(L, runner, in_session, log):
    """Experiment mode: a session cut off by stopping the watch (SIGINT from `ccbridge stop`, a restart) still
    counts toward the run's budgets. Its spend is what its stream showed (the result line's cost and usage if it
    was written, else 0); the session itself always counts, so budgets do not leak across watch restarts."""
    res = in_session.get("res")
    if res is None:
        partial = getattr(runner, "partial_result", None)
        try:
            res = partial() if partial else None
        except Exception:  # noqa: BLE001 - the session still counts
            res = None
    sid = getattr(res, "session_id", "") or ""
    cost = float(getattr(res, "cost_usd", 0.0) or 0.0)
    tokens = int(getattr(res, "tokens", 0) or 0)
    limited = getattr(res, "error_kind", "") == "rate_limit"
    try:
        if L.verify_integrity()[0]:
            L.record_spend(sid, in_session["n"], cost, tokens, limited)
    except Exception as e:  # noqa: BLE001 - the run still ends
        log(f"[beacon watch] could not record the interrupted session's spend: {e}")


def _stamp(epoch):
    """Epoch seconds as this Mac's local time, for people."""
    try:
        return datetime.datetime.fromtimestamp(epoch).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except (OverflowError, ValueError, OSError):
        return f"epoch {epoch:.0f}"


def _kill_session(runner):
    """A forced end may have cut the runner's stop short: SIGKILL the session tree so no worker is left."""
    p = getattr(runner, "proc", None)
    try:
        if p is not None and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
    except Exception:  # noqa: BLE001 - best effort on the way out
        pass


END_GRACE_S = 60.0       # after this long in the end sequence, any further signal cuts it short
END_MAX_DEFERRED = 2     # the second signal deferred during the end sequence cuts it short


class _ForcedEnd(BaseException):
    """A further signal past the end sequence's bound. A BaseException, so `except Exception` inside the end
    sequence does not swallow it; the ledger's write transaction rolls back on it (Ledger._mutate)."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


class _EndShield:
    """SIGINT / SIGTERM handling of the watch: the first signal ends it, every later one is deferred until the
    end sequence has finished (measured 2026-11-22: a Mac restart sent each waiting watch a second signal while
    end() checked the ledger's integrity; measured 2026-11-26: a second signal arrived after the first had
    raised but before end() had installed its handlers, in `getattr(runner, "stop", None)`; both times the
    KeyboardInterrupt escaped, the runner's stop, the report and the watch_end were never written).

    watch() calls install() first: from then on its one handler (_on_signal) receives both signals for the whole
    run (SIGINT left ignored if it was, e.g. a background job). While the loop runs, a signal switches the shield
    to the end sequence as the handler's first act and only then raises KeyboardInterrupt, so there is no moment
    at which a later signal reaches a raising handler. end() enters the shield (`with`); a signal before it is
    armed is only recorded (`deferred`). Once armed, the END_MAX_DEFERRED-th deferred signal, or any one arriving
    more than END_GRACE_S after the sequence began, raises _ForcedEnd once, so a stuck end sequence can still be
    stopped. After that, after settle() (the results are written) and after the shield is left, every signal is
    only recorded, until uninstall() (watch()'s `finally`) puts the caller's handlers back.

    Used without install() (a bare `with`), __enter__ installs the handlers and the outermost __exit__ restores
    them. Re-entrant (a depth count). Outside the main thread signal handlers cannot be set: the shield then
    does nothing."""

    SIGNALS = (signal.SIGINT, signal.SIGTERM)

    def __init__(self, now=None):
        self._now = now or time.monotonic
        self.depth, self.prev, self.deferred, self.forced, self.started = 0, {}, [], False, None
        self.armed, self.mode, self.installed = False, "idle", {}  # mode: idle | loop | end | done

    def install(self):
        """watch()'s start: route SIGINT / SIGTERM to the shield until uninstall()."""
        if threading.current_thread() is not threading.main_thread():
            return
        self.mode = "loop"
        for sig in self.SIGNALS:
            try:
                if sig == signal.SIGINT and signal.getsignal(sig) == signal.SIG_IGN:
                    continue  # started with SIGINT ignored (a background job): keep it so in the loop
                self.installed[sig] = signal.signal(sig, self._on_signal)
            except (ValueError, OSError):
                pass

    def uninstall(self):
        """watch()'s `finally`: the caller's handlers back."""
        self.mode = "idle"
        installed, self.installed = self.installed, {}
        _restore_handlers(installed)

    def _begin(self):
        """The end sequence begins: from the last statement on, a signal is deferred, not raised."""
        self.started, self.deferred, self.forced, self.armed = self._now(), [], False, False
        self.mode = "end"

    def __enter__(self):
        if self.depth == 0 and self.mode != "end":
            self._begin()  # first: a signal past this point is only recorded
        self.depth += 1
        if self.depth > 1:
            return self
        self.prev = {}
        if threading.current_thread() is not threading.main_thread():
            return self
        for sig in self.SIGNALS:
            try:
                if signal.getsignal(sig) != self._on_signal:
                    self.prev[sig] = signal.signal(sig, self._on_signal)
            except (ValueError, OSError):
                pass
        self.armed = True  # only now may a signal raise: before this, __exit__ would not run on it
        return self

    def settle(self):
        """The end sequence has written its results: further signals are recorded, never raised."""
        self.forced = True

    def __exit__(self, *exc):
        self.depth -= 1
        if self.depth == 0:
            self.forced, self.armed = True, False  # nothing may raise while the handlers are put back
            self.mode = "done" if self.installed else "idle"
            prev, self.prev = self.prev, {}
            _restore_handlers(prev)
        return False

    def _on_signal(self, signum, frame):
        if self.mode == "loop":
            self._begin()
            raise KeyboardInterrupt
        self.deferred.append(signum)
        if self.forced or not self.armed:
            return
        if len(self.deferred) >= END_MAX_DEFERRED or self._now() - self.started > END_GRACE_S:
            self.forced = True
            raise _ForcedEnd(signum)


def _restore_handlers(prev):
    for sig, handler in prev.items():
        if handler is None:  # set from C, cannot be re-installed from Python: the default instead
            handler = signal.SIG_DFL
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass
