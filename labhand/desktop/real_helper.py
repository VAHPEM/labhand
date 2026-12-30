"""Runs beside the user's own session under the system's Python: the helper of the real screen.

One process and one connection to each bus for as long as the server lives. Before each request it looks whether the
screen is locked, halted or used by another server, how fast the accessibility bus answers, and which level there is.
It ends with the server: a thread sees the pipe close, also in the middle of a drag.
"""
import contextlib
import json
import os
import sys
import time

from gi.repository import GLib

import guard
import real_guard
import real_screen
import real_target
from atspi import REGISTRY, Bus, Fail, apps, chosen, connect, walk
from helper import OPS, Helper, No, quote, say
from real_engine import Watch
from real_gestures import RealGestures
from real_window import Whole
from windows import Refuse

ACTING = ("act", "set_text", "click", "drag", "scroll", "key", "type", "window_do")
READING = ("tree", "find", "screenshot")
SHARE_S = 60                               # unused for so long, the screen is free for another server
DAEMON = ("org.freedesktop.DBus", "/org/freedesktop/DBus")


class RealHelper(Helper):
    def __init__(self, target, prefix):
        self.target, self.prefix, self.refs, self.known, self.withheld = target, prefix, {}, {}, []
        self.check()
        self.session = session = Bus(connect(real_target.check_address(target, target.bus, os.environ)))
        end = time.monotonic() + 15
        pid = session.one(end, DAEMON, DAEMON[0], "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
        for name in ("org.gnome.Mutter.RemoteDesktop", "org.gnome.Mutter.ScreenCast", "org.gnome.Mutter.IdleMonitor"):
            if session.one(end, DAEMON, DAEMON[0], "GetConnectionUnixProcessID", "(s)", name) != pid:
                raise guard.Refused(f"{name} is not the shell's")
        if os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)") != target.shell:
            raise guard.Refused("the shell on this bus is not GNOME's")
        self.shell = pid
        address = session.con.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0,
                                        10000, None).unpack()[0]
        self.bus = Bus(connect(real_target.check_address(target, address, os.environ)))
        # Chromium and Electron tell which of their windows is active only once somebody asked for such an event
        with contextlib.suppress(Fail):
            self.bus.one(time.monotonic() + 3, (REGISTRY[0], "/org/a11y/atspi/registry"), REGISTRY[0], "RegisterEvent",
                         "(sass)", "window:activate", [], "")
        self.lock, self.watch, self.used = real_target.Lock(target), Watch(session.con, target), 0.0
        self.monitors = real_screen.monitors(session, end)
        self.state = {"width": self.monitors[0][2], "height": self.monitors[0][3]}
        self.tree_screen = real_screen.TreeScreen(self.bus, self.monitors[0][2:4])
        self.gestures = RealGestures(self, self.tree_screen)
        self.gestures.engine.ending = lambda: real_screen.locked(session.con)

    def check(self):
        """Before a picture: PipeWire is looked for in this session's folder."""
        if os.environ.get("XDG_RUNTIME_DIR") != self.target.runtime_dir or "PIPEWIRE_REMOTE" in os.environ:
            raise guard.Refused("the environment is not the session's")

    def trees(self, app, end, hidden=False):
        """Without the texts of password managers and the keyring: of them only the program is told."""
        everything = apps(self.bus, end)
        roots = chosen(everything, app)
        if app and not roots:
            raise No(f"no program with {app!r} in its name is open")
        why = {a.key: "" if a.pid == self.shell else self.gestures.programs.refused(a.pid) for a in roots}
        self.withheld = [a for a in roots if real_guard.keeps_secrets(why[a.key], a.name)]
        roots = [a for a in roots if a not in self.withheld]
        off, complete = walk(self.bus, roots, end, hidden)
        return roots, off, complete and not self.bus.silent

    def tree(self, q, end):
        out = super().tree(q, end)
        lines = [f"program {quote(a.name)} pid {a.pid}: withheld" for a in self.withheld]
        return {**out, "tree": "\n".join(filter(None, [out["tree"], *lines]))}

    def find(self, q, end):
        out = super().find(q, end)
        return {**out, "withheld": [f"{a.name} (pid {a.pid})" for a in self.withheld]} if self.withheld else out

    # --- before a request

    def level(self, end):
        """With the extension or without it, as it is now: the user may have turned it on or off."""
        self.monitors = real_screen.monitors(self.session, end)
        screen = real_screen.ShellScreen(self.session, self.monitors[0][2:4], self.watch, self.target.folder + "/key")
        try:
            screen.hello(min(end, time.monotonic() + 2))
        except (Fail, OSError):
            screen = self.tree_screen
            screen.size = self.monitors[0][2:4]
        self.gestures.use(screen, self.monitors)
        return screen

    def gate(self, q, end):
        """Raises when this request may not run; returns what to add to its answer."""
        op = q.get("op")
        if self.target.halted():
            raise Refuse(f"refused: halted ({self.target.why_halted()}); only the user ends the halt, with "
                         "`labhand-desktop-real resume`")
        if real_screen.locked(self.session.con):
            raise Refuse("the screen is locked")
        if op not in ACTING + READING:
            raise Refuse("the real screen does not offer that")
        note, took = {}, real_screen.slowness(self.bus, end)
        if took is None and op != "screenshot":
            raise Refuse("the accessibility bus does not answer")
        if took and took > real_screen.SLOW_S:
            note["accessibility"] = f"slow: {took:.1f} s for one question"
        screen = self.level(end)
        if op in ACTING:
            self._may_act(q, screen, end)
        return note

    def _may_act(self, q, screen, end):
        if who := self.lock.take():
            raise Refuse(f"the real screen is in use by {who}")
        self.used = time.monotonic()
        if why := screen.desktop(end):
            raise Refuse(f"{why}: nothing is done while it is there")
        self.gestures.start(end, {w["id"] for w in screen.windows(end)})
        self.watch.begin()
        if q["op"] in ("act", "set_text"):
            self._may_touch(q["ref"], q["op"] == "set_text", end)
            self.watch.look()

    def _may_touch(self, ref, text, end):
        """The accessibility layer acts in a window that is not in front too, so the node itself is judged."""
        node, g = self.node(ref, end), self.gestures
        chain = g.places.chain(node, end)
        if why := g.owners_refused({n.key[0] for n in chain}, end):
            raise Refuse(f"the program {node.app!r} is never touched: {why}")
        if (why := real_guard.secret_field(node)) and (text or "cannot be told" not in why):
            raise Refuse(f"this {node.role} is never touched: {why}")
        top = chain[-1]
        if why := real_guard.by_title(top.name, "dialog" if top.role in ("dialog", "alert") else "window"):
            raise Refuse(f"the window {top.name[:80]!r} is never touched: {why}")
        if over := g.blocked_by_dialog(node, end):
            raise Refuse(f"the dialog {over['title'][:80]!r} of this program is open and must be answered first")
        if not text:                       # an action can press the button of a password dialog
            look = Whole(self.bus, [top], end)
            if why := g.owners_refused(look.owners(), end):
                raise Refuse(f"the window {top.name[:80]!r} is never touched: {why}")
            g.no_login({"title": top.name, "id": "by ref"}, end, {n.key for n in chain}, look)

    # --- a request

    def ask(self, q):
        end, op, engine = time.monotonic() + q["seconds"], q.get("op"), self.gestures.engine
        self.bus.silent.clear()
        self.session.silent.clear()
        engine.count, engine.cut, engine.partly, engine.dropped = 0, False, "", ""
        try:
            if op == "real_status":
                return {"ok": True, "status": "confirmed", "reason": "", **self.status(end)}
            note = self.gate(q, end)
            answer = {**super().ask(q), **note}
        except (No, Refuse) as e:
            answer = {"ok": False, "status": e.status, "reason": str(e)}
        except (Fail, GLib.Error, guard.Refused, OSError, LookupError) as e:
            why = "it did not answer in time" if getattr(e, "kind", "") == "slow" else f"{type(e).__name__}: {e}"
            sent = "" if engine.count else ", nothing was sent"
            answer = {"ok": False, "status": "refused", "reason": f"the session could not be asked{sent}: {why}"}
            if not engine.count and self._locked():        # it came between the look at the start and the first input
                answer["reason"] = "the screen is locked, nothing was sent"
        finally:
            self.watch.end()
            engine.let_go()                # nothing is held between two requests, whatever happened
        return self._ended(answer, engine) if op in ACTING else answer

    def _locked(self):
        """Whether the lock is why something failed: with it the shell turns the extension off."""
        return not self.session.con.is_closed() and real_screen.locked(self.session.con)

    def _ended(self, answer, engine):
        """What the user's hand, or a refusal in the middle, means for the answer. Whatever it is: that something may have
        been dropped is told, once."""
        dropped = engine.dropped and f"; {engine.dropped}"
        sent = f"; {engine.count} inputs had been sent by then, and everything held was let go" if engine.count else ""
        if engine.partly and not answer["ok"]:
            sent, answer = f"; {engine.partly}{sent}", {**answer, "status": "refused"}
        if engine.count and not answer["ok"] and self.target.halted():
            self.watch.why, engine.cut = f"refused: halted ({self.target.why_halted()})", True
        if engine.cut:
            return {"ok": False, "status": "refused", "reason": (self.watch.why or "refused: user active") + dropped + (
                sent or "; nothing was sent"), "inputs": engine.count}
        if engine.count and not answer["ok"] and self._locked():
            return {**answer, "status": "refused", "reason": f"the screen is locked: the action ended there{dropped}{sent}",
                    "inputs": engine.count}
        if not answer["ok"] and engine.dropped not in answer["reason"]:
            answer = {**answer, "reason": answer["reason"] + dropped}
        if self.watch.why and answer["ok"]:
            note = f"{self.watch.why.removeprefix('refused: ')} after the last input"
            return {**answer, "reason": "; ".join(filter(None, [answer["reason"], note]))}
        if not answer["ok"] and answer["status"] == "refused" and engine.count:
            return {**answer, "reason": answer["reason"] + sent, "inputs": engine.count}
        return answer

    def status(self, end):
        """What desktop_status says of the real screen. It works while the screen is locked or halted too."""
        out = {"halted": self.target.why_halted() if self.target.halted() else "",
               "locked": real_screen.locked(self.session.con), "idle_seconds": self.target.idle_s}
        if out["halted"] or out["locked"]:
            return out
        took = real_screen.slowness(self.bus, end)
        out["accessibility"] = "no answer" if took is None else f"slow: {took:.1f} s" if took > real_screen.SLOW_S \
            else "ok"
        screen = self.level(end)
        blind = took is None and not screen.extension  # only the accessibility bus could tell, and it does not answer
        out.update(extension=screen.extension, monitors=len(self.monitors), width=screen.size[0], height=screen.size[1],
                   desktop="cannot be told" if blind else screen.desktop(end))
        out["halt_key"] = "Super+Ctrl+Escape" if screen.halt_key else "none"
        out["windows"] = [] if blind else self.gestures.rows(end)
        return out

    def rest(self):
        """Called between requests: gives the screen back when nobody uses it. The sign of the session goes too."""
        if self.used and time.monotonic() - self.used > SHARE_S:
            self.used = 0.0
            self.gestures.engine.close()
            self.lock.free()


OPS.update(tree=RealHelper.tree, find=RealHelper.find)     # this process answers for the real screen only


def serve(helper):
    """Answer requests; between them the loop runs, because the user's clipboard may be asked of us."""
    context, buffer, over = GLib.MainContext.default(), bytearray(), []

    def readable(fd, condition):
        data = os.read(fd, 65536)
        buffer.extend(data)
        if not data:
            over.append(True)
        return bool(data)
    GLib.unix_fd_add_full(0, 0, GLib.IOCondition.IN | GLib.IOCondition.HUP, readable)
    GLib.timeout_add(1000, lambda: helper.rest() or True)
    while not over:
        context.iteration(True)
        while (at := buffer.find(b"\n")) >= 0:
            q = json.loads(bytes(buffer[:at]))
            del buffer[:at + 1]
            say({"n": q.get("n"), **helper.ask(q)})
        if helper.session.con.is_closed() or helper.bus.con.is_closed():
            break                          # the user logged out; the server starts another helper when asked again
    with contextlib.suppress(GLib.Error):
        helper.gestures.engine.close()


def main():
    try:
        bus, runtime_dir, home, shell, idle_s = json.loads(sys.argv[1])
        helper = RealHelper(real_target.Target(bus, runtime_dir, home, shell, idle_s), sys.argv[2])
    except Exception as e:  # noqa: BLE001
        say({"event": "refused", "reason": str(e) or type(e).__name__})
        return 1
    say({"event": "ready"})
    serve(helper)
    return 0


if __name__ == "__main__":
    sys.exit(main())
