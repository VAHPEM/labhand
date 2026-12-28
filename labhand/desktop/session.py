"""The server's side of a hidden session: starts and ends it, asks it, and turns every failure into an answer.

Three processes: this one, the watcher (owns the session, ends it when our pipe to it closes) and the helper (inside
the session, reads and acts on windows). Every method returns {"ok", "status", "reason", ...} and has a time limit.
"""
import contextlib
import functools
import json
import os
import re
import sys
import threading
import time

from . import guard, keys, limits, procs, recording, videos
from .answers import No, plain, result, whole
from .lines import Gone, Lines, Slow

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM_PYTHON = "/usr/bin/python3"         # the one that has `gi`
BARE = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
START_S, STOP_S, ASK_S, BUSY_S = 75, 30, 15, 30
TEXT_MAX = 20000
BUSY = "another call is still running"
READ_S = 35                                # tesseract's own limit is 20 s (reading.py), the picture comes before it
LANGS = re.compile(r"[A-Za-z]{3,8}(_[A-Za-z]{3,8}){0,2}(\+[A-Za-z]{3,8}(_[A-Za-z]{3,8}){0,2}){0,3}")
ACTIONS = ("focus", "move", "resize", "maximize", "unmaximize", "minimize", "close")


def target(ref, x, y):
    """A node by ref or a point of the screen, one of them."""
    plain("ref", ref)
    if ref and (x, y) != (-1, -1):
        raise No("give a ref or a point, not both")
    if not ref:
        whole("x", x, 0, 10000)
        whole("y", y, 0, 10000)


def answered(method, name=""):
    """One call at a time, on the hidden screen only, and whatever goes wrong is an answer."""
    @functools.wraps(method)
    def call(self, *args, screen="hidden", **kw):
        if screen == "real" and self.real:
            return getattr(self.real, name or method.__name__)(*args, **kw)
        if screen != "hidden":
            return result(False, "refused", "refused: this server was started without the option --real"
                          if screen == "real" else "screen must be 'hidden' or 'real'")
        if self.only_real:
            return result(False, "refused", "this server has only the real screen: give screen='real'")
        with self.hold() as free:
            if not free:
                return result(False, "refused", BUSY)
            try:
                return method(self, *args, **kw)
            except No as e:
                return result(False, e.status, str(e), **e.fields)
            except (guard.Refused, limits.BadSetting) as e:
                return result(False, "refused", str(e))
            except Exception as e:  # noqa: BLE001
                return result(False, "unverified", f"{type(e).__name__}: {e}")
    return call


class Session:
    """At most one hidden session, and the refs given out for it."""

    def __init__(self):
        self.lock, self.ending = threading.Lock(), threading.Lock()
        self.holder = None                 # the thread that has the lock by hold()
        self.watcher = self.helper = self.state = None
        self.remains = None                # the state of an ended session of which something could not be removed
        self.over = "no hidden session is running: call desktop_start"
        self.recording = self.recorded = None      # the recording that runs or was not asked for, the last result
        self.real, self.only_real = None, False        # the user's own session (real.py), when it was asked for
        self.helpers = 0                   # refs of an earlier helper or session never name a node of a later one

    @contextlib.contextmanager
    def hold(self):
        """Several calls with no other one between them; yields False when the call that runs does not end in time."""
        if self.holder == threading.get_ident():
            yield True
        elif not self.lock.acquire(timeout=BUSY_S):
            yield False
        else:
            self.holder = threading.get_ident()
            try:
                yield True
            finally:
                self.holder = None
                self.lock.release()

    # --- the processes

    def _ended(self, reason):
        """The session is over: remove what may remain, and remember why. Returns what could not be removed."""
        with self.ending:
            helper, watcher, state, tape = self.helper, self.watcher, self.state, self.recording
            self.helper = self.watcher = self.state = self.recording = self.recorded = None
            self.over = f"the hidden session has ended ({reason}): call desktop_start for a new one"
            if watcher:
                watcher.close(STOP_S)      # closing our end is what makes the watcher clean up
                state = state or watcher.state     # it ended while it started: it told the folder before making it
            if helper:
                helper.close(1)
            if tape and not tape.result:
                tape.drop()
            return self._clean(state) if state else {}

    def _clean(self, state):
        """Do the watcher's work where it was killed. Returns what remains, and remembers it for desktop_stop."""
        self.remains = state
        if left := procs.leftovers(state):
            procs.end_processes(state["id"])
            procs.remove_folder(state["base"])
            left = procs.leftovers(state)
        if not left:
            self.remains = None
        return left

    def _watch(self, message, seconds=15):
        """Ask the watcher; a session that ended meanwhile is said so."""
        if not self.watcher:
            raise No(self.over)
        try:
            return self.watcher.ask(message, seconds)
        except Gone as e:
            event = self.watcher.event or {}
            self._ended(event.get("reason") if event.get("event") == "ended" else f"its watcher is gone {e}".strip())
        except Slow:
            self._ended("its watcher did not answer")
        raise No(self.over)

    def _start_helper(self):
        n, prefix = self.helpers, ""
        while n >= 0:
            prefix, n = chr(97 + n % 26) + prefix, n // 26 - 1
        self.helpers += 1
        env = guard.environment(self.state)
        guard.check(self.state, env)
        helper = Lines([SYSTEM_PYTHON, HERE + "/helper.py", json.dumps(self.state), prefix], env)
        try:
            event = helper.wait_event(("ready", "refused"), 30)
        except (Gone, Slow) as e:
            helper.close(0)
            raise No(f"the helper did not start ({type(e).__name__}); it needs {SYSTEM_PYTHON} with gi") from None
        if event["event"] == "refused":
            helper.close(1)
            raise No(f"the guard refused: {event['reason']}")
        self.helper = helper

    def _ask(self, op, seconds=ASK_S, **fields):
        """Ask the helper. One that hangs or died is replaced; the refs it gave out are stale then."""
        self._watch({"op": "used"})
        if not self.helper:
            self._start_helper()
        try:
            answer = self.helper.ask({"op": op, "seconds": seconds, **fields}, seconds + 5)
            answer.pop("n", None)
        except (Gone, Slow) as e:
            self.helper.close(0)
            self.helper = None
            why = "did not answer in time" if isinstance(e, Slow) else "ended"
            answer = result(False, "unverified", f"the helper in the session {why}; refs from before are stale")
        self._watch({"op": "used"})        # a dead session explains a failure better than its symptoms
        return answer

    def close(self):
        """The server ends: let go of the pipe and wait for the watcher, which does the rest. One that was killed only
        just now still looks alive, so what remains is looked for after its end."""
        try:
            if self.watcher:
                self._ended("the server ends")
        except Exception:  # noqa: BLE001 - the server must end whatever happens here
            pass
        self.ending.acquire(timeout=STOP_S)    # a call may be cleaning up just now: let it finish

    # --- the tools

    @answered
    def start(self, width=1280, height=800):
        whole("width", width, 640, 3840)
        whole("height", height, 480, 2160)
        if self.watcher:
            try:
                self._watch({"op": "used"})
            except No:
                pass                       # it had ended: start a new one
        if self.watcher:
            size = (self.state["width"], self.state["height"])
            if size != (width, height):
                raise No(f"a hidden session of {size[0]}x{size[1]} is running: call desktop_stop first")
            return result(reason="it was running already", started=False, width=width, height=height)
        idle = limits.setting("IDLE_MINUTES", limits.IDLE_MINUTES, 0.01, 1440)
        keep = limits.setting("VIDEO_MINUTES", videos.MINUTES, 0.01, 1440)
        if why := limits.shortage():
            raise No(why)
        for program in ("/usr/bin/gnome-shell", "/usr/bin/dbus-daemon", "/usr/bin/pipewire", "/usr/bin/wireplumber",
                        SYSTEM_PYTHON):
            if not os.access(program, os.X_OK):
                raise No(f"{program} is not installed")
        root, began = guard.root_folder(os.environ), time.monotonic()
        self.watcher = Lines([sys.executable, HERE + "/watcher.py"], BARE)
        try:
            self.watcher.send({"root": root, "width": width, "height": height, "idle_s": idle * 60,
                               "video_s": keep * 60},
                              time.monotonic() + 5)
            event = self.watcher.wait_event(("ready", "ended"), START_S)
        except (Gone, Slow) as e:
            event = {"event": "ended", "reason": f"no session after {START_S} s" if isinstance(e, Slow) else str(e)}
        if event["event"] == "ended":
            left = self._ended(event["reason"])
            raise No(f"the hidden session did not start: {event['reason']}"
                     + (f"; something of it remains: {left}" if left else ""), "unverified")
        self.state = event["state"]
        try:
            self._start_helper()
        except (No, guard.Refused) as e:
            self._ended(str(e))
            raise
        return result(started=True, width=width, height=height, seconds=round(time.monotonic() - began, 1),
                      ends_after_idle_minutes=idle)

    @answered
    def stop(self):
        if not self.watcher:
            if self.remains and (left := self._clean(self.remains)):
                raise No(f"something of the last session remains: {left}", "unverified")
            return result(reason="no hidden session was running")
        video = {}
        if self.recording and self.recording.save_to:  # the others go with the session's folder
            video = {"recording": self.recording.finish()}
        try:
            self.watcher.send({"op": "stop"}, time.monotonic() + 2)
        except (Gone, Slow):
            pass
        if left := self._ended("desktop_stop"):
            raise No(f"something of the session remains: {left}", "unverified", **video)
        return result(**video)

    @answered
    def status(self):
        try:
            self._watch({"op": "used"})
        except No as e:
            return result(reason=str(e), running=False)
        size = {"width": self.state["width"], "height": self.state["height"]}
        answer = self._ask("status")
        tape = {"recording": "running" if self.recording.running() else "ended"} if self.recording else {}
        return {**answer, "running": True, **size, **tape}

    @answered
    def open(self, argv, wait_s=10):
        if not isinstance(argv, list) or not argv or not argv[0] or len(argv) > 1000:
            raise No("argv must be a list: the program, then its arguments")
        for a in argv:
            plain("each item of argv", a, 100000)
        whole("wait_s", wait_s, 0, 120)
        before = self._ask("windows")
        if not before["ok"]:
            return before
        known, silent = {tuple(w["key"]) for w in before["windows"]}, set(before["silent"])
        started = self._watch({"op": "spawn", "argv": argv})
        if "error" in started:
            raise No(f"it did not start: {started['error']}")
        pid, end = started["pid"], time.monotonic() + wait_s
        while True:
            answer = self._ask("windows")
            new = [w for w in answer.get("windows", []) if tuple(w["key"]) not in known]
            unsure = sorted({w["pid"] for w in new if w["key"][0] in silent})      # they may have been open before
            new = [w for w in new if w.pop("key")[0] not in silent]
            now = self._watch({"op": "proc", "pid": pid})
            if own := [w for w in new if w["pid"] in (pid, *now["below"])]:
                return result(pid=pid, windows=own)
            seen = {"pid": pid, "windows": new, "exit": now["exit"], "output": now["output"]}
            others = "; `windows` are new ones of other processes" if new else ""
            if unsure:
                others += (f"; windows of pid {', '.join(map(str, unsure))} are left out: they may be old, as that "
                           "program did not answer before the start")
            if now["exit"]:
                raise No(f"it ended with {now['exit']} and opened no window{others}", "unverified", **seen)
            if new and now["exit"] == 0:   # a program with one instance passes the request on and ends
                return result(True, "unverified", "the program has ended without an error; it may have asked "
                              f"other processes to open windows{others}", **seen)
            if time.monotonic() >= end:
                how = "still runs" if now["exit"] is None else "has ended without an error"
                unread = f"; {answer['reason']}" if answer["reason"] else ""
                raise No(f"no window of its own after {wait_s} s; the program {how}{others}{unread}", "unverified",
                         **seen)
            time.sleep(0.1)

    @answered
    def look(self, op, seconds=5, **fields):
        """A question of a workflow (naming.py). It changes nothing in the windows."""
        return self._ask(op, seconds, **fields)

    @answered
    def tree(self, app="", max_nodes=200):
        plain("app", app)
        whole("max_nodes", max_nodes, 1, 2000)
        return self._ask("tree", app=app, max_nodes=max_nodes)

    @answered
    def find(self, role="", name="", app=""):
        for key, value in (("role", role), ("name", name), ("app", app)):
            plain(key, value)
        if not role and not name:
            raise No("give a role, a name or both")
        return self._ask("find", role=role, name=name, app=app)

    @answered
    def act(self, ref, action=""):
        plain("ref", ref)
        plain("action", action)
        return self._ask("act", ref=ref, action=action)

    @answered
    def set_text(self, ref, text, mode="replace"):
        plain("ref", ref)
        plain("text", text, TEXT_MAX)
        if mode not in ("replace", "insert"):
            raise No("mode must be 'replace' or 'insert'")
        return self._ask("set_text", ref=ref, text=text, mode=mode)

    @answered
    def screenshot(self, ref="", window="", max_side=1280):
        plain("ref", ref)
        plain("window", window)
        if ref and window:
            raise No("give a ref or a window, not both")
        whole("max_side", max_side, 64, 4096)
        return self._ask("screenshot", ref=ref, window=window, max_side=max_side)

    @answered
    def read(self, ref="", window="", lang="eng+vie", find=""):
        for key, value in (("ref", ref), ("window", window), ("lang", lang), ("find", find)):
            plain(key, value)
        if ref and window:
            raise No("give a ref or a window, not both")
        if not LANGS.fullmatch(lang):
            raise No("lang must be one to four languages as tesseract names them, such as 'vie' or 'eng+vie'")
        if find and not find.strip():
            raise No("find has no text in it")
        program = limits.program("TESSERACT", "/usr/bin/tesseract")
        return self._ask("read", READ_S, ref=ref, window=window, lang=lang, find=find, program=program)

    @answered
    def click(self, ref="", x=-1, y=-1, button="left", count=1, modifiers=""):
        target(ref, x, y)
        if button not in ("left", "right", "middle"):
            raise No("button must be 'left', 'right' or 'middle'")
        whole("count", count, 1, 3)
        plain("modifiers", modifiers, 100)
        self._keys(keys.modifiers, modifiers)
        return self._ask("click", ref=ref, x=x, y=y, button=button, count=count, modifiers=modifiers)

    @answered
    def drag(self, x1, y1, x2, y2):
        for name, value in (("x1", x1), ("y1", y1), ("x2", x2), ("y2", y2)):
            whole(name, value, 0, 10000)
        return self._ask("drag", x1=x1, y1=y1, x2=x2, y2=y2)

    @answered
    def scroll(self, ref="", x=-1, y=-1, down=0, right=0):
        target(ref, x, y)
        whole("down", down, -100, 100)
        whole("right", right, -100, 100)
        if not down and not right:
            raise No("give down or right: steps of the wheel, negative for up or left")
        return self._ask("scroll", ref=ref, x=x, y=y, down=down, right=right)

    @staticmethod
    def _keys(read, text):
        try:
            read(text)
        except keys.BadKey as e:
            raise No(str(e)) from None

    @answered
    def key(self, text):
        plain("keys", text, 1000)
        self._keys(keys.parse, text)
        return self._ask("key", keys=text)

    @answered
    def type(self, text):
        plain("text", text, TEXT_MAX)
        if not text:
            raise No("text is empty")
        return self._ask("type", text=text)

    @answered
    def window_do(self, window, action, x=-1, y=-1, width=-1, height=-1):
        plain("window", window)
        if action not in ACTIONS:
            raise No(f"action must be one of {', '.join(ACTIONS)}")
        place = {"x": x, "y": y, "width": width, "height": height}
        for name, value in place.items():
            whole(name, value, -1, 10000)
        needs = {"move": ("x", "y"), "resize": ("width", "height")}.get(action, ())
        if needs and all(place[name] == -1 for name in needs):
            raise No(f"{action} needs {' or '.join(needs)}")
        if any(place[name] == 0 for name in ("width", "height")):
            raise No("width and height must be more than 0")
        if not needs and any(value != -1 for value in place.values()):
            raise No(f"{action} takes no place or size")
        return self._ask("window_do", window=window, action=action, **place)

    # --- recording

    record_start, record_stop = answered(recording.start, "record_start"), answered(recording.stop, "record_stop")
    cancelled = recording.cancelled
