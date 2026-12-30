"""Pointer, keys and clipboard on the real screen: the engine of the hidden session behind two questions that are asked
before every single input: did the user touch mouse or keyboard, and may this window get it. Runs in the helper.

How the user's input is told from ours: the shell says how long ago the last input was (IdleMonitor). Ours resets it
once, mostly within 3 ms (measured). So it is asked right after each of ours until that one has arrived; what comes later
is the user's. When our own was not seen to arrive, what comes more than 25 ms after it is. An input of the user in the
few milliseconds between ours and its arrival stays unseen; the next one does not. A thread asks every 50 ms too, for the
times in which nothing is sent, and lets go of what is held. A modifier resets the clock twice, a few milliseconds apart,
and the second time is often taken for the user's: to wait for it hides inputs of the user (docs/DESKTOP.md).
"""
import contextlib
import os
import select
import threading
import time

from gi.repository import Gio, GLib

import engine
from atspi import Fail
from real_drag import Drag, Stopped
from windows import Refuse

IDLE = "org.gnome.Mutter.IdleMonitor"
EVERY_S, MARGIN_S = 0.05, 0.025
STEP_S = 0.002
NARROW_S, ASK_S = 0.003, 0.015             # an answer that is this exact is good; how long a better one is asked for
FRESH_S = 0.005                            # so old may the answer about the user be when an input goes out
PACE_S = 0.04                              # between two inputs of ours: time in which one of the user's is seen
LAG_S = 0.15                               # so late the accessibility tree tells that a window lost the focus (up to 94 ms)
KEEP_MAX, TYPES_MAX = 8_000_000, 20        # of the user's clipboard
META_TYPES = {"TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS", "DELETE"}
ACTIVE = "refused: user active"
GONE = (Gio.DBusError.UNKNOWN_OBJECT, Gio.DBusError.UNKNOWN_METHOD, Gio.DBusError.UNKNOWN_INTERFACE)


class Watch:
    """Whether the user has touched mouse or keyboard, or halted us."""

    def __init__(self, con, target):
        self.con, self.target = con, target
        self.own = self.begun = self.user = -1e9       # our last input: sent, begun; the user's last one
        self.cleared = -1e9                # inputs up to here were waited out
        self.base, self.why, self.acting = None, "", False
        self.mutex = threading.RLock()     # held around every input, so that no look falls between it and its note
        self.let_go, self.gone = lambda: None, lambda: None
        threading.Thread(target=self._run, daemon=True).start()

    def _last(self):
        """(the earliest, the latest) time at which the last input can have been. A shell that draws answers late, and
        then the two lie so far apart that an input of the user could hide between them: it is asked again."""
        best, start = None, time.monotonic()
        while not best or time.monotonic() < start + ASK_S:        # not longer: a key may be held meanwhile
            before = time.monotonic()
            ms = self.con.call_sync(IDLE, "/org/gnome/Mutter/IdleMonitor/Core", IDLE, "GetIdletime", None, None,
                                    Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()[0]
            now = before - ms / 1000 - 0.001, time.monotonic() - ms / 1000
            if not best or now[0] > best[1] or now[1] - now[0] < best[1] - best[0]:
                best = now
            if now[1] - now[0] < NARROW_S:
                break
        return best

    def sent(self, begun):
        """An input of ours was sent just now."""
        self.begun, self.own, self.base = begun, time.monotonic(), None

    def settle(self):
        """Wait until our last input has arrived, so that the next one that is seen is the user's. Called right after it."""
        with contextlib.suppress(GLib.Error):          # the question before the next input will fail as well, and end it
            while self.base is None and time.monotonic() < self.own + MARGIN_S:
                time.sleep(STEP_S)
                early, late = self._last()
                if late >= self.begun and early <= self.own + MARGIN_S:
                    self.base = late

    def touched(self):
        """Whether an input came that is not ours."""
        limit = self.base if self.base is not None else self.own + MARGIN_S
        early, late = self._last()
        if early > max(limit, self.cleared):
            self.user = max(self.user, late)           # the latest: a more exact answer must not make it a new input
            return True
        return False

    def look(self):
        """Raises Stopped when the action must end; asked right before every input."""
        if not self.why:
            if self.target.halted():
                self.why = f"refused: halted ({self.target.why_halted()})"
            elif self.touched():
                self.why = ACTIVE
        if self.why:
            raise Stopped(self.why)

    def begin(self):
        """Before an action: refuses while the user is at the machine."""
        self.why = ""
        self.settle()
        self.touched()
        rest = self.user + self.target.idle_s - time.monotonic()
        if rest > 0:
            raise Stopped(f"{ACTIVE}; the screen is free when nobody has touched mouse or keyboard for "
                          f"{self.target.idle_s:g} s, that is in {rest:.1f} s at the earliest")
        self.cleared = self.user + 0.02
        self.look()
        self.acting = True

    def end(self):
        self.acting = False

    def _run(self):
        poll = select.poll()
        poll.register(0, 0)                # only the hang-up: the server is gone
        while True:
            time.sleep(EVERY_S)
            if poll.poll(0) and self.acting:
                self.let_go()
                os._exit(1)                # the shell removes our devices and casts with the connection
            if not self.acting or self.why:
                continue
            with contextlib.suppress(GLib.Error, Stopped), self.mutex:
                if time.monotonic() > self.own + MARGIN_S or self.target.halted():
                    self.look()
            if self.why:
                self.let_go()


class RealEngine(Drag):
    # asked right after a button or a key went down, a step of the wheel and a drop; raises when another window may have it
    landed = staticmethod(lambda: None)

    def __init__(self, connection, width, height, watch, allow, still):
        super().__init__(connection, width, height)
        self.watch, self.allow, self.still = watch, allow, still
        self.opening, self.at, self.count = False, None, 0
        self.down, self.mutex = [], watch.mutex        # what is held now
        self.coming = None                 # the combination that is being sent: ([modifiers], key)
        self.pasted, self.astray = 0, ""   # inputs before a paste; why its text was held back
        self.types, self.back = (), None   # what the clipboard offers; what was in it and is put back
        self.ours = False                  # whether what it offers comes from us; else somebody copied since
        self.cut = False                   # the user's hand ended the action before it was done
        self.done, self.partly = 0, ""     # presses, keys and steps of the wheel sent; what is told when not all were
        watch.let_go = lambda: self.let_go(cut=True)
        connection.signal_subscribe(None, engine.RD + ".Session", "Closed", None, None, 0, self._closed)
        connection.signal_subscribe(None, engine.RD + ".Session", "SelectionOwnerChanged", None, None, 0, self._owner)

    def open(self):
        self._news()
        if self.watch.target.halted():
            self._halted()
        if self.session:                   # never made anew in silence: when it is gone, the user ended it
            try:
                self._call(engine.RD, self.session, engine.PROPS, "Get", "(ss)", engine.RD + ".Session", "SessionId")
                return
            except GLib.Error as e:
                self._lost(e)
                if self.watch.target.halted():
                    self._halted()
                raise Refuse("the shell has ended the remote session, nothing was sent") from None
        self.opening = True                # no first movement and no Shift here: they would be inputs unasked for
        try:
            super().open()
        except GLib.Error as e:
            self.session = None
            raise Refuse(f"the shell gave no pointer and keyboard, nothing was sent: {e.message}") from None
        finally:
            self.opening = False

    def close(self):
        """The devices and the sign of the remote session go."""
        self._news()                       # when the user has ended it, that is known first: it is a halt
        if self.session and self.back:     # the shell keeps one type of an offer that ends: let it be the text
            text = next((t for t in self.back if t.startswith("text/plain")), None)
            if text and len(self.back) > 1:
                with contextlib.suppress(GLib.Error):
                    self._offer({text: self.back[text]})
                    self._pump(0.3, lambda: False)
        with self.mutex:
            if self.session:
                try:
                    super()._send("Stop")
                except GLib.Error as e:
                    self._lost(e)          # it had ended already, and its signal is still on the way
            self.session, self.down, self.back, self.at = None, [], None, None

    @staticmethod
    def _news():
        """Take in the signals that have come: the end of the remote session is told by one."""
        while GLib.MainContext.default().iteration(False):
            pass

    def _closed(self, *signal):
        """The shell ended the session although we did not: the user did, by the desktop's sign. That is a halt."""
        if signal[2] == self.session:
            self._gone()

    def _gone(self):
        self.session = None
        self.gone()
        self.down, self.back = [], None
        if not self.ending():
            self.watch.target.halt("the user ended the remote session on the desktop")

    def _lost(self, error):
        """The session did not answer. When the shell knows it no more, it was ended, and not by us."""
        if any(error.matches(Gio.dbus_error_quark(), code) for code in GONE):
            self._gone()
        self.session = None

    def _halted(self):
        self.watch.why = f"refused: halted ({self.watch.target.why_halted()})"
        raise Stopped(self.watch.why)

    def ending(self):
        """Whether the shell ends sessions by itself just now, as it does when the screen is locked."""
        return False

    # --- events

    def _send(self, method, signature=None, *values):
        if not method.startswith("Notify"):
            if not self.session:
                raise Refuse("the remote session was ended; nothing more was sent")
            return super()._send(method, signature, *values)
        if self.opening:
            return ()
        point = values[1:] if method == "NotifyPointerMotionAbsolute" else self.at
        release = method in ("NotifyPointerButton", "NotifyKeyboardKeysym") and not values[1]
        self._news()
        if release:
            with self.mutex:
                if values[0] not in self.down:
                    return ()              # the thread has let go of it already
                with contextlib.suppress(Stopped, GLib.Error):     # it would hide an input of the user from the next look
                    self.watch.look()
                self._cut_off(values[0])
                self.down.remove(values[0])
                self._now(method, signature, values)
            self.watch.settle()
            return ()
        time.sleep(max(0, self.watch.own + PACE_S - time.monotonic()))
        self.allow(method, values, point)
        with self.mutex:
            for _ in range(3):             # again when the second answer took so long that the first one is old
                try:
                    self.watch.look()
                except Stopped:
                    self.cut = True
                    raise
                asked = time.monotonic()
                self.still()               # the last question: a window can have opened since allow, and during the look
                if time.monotonic() < asked + FRESH_S:
                    break
            if not self.session:
                raise Refuse("the remote session was ended; nothing more was sent")
            if signature == "(ib)" or signature == "(ub)":
                self.down.append(values[0])
            self._now(method, signature, values)
            self.at, self.count = point, self.count + 1
            if method != "NotifyPointerMotionAbsolute" and (signature != "(ub)" or self.coming and values[0] == self.coming[1]):
                self.done += 1             # not for a modifier
        self.watch.settle()
        if method != "NotifyPointerMotionAbsolute":            # a button, a key or a step of the wheel
            self.landed()
        return ()

    def press(self, held, key):
        """The guard is told the whole combination: it judges it before the first modifier goes down."""
        self.coming = list(held), key
        try:
            super().press(held, key)
        finally:
            self.coming = None

    def _now(self, method, signature, values):
        begun = time.monotonic()
        try:
            super()._send(method, signature, *values)
        finally:
            self.watch.sent(begun)

    def let_go(self, cut=False):
        """Release what is held, from any thread; what cannot be released goes with the devices."""
        with self.mutex:
            self.cut = self.cut or cut and bool(self.down)
            while self.down:
                code = self.down.pop()
                button = code in engine.BUTTONS.values()
                self._cut_off(code)
                try:
                    self._now("NotifyPointerButton" if button else "NotifyKeyboardKeysym", "(ib)" if button else "(ub)",
                              (code, False))
                except GLib.Error:
                    with contextlib.suppress(GLib.Error):
                        super()._send("Stop")
                        self.session = None        # we ended it: its signal is no halt
                    return

    # --- the user's clipboard

    def _owner(self, *signal):
        if signal[2] == self.session:
            told = signal[5].unpack()[0]
            self.types, self.ours = tuple(told.get("mime-types", ((),))[0]), bool(told.get("session-is-owner"))

    def _read(self, mime, limit):
        fd, out, end = self.selection(mime), b"", time.monotonic() + 2
        try:
            os.set_blocking(fd, False)
            while time.monotonic() < end:
                GLib.MainContext.default().iteration(False)
                if select.select([fd], [], [], 0.01)[0]:
                    if not (data := os.read(fd, 65536)):
                        return out
                    out += data
                    if len(out) > limit:
                        break
        finally:
            os.close(fd)
        raise Refuse("the user's clipboard holds something that cannot be read whole and so not be put back; it is left "
                     "alone: use ui_set_text with the ref of a field")

    def _saved(self):
        """{type: content} of the user's clipboard. What could not be put back whole refuses the paste."""
        if self.back is not None and self.ours:
            return self.back               # still what we put back the last time
        types = [t for t in self.types if t not in META_TYPES]
        if len(types) > TYPES_MAX:
            raise Refuse("the user's clipboard holds too many kinds of content to put them back; it is left alone")
        out, left = {}, KEEP_MAX
        for mime in types:
            try:
                out[mime] = self._read(mime, left)
            except GLib.Error as e:
                raise Refuse(f"the user's clipboard could not be read, so it is left alone: {e.message}") from None
            left -= len(out[mime])
        return out

    def _offer(self, contents):
        self.back = contents
        super()._send("SetSelection", "(a{sv})", {"mime-types": GLib.Variant("as", list(contents))})

    def _transfer(self, *signal):
        if self.back is not None:
            self.offer = self.back.get(signal[5].unpack()[0], b"")
        elif self.count > self.pasted:     # Ctrl+V is out: the text goes to nobody but the window it is meant for
            try:
                time.sleep(LAG_S)
                self.still()
            except (Refuse, Fail) as e:
                self.offer, self.astray = b"", str(e)
        super()._transfer(*signal)

    def paste(self, text, held=(engine.CTRL,)):
        if not self.clipboard:
            super()._send("EnableClipboard", "(a{sv})", {})
            self.clipboard = True
            self._pump(0.3, lambda: self.types)        # an empty clipboard tells nothing
        self._news()                       # the user may have copied something just now
        kept, self.back = self._saved(), None
        self.pasted, self.astray = self.count, ""
        try:
            taken = super().paste(text, held)
            if self.astray:
                raise Refuse(f"{self.astray}; the text was not given out")
            return taken
        finally:
            if self.session:
                self._put_back(kept, text)

    def _put_back(self, kept, text):
        """The user's clipboard as it was, unless the user copied something else meanwhile. We answer for it as long as
        the remote session is open; after that the shell keeps its text."""
        self._pump(0.2, lambda: False)     # the shell takes over what we offered
        with contextlib.suppress(GLib.Error, Refuse):
            plain = next((t for t in self.types if t.startswith("text/plain")), None)
            if self.types and (not plain or self._read(plain, KEEP_MAX) != text.encode()):
                return
        if kept:
            self._offer(kept)
        else:
            self._offer({"text/plain;charset=utf-8": b""})     # it was empty: at least the text does not stay
        self._pump(0.3, lambda: False)
