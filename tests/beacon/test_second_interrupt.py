"""The watch's end sequence survives a second interrupt (measured 2026-11-22, macOS arm64).

A Mac restart sent each `beacon watch` waiting for a usage-limit reset a SIGTERM/SIGINT (-> end("interrupted"))
and then a SECOND signal while end() ran L.verify_integrity(): the KeyboardInterrupt killed the process with
a traceback, the report and the ledger's watch_end were never written, ccbridge recorded "failed".
Now SIGINT / SIGTERM are deferred while the end sequence runs; the second deferred one (or any one after
END_GRACE_S) cuts it short as SystemExit(130), with the forced end logged in watch.jsonl.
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


class FakeRunner:
    def __init__(self, steps, on_stop=None):
        self.steps, self.stopped, self.on_stop = list(steps), False, on_stop

    def run(self, prompt, resume=None):
        return self.steps.pop(0)()

    def stop(self):
        self.stopped = True
        if self.on_stop:
            self.on_stop()


def interrupted():
    raise KeyboardInterrupt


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


def deliver_in_end(monkeypatch, sig, times=1):
    """verify_integrity is called once per loop and first thing in end(): deliver `sig` from the call made
    once the loop has been interrupted, i.e. inside the end sequence (the defect's exact spot)."""
    real = Ledger.verify_integrity
    state = {"in_end": False, "fired": 0}

    def patched(self):
        if state["in_end"] and not state["fired"]:
            state["fired"] += 1
            kill_self(sig, times)
        return real(self)

    monkeypatch.setattr(Ledger, "verify_integrity", patched)
    return state


def run(L, runner, sleep=lambda s: None):
    """watch(); a KeyboardInterrupt escaping it (the defect) is a test failure, not pytest's own abort."""
    try:
        return watch(L.dir, runner, clock=lambda: 1_000_000.0, sleep=sleep, log=lambda *_: None)
    except KeyboardInterrupt:
        pytest.fail("a signal escaped beacon watch as KeyboardInterrupt (the end sequence was aborted)")


def watch_lines(L):
    with open(os.path.join(L.dir, "watch.jsonl"), encoding="utf-8") as fh:
        return [json.loads(x) for x in fh]


def watch_end_events(L):
    return [json.loads(e["payload"]) for e in L.events(etype="watch_end")]


@pytest.mark.parametrize("sig", SIGNALS, ids=["SIGINT", "SIGTERM"])
def test_second_interrupt_during_end_is_deferred(make_run, monkeypatch, handlers, sig):
    L = make_run()
    state = deliver_in_end(monkeypatch, sig)

    def first():
        state["in_end"] = True
        raise KeyboardInterrupt

    r = FakeRunner([first])
    out = run(L, r)
    assert state["fired"] == 1
    assert out["why"] == "interrupted" and r.stopped
    assert os.path.exists(os.path.join(L.dir, "REPORT.md"))
    L2 = Ledger.open(L.dir)
    try:
        assert L2.verify_integrity()[0]
        assert [e["why"] for e in watch_end_events(L2)] == ["interrupted"]
    finally:
        L2.close()
    end = [x for x in watch_lines(L) if x["event"] == "end"]
    assert len(end) == 1 and end[0]["why"] == "interrupted" and end[0]["deferred_signals"] == [int(sig)]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


@pytest.mark.parametrize("sig", SIGNALS, ids=["SIGINT", "SIGTERM"])
def test_second_interrupt_during_runner_stop_is_deferred(make_run, handlers, sig):
    """The runner's stop (up to a minute of SIGINT/SIGTERM/SIGKILL to the session tree) is part of the end."""
    L = make_run()
    r = FakeRunner([interrupted], on_stop=lambda: kill_self(sig))
    out = run(L, r)
    assert out["why"] == "interrupted" and r.stopped
    assert os.path.exists(os.path.join(L.dir, "REPORT.md"))
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


@pytest.mark.parametrize("sig", SIGNALS, ids=["SIGINT", "SIGTERM"])
def test_second_interrupt_then_third_forces_exit_interrupted(make_run, monkeypatch, handlers, sig):
    """The hard bound: the second signal deferred during the end (the third overall) cuts it short."""
    L = make_run()
    state = deliver_in_end(monkeypatch, sig, times=2)
    killed = []
    monkeypatch.setattr(watchdog, "_kill_session", killed.append)

    def first():
        state["in_end"] = True
        raise KeyboardInterrupt

    r = FakeRunner([first])
    with pytest.raises(SystemExit) as exc:
        run(L, r)
    assert exc.value.code == 130 and killed == [r]
    end = [x for x in watch_lines(L) if x["event"] == "end"]
    assert len(end) == 1 and end[0]["why"] == "interrupted" and end[0]["forced"] is True
    assert end[0]["deferred_signals"] == [int(sig), int(sig)]
    L2 = Ledger.open(L.dir)
    try:
        assert L2.verify_integrity()[0]
    finally:
        L2.close()
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_second_interrupt_after_the_grace_period_forces_exit(make_run, monkeypatch, handlers):
    L = make_run()
    monkeypatch.setattr(watchdog, "END_GRACE_S", -1.0)
    state = deliver_in_end(monkeypatch, signal.SIGTERM)

    def first():
        state["in_end"] = True
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as exc:
        run(L, FakeRunner([first]))
    assert exc.value.code == 130
    assert [x.get("forced") for x in watch_lines(L) if x["event"] == "end"] == [True]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


@pytest.mark.parametrize("sig", SIGNALS, ids=["SIGINT", "SIGTERM"])
def test_second_interrupt_rule_also_shields_a_normal_end(make_run, monkeypatch, handlers, sig):
    """A signal during a normal end (here no_open_problems) does not abort it; the outcome stays."""
    L = make_run([{"title": "Only problem", "status": "done"}])
    real = Ledger.verify_integrity
    calls = []

    def patched(self):
        calls.append(1)
        if len(calls) == 2:  # the first call is the loop's check, the second end()'s
            kill_self(sig)
        return real(self)

    monkeypatch.setattr(Ledger, "verify_integrity", patched)
    out = run(L, FakeRunner([]))
    assert out["why"] == "no_open_problems"
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_second_interrupt_first_interrupt_unchanged(make_run, handlers):
    """A first signal while the loop waits still ends the run as interrupted, as before."""
    L = make_run()

    def sleeper(s):
        kill_self(signal.SIGTERM)

    def limited():
        return SessionResult(session_id="s1", is_error=True, error_kind="rate_limit", reset_at=1_000_000.0 + 3600)

    r = FakeRunner([limited])
    out = run(L, r, sleep=sleeper)
    assert out["why"] == "interrupted" and r.stopped
    assert "deferred_signals" not in [x for x in watch_lines(L) if x["event"] == "end"][0]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


def test_second_interrupt_shield_is_reentrant_and_inert_off_main_thread(handlers):
    sh = watchdog._EndShield()
    with sh:
        inner = signal.getsignal(signal.SIGINT)
        with sh:
            assert signal.getsignal(signal.SIGINT) == inner
        assert signal.getsignal(signal.SIGINT) == inner  # the inner exit does not restore
    assert signal.getsignal(signal.SIGINT) == handlers[signal.SIGINT]

    seen = []

    def off_main():
        with watchdog._EndShield() as s2:
            seen.append(s2.prev)

    t = threading.Thread(target=off_main)
    t.start()
    t.join()
    assert seen == [{}]
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers


@pytest.mark.parametrize("sig", SIGNALS, ids=["SIGINT", "SIGTERM"])
def test_second_interrupt_after_settle_or_before_armed_never_raises(handlers, sig):
    """Once the results are written (settle) or while the handlers are still being installed, a signal is only
    recorded: nothing can escape between the end sequence and the handler restore."""
    sh = watchdog._EndShield()
    with sh:
        sh.settle()
        kill_self(sig, times=3)
    assert sh.deferred == [int(sig)] * 3
    sh2 = watchdog._EndShield()
    sh2.started, sh2.armed = 0.0, False
    sh2._on_signal(int(sig), None)
    sh2._on_signal(int(sig), None)
    assert sh2.deferred == [int(sig)] * 2 and not sh2.forced
    assert {s: signal.getsignal(s) for s in SIGNALS} == handlers
