"""Where the user's real session is, who uses it now, and whether it is halted. Standard library only: the server, the
helper and the user's own command import it.

The place is told by the user id alone, never by an environment variable or an option: whoever calls the server cannot
lead it to another session. Tests give another place by the constructor's argument (`Target`). In a test run BLOCK is
set, which can only close the way to the real session, never open one.
"""
import fcntl
import json
import os
import pwd
import re
import stat

try:
    from . import guard, procs
except ImportError:                        # run as a script by the system's Python
    import guard
    import procs

BLOCK = "LABHAND_REAL_BLOCKED"             # set: nothing of ours connects to the user's own session
STATE = ".local/state/labhand-desktop-real"        # below the home folder; the extension writes there too
SHELL = "/usr/bin/gnome-shell"
IDLE_S = 5.0                               # so long nobody may have touched mouse or keyboard before we act
_BUS = re.compile(r"unix:(?:path|abstract)=([A-Za-z0-9_./-]+)(,guid=[0-9a-fA-F]+)?")


class Target:
    """One logged-in session: its bus, its folders, the program that must be its shell."""

    def __init__(self, bus, runtime_dir, home, shell=SHELL, idle_s=IDLE_S):
        self.bus, self.runtime_dir, self.home, self.shell, self.idle_s = bus, runtime_dir, home, shell, idle_s
        self.folder = os.path.join(home, STATE)

    def told(self):
        """For the helper's command line."""
        return json.dumps([self.bus, self.runtime_dir, self.home, self.shell, self.idle_s])

    # --- the halt: a file, so that it holds for every server and also after a restart

    def halted(self):
        return os.path.lexists(self.folder + "/halt")

    def halt(self, why):
        self.make_folder()
        with open(self.folder + "/halt", "w") as f:
            f.write(why + "\n")

    def resume(self):
        """Only the user's command calls this. Whether there was a halt."""
        try:
            os.unlink(self.folder + "/halt")
        except FileNotFoundError:
            return False
        return True

    def why_halted(self):
        try:
            with open(self.folder + "/halt") as f:
                return " ".join(f.read(200).split()) or "by the user"
        except OSError:
            return "by the user"

    def make_folder(self):
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        guard.private_folder(self.folder)


def users_own(idle_s=IDLE_S):
    """The session of the user who runs this server."""
    if os.environ.get(BLOCK):
        raise guard.Refused("the way to the user's own session is blocked in a test run")
    run = f"/run/user/{os.getuid()}"
    if not os.path.exists(run + "/bus"):
        raise guard.Refused("nobody is logged in to a desktop here: there is no session bus")
    return Target(f"unix:path={run}/bus", run, pwd.getpwuid(os.getuid()).pw_dir, idle_s=idle_s)


def check_address(target, address, env):
    """Refuse a bus address outside the session's own runtime folder, and in a test run the user's own."""
    found = _BUS.fullmatch(address) if isinstance(address, str) else None
    path = found and found[1]
    if not path or address.startswith("unix:abstract") or not path.startswith(target.runtime_dir + "/") \
            or os.path.realpath(path) != path:
        raise guard.Refused("a bus address leads out of the session")
    own = f"/run/user/{os.getuid()}"       # the tests' hidden sessions lie below it too, in a folder of their own
    if env.get(BLOCK) and (target.runtime_dir == own or path == own + "/bus" or path.startswith(own + "/at-spi/")):
        raise guard.Refused("the way to the user's own session is blocked in a test run")
    try:
        st = os.lstat(path)
    except OSError as e:
        raise guard.Refused(f"no session bus: {e.strerror}") from None
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
        raise guard.Refused("the session bus is not the user's own")
    return address


class Lock:
    """One server at a time acts on the real screen. It goes with the process that holds it."""

    def __init__(self, target):
        self.target, self.fd, self.path = target, None, target.folder + "/lock"

    def take(self):
        """"" when it is ours now, else who has it."""
        if self.fd is not None:
            if self._in_place(self.fd):
                return ""
            self.free()                    # somebody deleted the file: whoever comes next would make another one
        for _ in range(5):
            self.target.make_folder()
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                who = os.read(fd, 300).decode("utf-8", "replace").strip()
                os.close(fd)
                return who or "another labhand-desktop server"
            if self._in_place(fd):
                os.ftruncate(fd, 0)
                os.write(fd, _server().encode())
                self.fd = fd
                return ""
            os.close(fd)                   # it was deleted between the two calls
        return "somebody who deletes its lock again and again"

    def _in_place(self, fd):
        try:
            return os.path.samestat(os.fstat(fd), os.stat(self.path))
        except OSError:
            return False

    def free(self):
        if self.fd is not None:
            os.ftruncate(self.fd, 0)
            os.close(self.fd)
            self.fd = None


def _server():
    """The server above this helper and the program that started it, by name and id only: a command line may hold
    secrets."""
    def name(pid):
        try:
            with open(f"/proc/{pid}/comm") as f:
                return f.read().strip()
        except OSError:
            return "?"
    server = os.getppid()
    above = (procs.stat_of(server) or ("", 0, 0))[1]
    return f"the labhand-desktop server with pid {server}, started by {name(above)!r} (pid {above})"
