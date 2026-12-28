"""A hidden session that plays the part of the user's real one, for the tests of the code for the real screen.

As a script it is the watcher of the hidden sessions with three differences: the extension is installed under the name
that it has in a user's session, or not at all, and there may be a second monitor. `Stage` is the side of the tests:
it starts the session and its programs, and gives the code under test the addresses by a constructor's argument.
"""
import contextlib
import os
import pathlib
import signal
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from labhand.desktop import guard, watcher  # noqa: E402
from labhand.desktop.lines import Lines  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
PYTHON = "/usr/bin/python3"
BARE = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
UUID = "real@labhand"


class Watcher(watcher.Watcher):
    extension, monitors = True, 1

    def install_extension(self):
        if self.extension:
            super().install_extension()

    def spawn(self, argv, env=None, service=None):
        if service == "gnome-shell":
            # unsafe mode: only so that a test can press the button of the desktop's sign or open a dialog of the shell
            argv = argv + ["--unsafe-mode"] + ["--virtual-monitor", "1024x768"] * (self.monitors - 1)
        return super().spawn(argv, env, service)

    def call(self, name, path, method, *args):
        if method.endswith(".Started") and not self.extension:
            return super().call("org.gnome.Shell", "/org/gnome/Shell", "org.freedesktop.DBus.Properties.Get",
                                "org.gnome.Shell", "OverviewActive").replace("false", "true")
        return super().call(name, path, method, *args)


class Stage:
    def __init__(self, runtime, extension=True, monitors=1):
        self.p = Lines([sys.executable, str(HERE / "stage.py"), str(int(extension)), str(monitors)], BARE)
        root = pathlib.Path(runtime) / guard.FOLDER
        root.mkdir(mode=0o700, exist_ok=True)
        self.p.send({"root": str(root), "width": 1280, "height": 800, "idle_s": 1800, "video_s": 3600}, time.monotonic() + 5)
        event = self.p.wait_event(("ready", "ended"), 75)
        assert event["event"] == "ready", event
        self.state = event["state"]
        self.env = guard.environment(self.state)
        self.home = pathlib.Path(self.env["HOME"])

    def run(self, *argv):
        """Start a program in the session; returns its process id."""
        answer = self.p.ask({"op": "spawn", "argv": [str(a) for a in argv]}, 10)
        assert "pid" in answer, answer
        return answer["pid"]

    def end(self, pid):
        """End a program that `run` started."""
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    def output(self, pid):
        return self.p.ask({"op": "proc", "pid": pid}, 10)

    def shell(self, code):
        """Run JavaScript in this session's shell; `Main` is there."""
        done = subprocess.run(["/usr/bin/gdbus", "call", "--session", "-d", "org.gnome.Shell", "-o", "/org/gnome/Shell",
                               "-m", "org.gnome.Shell.Eval", code], env=self.env, capture_output=True, text=True,
                              timeout=20)
        assert done.stdout.startswith("(true"), done
        return done.stdout.strip()[7:-2]

    def close(self):
        self.p.close(30)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


if __name__ == "__main__":
    if sys.argv[1] == "1":
        watcher.EXTENSION = UUID
        watcher.SETTINGS = tuple((a, b, f"['{UUID}']" if b == "enabled-extensions" else c)
                                 for a, b, c in watcher.SETTINGS)
    watcher.TAIL = 40000
    Watcher.extension, Watcher.monitors = sys.argv[1] == "1", int(sys.argv[2])
    Watcher().run()
