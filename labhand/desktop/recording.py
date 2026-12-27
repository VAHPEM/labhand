"""The server's side of a recording: the recorder process, what it said, and what of it must not stay."""
import contextlib
import contextvars
import json
import os
import time

from . import guard, limits, videos
from .answers import No, plain, result, whole
from .lines import Gone, Lines, Slow

HERE, PYTHON = os.path.dirname(os.path.abspath(__file__)), "/usr/bin/python3"      # the one that has `gi`
CALL = contextvars.ContextVar("call", default=None)     # an Event of the tool call that runs, set when it is cancelled

SECONDS_MAX, FPS_MAX, FRAMES_MAX = 900, 30, 9000       # every frame is read back at the end: 100 to 900 a second
START_S, FINISH_S = 20, 100                # the recorder's own limits (recorder.py) are shorter


class Recording:
    """One recording, from its start until its result was asked for."""

    def __init__(self, argv, env, call, save_to, folder):
        self.call, self.save_to = call, save_to        # the tool call that started it: when that is cancelled, this ends
        self.folder = folder
        self.lines, self.result = Lines(argv, env), None

    def begin(self):
        """Wait for the first picture. Returns what the recorder said, `refused` when there is no recording."""
        try:
            event = self.lines.wait_event(("recording", "refused", "done"), START_S)
        except (Gone, Slow) as e:
            event = {"event": "refused", "reason": f"the recorder did not start ({type(e).__name__})"}
        if event["event"] != "recording":
            self.drop()
        return event

    def running(self):
        """Whether it still records or finishes; reads what it said meanwhile."""
        if not self.result:
            self.lines.drain()
            self._look()
        return not self.result

    def _look(self):
        dead = self.lines.p.poll() is not None
        if dead:
            self.lines.drain()             # its last word may have come after the first look
        event = self.lines.event or {}
        if event.get("event") == "done":
            self.result = {k: v for k, v in event.items() if k != "event"}
        elif dead:
            self.result = {"ok": False, "status": "unverified", "reason": f"the recorder ended with "
                           f"{self.lines.p.returncode}; its unfinished file was removed, no video was kept"}
        if self.result:
            self.drop()

    def finish(self):
        """End it, wait until the file was read back, and return the result."""
        if self.running():
            with contextlib.suppress(Gone, Slow):
                self.lines.send({"op": "stop"}, time.monotonic() + 5)
                self.lines.wait_event(("done",), FINISH_S)
            if (self.lines.event or {}).get("event") != "done":
                self.lines.p.kill()
                self.lines.p.wait()
            self._look()
        return self.told()

    def told(self):
        """The result as it is now: it may have waited so long that the age limit removed the video."""
        r = self.result
        if "file" not in r or os.path.exists(r["file"]):
            return r
        gone = ("the video is no longer at save_to" if r["file"] == self.save_to else
                "the video is gone: the session's folder keeps one for a limited time")
        return {**{k: v for k, v in r.items() if k != "file"}, "ok": False, "status": "unverified",
                "reason": "; ".join(filter(None, [r["reason"], gone]))}

    def drop(self):
        """The process ends, and an unfinished file with it, also one that the recorder had no time to tell of."""
        self.lines.close(5 if self.result else 0)
        videos.drop_unfinished(self.folder, self.lines.p.pid)


def order(window, seconds, fps, cap, save_to):
    return json.dumps({"window": window, "seconds": seconds, "fps": fps, "cap": cap, "save_to": save_to})


# The methods of Session behind the tools; session.py makes them answer whatever goes wrong.

def start(self, window="", max_seconds=120, fps=10, save_to=""):
    plain("window", window)
    plain("save_to", save_to, 4000)
    whole("max_seconds", max_seconds, 1, SECONDS_MAX)
    whole("fps", fps, 1, FPS_MAX)
    if max_seconds * fps > FRAMES_MAX:
        raise No(f"max_seconds times fps must be at most {FRAMES_MAX}: take less of one")
    cap = int(limits.setting("VIDEO_MB", videos.MB, 0.1, 100000) * 1e6)
    self._watch({"op": "used"})
    if self.recording and self.recording.running():
        raise No("a recording is running already: record_stop ends it")
    if save_to:
        try:
            videos.check_target(save_to, os.path.dirname(self.state["base"]))
        except videos.NoPlace as e:
            raise No(str(e)) from None
    before = {"previous": self.recording.told()} if self.recording else {}
    call = CALL.get()
    if call and call.is_set():
        raise No("the call was cancelled")
    self.recording = None
    env = guard.environment(self.state)
    guard.check(self.state, env)
    tape = Recording([PYTHON, HERE + "/recorder.py", json.dumps(self.state),
                      order(window, max_seconds, fps, cap, save_to)], env, call, save_to,
                     videos.folder(self.state["base"]))
    self.recording = tape                  # from here on the session's end finds it
    said = tape.begin()
    if said["event"] != "recording":
        self.recording = None
        raise No(said["reason"], said.get("status", "refused"), **before)
    return result(width=said["width"], height=said["height"], fps=fps, ends_after_seconds=max_seconds, **before)


def stop(self):
    self._watch({"op": "used"})
    if self.recording:
        self.recorded, self.recording = self.recording.finish(), None
        self._watch({"op": "used"})
        return self.recorded
    if self.recorded and os.path.exists(self.recorded.get("file", "")):
        again = "; ".join(filter(None, ["it had ended already", self.recorded["reason"]]))
        return {**self.recorded, "reason": again}
    raise No("no recording is running: call record_start")


def cancelled(self, call):
    """The client gave this call up. A recording that it started would go on without anyone knowing: end it."""
    call.set()
    with self.lock:                        # the call itself still runs until it has done its work
        if self.recording and self.recording.call is call:
            self.recording.drop()
            self.recording = None
