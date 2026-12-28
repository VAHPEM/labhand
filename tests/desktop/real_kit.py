"""What the tests of the real screen share: a stage (stage.py), the code under test on it, and the user's hand."""
import json
import pathlib
import shutil
import time

from client import until
from stage import PYTHON, Stage

from labhand.desktop import real
from labhand.desktop.lines import Gone, Lines, Slow
from labhand.desktop.real_target import Target

HERE = pathlib.Path(__file__).resolve().parent


class Real(real.Real):
    """`code`: a folder with another copy of the helper's code, for the runs without the guard."""

    def __init__(self, target, code=None):
        super().__init__(lambda: target)
        self.code = code

    def _start_helper(self):
        kept, real.HERE = real.HERE, self.code or real.HERE
        try:
            super()._start_helper()
        finally:
            real.HERE = kept


def without_guard(folder):
    """A copy of the helper's code in which nothing asks what a window or a field is."""
    code = pathlib.Path(folder) / "code"
    shutil.copytree(HERE.parents[1] / "labhand" / "desktop", code, ignore=shutil.ignore_patterns("__pycache__"))
    with open(code / "real_guard.py", "a") as f:
        f.write("\n\nPrograms.refused = lambda self, pid: ''\nby_title = lambda *a: ''\nsecret_field = lambda n: ''\n")
    with open(code / "real_gestures.py", "a") as f:
        f.write("\n\nRealGestures.allow = lambda self, *a: None\nRealGestures.no_secret = lambda self, w: None\n"
                "RealGestures._insert = Gestures._insert\nRealGestures._may_type = lambda self, end: None\n")
    with open(code / "real_screen.py", "a") as f:
        f.write("\n\nShellScreen.desktop = TreeScreen.desktop = lambda self, end: ''\n"
                "locked = lambda con: False\n")
    with open(code / "real_engine.py", "a") as f:       # a busy shell takes our own late input for the user's
        f.write("\n\nWatch.touched = lambda self: False\n")
    return str(code)


class Rig:
    """The session that plays the real one, and labhand on it. The address goes in by the constructor's argument."""

    def __init__(self, runtime, extension=True, monitors=1, idle_s=0.3, code=None):
        self.stage = Stage(runtime, extension, monitors)
        state = self.stage.state
        self.target = Target(state["bus"], state["runtime_dir"], str(self.stage.home), idle_s=idle_s)
        self.real = Real(self.target, code)
        self.hand = None
        for _ in range(4):                 # a shell on a busy machine can be too slow for its first input
            hand = Lines([PYTHON, str(HERE / "user_hand.py")], self.stage.env)
            try:
                hand.wait_event(("ready",), 20)
                self.hand = hand
                return
            except (Gone, Slow):
                hand.close(0)
        self.close()
        raise AssertionError("the user's hand did not start")

    def user(self, do, **more):
        return self.hand.ask({"do": do, **more}, 10)

    def rested(self):
        """Wait until the user has been away long enough."""
        time.sleep(self.target.idle_s + 0.05)

    def act(self, name, *args, **kw):
        self.rested()
        return getattr(self.real, name)(*args, **kw)

    def run(self, app, path, title, *what):
        """Start a test program and wait for its window; returns its process id and the window's id."""
        pid = self.stage.run(PYTHON, HERE / app, path, title, *what)
        found = until(lambda: [w for w in self.windows() if w["pid"] == pid], 20)
        assert found, self.stage.output(pid)
        return pid, found[0]["id"]

    def windows(self):
        for _ in range(4):
            r = self.real.status()
            if not r.get("locked"):        # there is no lock here: a machine so busy that nobody answered counts as one
                break
        assert r["ok"] and "windows" in r, r         # none: it is halted
        return r["windows"]

    def front(self, pid):
        """Bring the window of a program to the front as the user does, by the shell itself."""
        self.stage.shell("global.get_window_actors().map(a => a.meta_window).find(w => w.get_pid() === "
                         f"{pid}).activate(global.get_current_time())")

    def focused(self, pid):
        return until(lambda: any(w["pid"] == pid and w["focused"] for w in self.windows()), 15)

    def ref(self, role, name, app=""):
        found = until(lambda: self.real.find(role, name, str(app)).get("nodes"), 10)
        assert found, self.real.find(role, name, str(app))
        return found[0]["ref"]

    def close(self):
        self.real.close()
        if self.hand:
            self.hand.close(5)
        self.stage.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def events(path, *kinds):
    try:
        found = [json.loads(line) for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        return []
    return [e for e in found if not kinds or e[1] in kinds]
