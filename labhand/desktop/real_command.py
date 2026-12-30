"""The user's own command for the real screen: labhand-desktop-real install | status | remove | halt | resume.

Only the user runs it. The server has no tool for any of it and never calls it. It needs no root: the extension goes into
the user's own data folder, and GNOME loads it at the next login.
"""
import argparse
import ast
import json
import os
import shutil
import subprocess
import sys

from . import guard, real_target

UUID = "real@labhand"
HERE = os.path.dirname(os.path.abspath(__file__))
METADATA = {"uuid": UUID, "name": "labhand on this screen", "shell-version": ["50"],
            "description": "Tells labhand where the windows are and lets it place them. Super+Ctrl+Escape halts labhand. "
                           "Remove it with: labhand-desktop-real remove"}
SCHEMA = "org.gnome.shell"


class Home:
    """The folders and the settings of one user; tests give another home folder and environment."""

    def __init__(self, home, env):
        self.home, self.env = home, env
        self.folder = os.path.join(env.get("XDG_DATA_HOME") or home + "/.local/share", "gnome-shell/extensions", UUID)
        self.target = real_target.Target("", "", home)

    def _settings(self, *words):
        try:
            done = subprocess.run(["/usr/bin/gsettings", *words], env=self.env, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise guard.Refused(f"gsettings did not run: {type(e).__name__}") from None
        if done.returncode:
            raise guard.Refused(f"gsettings: {done.stderr.strip()[:300]}")
        return done.stdout.strip()

    def names(self, key):
        """The extensions in a list of the shell's settings."""
        value = ast.literal_eval(self._settings("get", SCHEMA, key).removeprefix("@as "))
        return [name for name in value if isinstance(name, str)]

    def _put(self, key, names):
        if names:
            self._settings("set", SCHEMA, key, "[" + ", ".join(map(repr, names)) + "]")
        else:
            self._settings("reset", SCHEMA, key)

    def install(self):
        self.names("enabled-extensions")   # what cannot be read is not changed, and then nothing is copied either
        os.makedirs(self.folder, exist_ok=True)
        shutil.copyfile(os.path.join(HERE, "extension.js"), self.folder + "/extension.js")
        with open(self.folder + "/metadata.json", "w") as f:
            json.dump(METADATA, f)
        if UUID in (off := self.names("disabled-extensions")):
            self._put("disabled-extensions", [n for n in off if n != UUID])
        if UUID not in (on := self.names("enabled-extensions")):
            self._put("enabled-extensions", [*on, UUID])
        return ["installed and enabled; log out and in again, then GNOME loads it",
                "halt labhand at any time with Super+Ctrl+Escape, `labhand-desktop-real halt`, or the desktop's own sign",
                *(["extensions are switched off as a whole in GNOME: turn them on in the program Extensions"]
                  if self._settings("get", SCHEMA, "disable-user-extensions") == "true" else []),
                *(["a halt is in force and still holds: `labhand-desktop-real resume` clears it"]
                  if self.target.halted() else [])]

    def remove(self):
        said = []
        for key in ("enabled-extensions", "disabled-extensions"):
            if UUID in (names := self.names(key)):
                self._put(key, [n for n in names if n != UUID])
        if os.path.lexists(self.folder):
            shutil.rmtree(self.folder)
        if os.path.lexists(self.target.folder):
            lock = real_target.Lock(self.target)
            who = lock.take()
            for name in os.listdir(self.target.folder):
                if name != "halt" and not (who and name == "lock"):    # a halt ends by `resume` only, whatever runs
                    os.unlink(os.path.join(self.target.folder, name))
            lock.free()
            if who:                        # without its lock a second server could act beside it
                said.append(f"the screen is in use by {who}, so its lock stays in {self.target.folder}: "
                            "run remove again when that server has ended")
            if self.target.halted():
                said.append(f"a halt is in force and stays in {self.target.folder}: `labhand-desktop-real resume` clears "
                            "it, and remove after that leaves nothing")
            elif not who:
                os.rmdir(self.target.folder)
        return ["removed: GNOME unloads it at once, and its halt key works no longer; `labhand-desktop-real halt` "
                "still does", *said]

    def status(self):
        there = os.path.exists(self.folder + "/extension.js")
        same = there and _content(self.folder + "/extension.js") == _content(os.path.join(HERE, "extension.js"))
        return [f"extension: {'installed' if there else 'not installed'}"
                + ("" if same or not there else ", of another version: run install again"),
                f"enabled: {'yes' if UUID in self.names('enabled-extensions') else 'no'}",
                f"running in the shell: {'yes' if os.path.exists(self.target.folder + '/key') else 'no'}",
                f"halted: {self.target.why_halted() if self.target.halted() else 'no'}"]

    def halt(self):
        self.target.halt("by the user's command")
        return ["halted: labhand does nothing on this screen until `labhand-desktop-real resume`"]

    def resume(self):
        return ["the halt is over" if self.target.resume() else "there was no halt"]


def _content(path):
    with open(path, "rb") as f:
        return f.read()


def users_home():
    if os.environ.get(real_target.BLOCK):
        raise guard.Refused("the way to the user's own home folder is blocked in a test run")
    import pwd
    return Home(pwd.getpwuid(os.getuid()).pw_dir, dict(os.environ))


def main():
    parser = argparse.ArgumentParser(prog="labhand-desktop-real", allow_abbrev=False,
                                     description="labhand on the desktop that you are logged in to")
    parser.add_argument("what", choices=("install", "status", "remove", "halt", "resume"),
                        help="install, show or remove labhand's shell extension; halt labhand on this screen; resume")
    what = parser.parse_args().what
    try:
        print("\n".join(getattr(users_home(), what)()))
    except (guard.Refused, OSError, ValueError, SyntaxError) as e:
        print(f"not done: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
