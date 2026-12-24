"""A second signal before the end sequence has deferred it (measured 2026-11-26, macOS, job 20261126-144733).

The Mac lost network and shut down: `beacon watch` slept in its transient backoff, the first signal raised
KeyboardInterrupt, and a SECOND one arrived while `except KeyboardInterrupt:` evaluated
`end("interrupted", before=getattr(runner, "stop", None))`, before end()'s shield had installed its handlers:
the KeyboardInterrupt escaped watch(), so the runner's stop, `_kill_session` and the "interrupted" end record
never ran. Now one deferring handler is installed for the whole watch and switches to the end sequence as its
first act, so every signal after the first is deferred. Each test injects the second signal at one point of
that former window.
"""
import json
import os
import signal
import threading

import pytest

from beacon import watchdog
from beacon.ledger import Ledger
from beacon.watchdog import SessionResult, watch

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX signals")

SIGNALS = [signal.SIGINT, signal.SIGTERM]
PAIRS = [(signal.SIGINT, signal.SIGTERM), (signal.SIGTERM, signal.SIGINT), (signal.SIGTERM, signal.SIGTERM)]
PAIR_IDS = ["INT-then-TERM", "TERM-then-INT", "TERM-then-TERM"]


def kill_self(sig, times=1):
    for _ in range(times):
        os.kill(os.getpid(), sig)


@pytest.fixture
def handlers():
    """Python's own handlers, whatever the suite was started with (a shell's background job inherits SIGINT
    ignored, and watch() then keeps ignoring it); what was found is restored."""
    found = {s: signal.getsignal(s) for s in SIGNALS}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    yield {s: signal.getsignal(s) for s in SIGNALS}
    for s, h in found.items():
        signal.signal(s, h)


def transient():
    return SessionResult(session_id="s1", is_error=True, error_kind="server_error")


class StopLookupRunner:
    """The second signal is delivered by the `stop` attribute lookup: the first expression of the except path."""

    def __init__(self, second, times=1):
        self.second, self.times, self.stopped, self.looked_up = second, times, False, 0
        self.proc = None

    def run(self, prompt, resume=None):
        return transient()

    @property
    def stop(self):
        self.looked_up += 1
        kill_self(self.second, self.times)
        return self._stop

    def _stop(self):
        self.stopped = True


def run(L, runner, sleep):
    try:
        return watch(L.dir, runner, clock=lambda: 1_000_000.0, sleep=sleep, log=lambda *_: None)
    except KeyboardInterrupt:
        pytest.fail("a second signal escaped beacon watch as KeyboardInterrupt (the end sequence never ran)")


def first_signal_in_backoff(sig):
    """The measured spot: the transient-error backoff's sleep(wait) gets the first signal."""
    def sleeper(s):
        kill_self(sig)
    return sleeper


def end_lines(L):
    with open(os.path.join(L.dir, "watch.jsonl"), encoding="utf-8") as fh:
        return [x for x in map(json.loads, fh) if x["event"] == "end"]


def assert_ended_interrupted(L, runner, deferred):
    assert runner.stopped
    assert os.path.exists(os.path.join(L.dir, "REPORT.md"))
    end = end_lines(L)
    assert len(end) == 1 and end[0]["why"] == "interrupted" and end[0].get("deferred_signals") == deferred
    L2 = Ledger.open(L.dir)
    try:
        assert L2.verify_integrity()[0]
        assert [json.loads(e["payload"])["why"] for e in L2.events(etype="watch_end")] == ["interrupted"]
    finally:
        L2.close()


@pytest.mark.parametrize("first,second", PAIRS, ids=PAIR_IDS)
def test_beacon_signal_race_second_signal_at_stop_lookup(make_run, handlers, first, second):
    L = make_run()
    r = StopLookupRunner(second)
    out = run(L, r, first_signal_in_backoff(first))
    assert out["why"] == "interrupted" and r.looked_up == 1
    assert_ended_interrupted(L, r, [int(second)])
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


@pytest.mark.parametrize("first,second", PAIRS, ids=PAIR_IDS)
def test_beacon_signal_race_second_signal_while_the_shield_is_entered(make_run, monkeypatch, handlers,
                                                                      first, second):
    """The second signal inside end()'s `with shield:` before the shield's handlers were in place (__enter__
    asks threading.current_thread() first): it used to reach the raising handler."""
    L = make_run()
    state = {"in_end": False, "fired": 0}
    real = threading.current_thread

    def patched():
        if state["in_end"] and not state["fired"]:
            state["fired"] += 1
            kill_self(second)
        return real()

    class R(StopLookupRunner):
        @property
        def stop(self):
            state["in_end"] = True
            return self._stop

    monkeypatch.setattr(watchdog.threading, "current_thread", patched)
    r = R(second)
    out = run(L, r, first_signal_in_backoff(first))
    assert out["why"] == "interrupted" and state["fired"] == 1
    assert_ended_interrupted(L, r, [int(second)])
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_beacon_signal_race_third_signal_in_the_end_still_forces(make_run, handlers, monkeypatch):
    """The forced-end rule is kept: signals 2 and 3 before the end began are deferred; one more once it runs
    (the runner's stop here) is past END_MAX_DEFERRED and cuts it short: _kill_session, exit 130."""
    L = make_run()
    killed = []
    monkeypatch.setattr(watchdog, "_kill_session", killed.append)

    class R(StopLookupRunner):
        def _stop(self):
            self.stopped = True
            kill_self(signal.SIGTERM)

    r = R(signal.SIGINT, times=2)
    with pytest.raises(SystemExit) as exc:
        watch(L.dir, r, clock=lambda: 1_000_000.0, sleep=first_signal_in_backoff(signal.SIGTERM),
              log=lambda *_: None)
    assert exc.value.code == 130 and killed == [r]
    end = end_lines(L)
    assert len(end) == 1 and end[0]["forced"] is True
    assert end[0]["deferred_signals"] == [int(signal.SIGINT), int(signal.SIGINT), int(signal.SIGTERM)]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_beacon_signal_race_no_signal_leaves_handlers_and_outcome_unchanged(make_run, handlers):
    """No signal: the run ends as before and the caller's handlers are back afterwards."""
    L = make_run([{"title": "Only problem", "status": "done"}])
    seen = []

    class R:
        def run(self, prompt, resume=None):
            raise AssertionError("no session expected")

    out = watch(L.dir, R(), clock=lambda: 1_000_000.0, sleep=lambda s: seen.append(s), log=lambda *_: None)
    assert out["why"] == "no_open_problems" and "deferred_signals" not in end_lines(L)[0]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_beacon_signal_race_ignored_sigint_stays_ignored_while_the_loop_runs(make_run, handlers):
    """A watch started as a background job (SIGINT ignored) keeps ignoring SIGINT in its loop."""
    L = make_run()
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    seen = []

    def sleeper(s):
        seen.append(signal.getsignal(signal.SIGINT))
        kill_self(signal.SIGINT)   # ignored: the loop goes on
        kill_self(signal.SIGTERM)  # ends it

    r = StopLookupRunner(signal.SIGINT)
    out = run(L, r, sleeper)
    assert seen == [signal.SIG_IGN] and out["why"] == "interrupted" and r.stopped
    assert signal.getsignal(signal.SIGINT) == signal.SIG_IGN
