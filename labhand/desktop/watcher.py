"""The owner of one hidden session. It is a process of its own, so that it outlives the server.

Standard input is a pipe only the server holds: when it closes, for whatever reason, the session ends and nothing
stays. One JSON object per line each way:
  in   {"width", "height", "idle_s", "video_s", "root"}         first line
       {"n", "op": "spawn", "argv"} | {"n", "op": "proc", "pid"} | {"n", "op": "used"} | {"op": "stop"}
  out  {"event": "folder", "state"} before the folder is made: who outlives this process can then remove it
       {"event": "ready", "state"} | {"event": "ended", "reason", "left"} | {"n", ...} the answer to n
"""
import ctypes
import functools
import json
import os
import secrets
import selectors
import shutil
import signal
import subprocess
import sys
import time

try:
    from . import guard, procs, videos
except ImportError:                        # run as a script
    import guard
    import procs
    import videos

START_S = 60
TAIL = 4000                                # characters kept of what a program prints
ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
BUS_CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path=%s</listen><auth>EXTERNAL</auth>%s
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>
<allow own="*"/></policy></busconfig>
"""
# without this a second WirePlumber opens the machine's real sound cards and cameras
NO_HARDWARE = """wireplumber.profiles = { main = {
  hardware.audio = disabled, hardware.bluetooth = disabled, hardware.video-capture = disabled } }
"""
EXTENSION = "hidden@labhand"               # ours, extension.js; only in the session's own data folder
SETTINGS = (("org.gnome.shell", "welcome-dialog-last-shown-version", "'999'"),
            ("org.gnome.desktop.session", "idle-delay", "uint32 0"),
            ("org.gnome.desktop.screensaver", "lock-enabled", "false"),
            ("org.gnome.desktop.interface", "enable-hot-corners", "false"),
            ("org.gnome.desktop.interface", "enable-animations", "false"),
            ("org.gnome.desktop.interface", "toolkit-accessibility", "true"),
            ("org.gnome.shell", "start-in-overview", "false"),
            ("org.gnome.shell", "enabled-extensions", f"['{EXTENSION}']"),
            ("org.gnome.shell", "disable-extension-version-validation", "true"))
_prctl = ctypes.CDLL(None).prctl


class Stop(Exception):
    """End the session; the text is the reason."""


def _end_with(watcher):
    """In a new child, before it becomes the program: it ends with the watcher, also when that ended just now."""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)      # it inherited the watcher's handler, which only notes it
    _prctl(1, signal.SIGTERM)              # PR_SET_PDEATHSIG
    if os.getppid() != watcher:            # the watcher ended before the line above: no signal will come
        os._exit(1)


class Watcher:
    def __init__(self):
        self.select = selectors.DefaultSelector()
        self.buffer, self.commands = b"", []
        self.tails, self.exits, self.services = {}, {}, {}
        self.signalled, self.state, self.env, self.lock = None, None, None, None
        self.used, self.idle_s, self.video_s = time.monotonic(), 0, 0

    # --- the loop

    def pump(self, seconds):
        """Read commands and the programs' output for up to `seconds`. Raises Stop when the session must end."""
        for key, _ in self.select.select(seconds):
            try:
                data = os.read(key.fd, 65536)
            except BlockingIOError:
                continue
            if key.data is None:
                if not data:
                    raise Stop("the server is gone")
                self.buffer += data
                *lines, self.buffer = self.buffer.split(b"\n")
                self.commands += [json.loads(line) for line in lines]
            elif data:
                self.tails[key.data] = (self.tails[key.data] + data)[-4 * TAIL:]
            else:
                self.select.unregister(key.fileobj)
                key.fileobj.close()
        self.reap()
        if self.signalled:
            raise Stop(f"the watcher got signal {self.signalled}")
        for pid, name in self.services.items():
            end = time.monotonic() + 5     # a killed shell is dead some time before its last thread is gone
            while pid not in self.exits and (st := procs.stat_of(pid)) and st[0] in "ZX" and time.monotonic() < end:
                time.sleep(0.01)
                self.reap()
            if pid in self.exits:
                raise Stop(f"{name} ended with {self.exits[pid]}: {self.tail(pid)[-300:].strip()}")

    def reap(self):
        """Collect ended children, also orphans of the programs: this process is their new parent."""
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if not pid:
                return
            if pid in self.tails:
                self.exits[pid] = os.waitstatus_to_exitcode(status)

    def tail(self, pid):
        return self.tails.get(pid, b"").decode("utf-8", "replace")[-TAIL:]

    def spawn(self, argv, env=None, service=None):
        """Start a program in the session, with its output kept here in memory and not in a file."""
        env = env or self.env
        p = subprocess.Popen(argv, env=env, cwd=env["HOME"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True,
                             preexec_fn=functools.partial(_end_with, os.getpid()))
        p.returncode = 0                   # reap() collects it, not Popen
        os.set_blocking(p.stdout.fileno(), False)
        self.tails[p.pid] = b""
        self.select.register(p.stdout, selectors.EVENT_READ, p.pid)
        if service:
            self.services[p.pid] = service
        return p.pid

    def wait(self, what, test, seconds=30):
        end = time.monotonic() + seconds
        while not test():
            if time.monotonic() > end:
                raise Stop(f"no {what} after {seconds} s")
            self.pump(0.05)

    # --- the session

    def make_folder(self, root):
        guard.private_folder(root)
        root_lock = procs.lock_folder(root)
        try:
            procs.sweep(root)
            base = root
            while os.path.lexists(base):   # the server cleans up by this name, so it must be nobody else's
                base = f"{root}/s-" + "".join(secrets.choice(ALPHABET) for _ in range(8))
            say({"event": "folder", "state": guard.new_state(base)})
            os.mkdir(base, 0o700)
            self.state = guard.new_state(base)
            self.lock = procs.lock_folder(base)
        finally:
            os.close(root_lock)
        self.env = guard.environment(self.state)
        for name in ("XDG_RUNTIME_DIR", "TMPDIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                     "XDG_STATE_HOME"):
            os.makedirs(self.env[name], 0o700)
        guard.check(self.state, self.env)

    def tool(self, *cmd):
        """The output of a short command of the distribution inside the session."""
        try:
            return subprocess.run(cmd, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=10, preexec_fn=functools.partial(_end_with, os.getpid())).stdout
        except subprocess.TimeoutExpired:
            return ""

    def call(self, name, path, method, *args):
        return self.tool("/usr/bin/gdbus", "call", "--session", "-d", name, "-o", path, "-m", method, *args)

    def owned(self, name):
        return "true" in self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                   "org.freedesktop.DBus.NameHasOwner", name)

    def install_extension(self):
        """Mutter tells nobody but its own shell where a window is, so a part of ours runs in the session's shell."""
        folder = f"{self.env['XDG_DATA_HOME']}/gnome-shell/extensions/{EXTENSION}"
        os.makedirs(folder)
        shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "extension.js"),
                        folder + "/extension.js")
        with open(folder + "/metadata.json", "w") as f:
            json.dump({"uuid": EXTENSION, "name": "labhand hidden session", "description": "Places of the windows",
                       "shell-version": ["50"]}, f)

    def start(self, width, height):
        run = self.state["runtime_dir"]
        for sock, services in (("sys", ""), ("bus", "<servicedir>/usr/share/dbus-1/services</servicedir>")):
            conf = f"{self.state['base']}/{sock}.conf"
            with open(conf, "w") as f:
                f.write(BUS_CONF % (f"{run}/{sock}", services))
            self.spawn(["/usr/bin/dbus-daemon", "--nofork", "--config-file=" + conf], service=f"the bus {sock}")
            self.wait(f"bus {sock}", lambda: os.path.exists(f"{run}/{sock}"))
        for setting in SETTINGS:
            self.tool("/usr/bin/gsettings", "set", *setting)
            self.pump(0)
        self.install_extension()
        folder = self.env["XDG_CONFIG_HOME"] + "/wireplumber/wireplumber.conf.d"
        os.makedirs(folder)
        with open(folder + "/50-no-hardware.conf", "w") as f:
            f.write(NO_HARDWARE)
        self.spawn(["/usr/bin/pipewire"], service="pipewire")
        self.wait("pipewire", lambda: os.path.exists(run + "/pipewire-0"))
        self.spawn(["/usr/bin/wireplumber"], service="wireplumber")
        env = {k: v for k, v in self.env.items() if k != "WAYLAND_DISPLAY"}
        shell = self.spawn(["/usr/bin/gnome-shell", "--headless", "--no-x11", "--wayland-display",
                            self.state["wayland_display"], "--virtual-monitor", f"{width}x{height}"], env=env,
                           service="gnome-shell")
        self.wait("gnome-shell on the bus", lambda: self.owned("org.gnome.Shell"), START_S)
        self.wait("wayland socket", lambda: os.path.exists(f"{run}/{self.state['wayland_display']}"))
        self.wait("end of the shell's own start", lambda: "true" in self.call(
            "org.gnome.Shell", "/org/labhand/Hidden", "org.labhand.Hidden.Started"))
        self.state.update(shell_pid=shell, shell_start=procs.stat_of(shell)[2], width=width, height=height)

    def answer(self, c):
        out = {"n": c.get("n")}
        if c["op"] == "stop":
            raise Stop("stopped")
        if c["op"] == "spawn":
            try:
                out["pid"] = self.spawn(c["argv"])
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                out["error"] = f"{type(e).__name__}: {e}"
        elif c["op"] == "proc":
            pid = c["pid"]
            out.update(exit=self.exits.get(pid), output=self.tail(pid), below=sorted(procs.descendants(pid)))
        self.used = time.monotonic()
        if out["n"] is not None:
            say(out)

    def serve(self):
        while True:
            while self.commands:
                self.answer(self.commands.pop(0))
            left = self.used + self.idle_s - time.monotonic()
            if left <= 0:
                raise Stop(f"nobody used it for {self.idle_s / 60:g} minutes")
            videos.tidy(videos.folder(self.state["base"]), self.video_s)
            self.pump(min(left, 0.5))

    def end(self):
        """Nothing stays: processes, mounts, files. Returns what could not be removed."""
        if not self.state:
            return {}
        procs.end_processes(self.state["id"], os.getpid(), self.reap)
        procs.remove_folder(self.state["base"])
        return procs.leftovers(self.state)

    def run(self):
        os.set_blocking(0, False)
        self.select.register(0, selectors.EVENT_READ, None)
        _prctl(36, 1, 0, 0, 0)             # PR_SET_CHILD_SUBREAPER: daemons of the programs stay below us
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda number, _frame: setattr(self, "signalled", number))
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
        reason = "?"
        try:
            while not self.commands:
                self.pump(1)
            first = self.commands.pop(0)
            self.idle_s, self.video_s = first["idle_s"], first["video_s"]
            self.make_folder(first["root"])
            self.start(first["width"], first["height"])
            say({"event": "ready", "state": self.state})
            self.used = time.monotonic()
            self.serve()
        except Stop as e:
            reason = str(e)
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the session must be removed
            reason = f"{type(e).__name__}: {e}"
        finally:
            left = self.end()
            say({"event": "ended", "reason": reason, "left": left})


def say(message):
    try:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()
    except OSError:
        pass                               # the server is gone


if __name__ == "__main__":
    Watcher().run()
