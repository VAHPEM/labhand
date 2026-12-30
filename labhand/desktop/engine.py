"""Pointer, keys and clipboard of a hidden session, over Mutter's RemoteDesktop interface. Runs in the helper.

The virtual pointer and keyboard live as long as the helper's connection to the session bus: when the helper ends or is
killed, Mutter removes them and lets go of whatever they held. Within a call everything held is let go in `finally`.
"""
import contextlib
import os
import select
import time

from gi.repository import Gio, GLib

RD, SC = "org.gnome.Mutter.RemoteDesktop", "org.gnome.Mutter.ScreenCast"
PROPS = "org.freedesktop.DBus.Properties"
BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
STEP = 0.012                               # between two events: a program must see them one after the other
NEW_DEVICE_S = 0.2                         # a program loses a click sent before it knows the new pointer
DOUBLE_S = 0.45                            # two calls must not make a double click: GTK's limit is 0.4
CTRL, SHIFT, KEY_V = 0xffe3, 0xffe1, 0x76
CALL_MS = 3000


class Late(Exception):
    """The time of the call is over; what was held has been let go."""


def way(start, goal, steps=20):
    """The points of a drag, the goal last."""
    (x1, y1), (x2, y2) = start, goal
    return [(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps) for i in range(1, steps + 1)]


class Engine:
    def __init__(self, connection, width, height):
        self.con, self.size = connection, (width, height)
        self.session = self.stream = None
        self.clicked, self.keyed = (0.0, None), -99.0      # when and where the last click was; when the last key
        self.offer, self.served, self.failed, self.clipboard = b"", 0, None, False

    # --- the session

    def _call(self, name, path, interface, method, signature=None, *values):
        body = GLib.Variant(signature, values) if signature else None
        out = self.con.call_sync(name, path, interface, method, body, None, Gio.DBusCallFlags.NO_AUTO_START, CALL_MS,
                                 None)
        return out.unpack() if out else ()

    def _send(self, method, signature=None, *values):
        return self._call(RD, self.session, RD + ".Session", method, signature, *values)

    def open(self):
        """Make the virtual pointer and keyboard, once; a session that the shell has closed is made anew."""
        if self.session:
            try:
                self._call(RD, self.session, PROPS, "Get", "(ss)", RD + ".Session", "SessionId")
                return
            except GLib.Error:
                self.session = None
        self.clipboard = False
        self.session = self._call(RD, "/org/gnome/Mutter/RemoteDesktop", RD, "CreateSession")[0]
        try:
            name = self._call(RD, self.session, PROPS, "Get", "(ss)", RD + ".Session", "SessionId")[0]
            cast = self._call(SC, "/org/gnome/Mutter/ScreenCast", SC, "CreateSession", "(a{sv})",
                              {"remote-desktop-session-id": GLib.Variant("s", name)})[0]
            # absolute positions are told in a stream; nobody reads this one, so it costs no picture
            self.stream = self._call(SC, cast, SC + ".Session", "RecordMonitor", "(sa{sv})", "", {})[0]
            self.con.signal_subscribe(None, RD + ".Session", "SelectionTransfer", self.session, None, 0,
                                      self._transfer)
            self._send("Start")
            self.move(self.size[0] - 2, self.size[1] // 2)      # away from the corners, and from most widgets
            with self.holding([SHIFT]):
                pass
        except BaseException:
            self.close()
            raise
        time.sleep(NEW_DEVICE_S)

    def close(self):
        """Mutter removes the devices with the session, and lets go of what they held."""
        if self.session:
            with contextlib.suppress(GLib.Error):
                self._send("Stop")
        self.session = None

    # --- events

    def _event(self, kind, code, down):
        if kind == "button":
            self._send("NotifyPointerButton", "(ib)", code, down)
        else:
            self._send("NotifyKeyboardKeysym", "(ub)", code, down)

    @contextlib.contextmanager
    def holding(self, codes, kind="key"):
        """Hold keys or buttons for the time of the block. Whatever happens in it, they are let go."""
        mine = []
        try:
            for code in codes:
                mine.append((kind, code))
                self._event(kind, code, True)
                time.sleep(STEP)
            yield
        finally:
            broken = False
            for one in reversed(mine):
                try:
                    self._event(*one, False)
                except GLib.Error:
                    broken = True
            if broken:                     # only the end of the devices is sure to let go now
                self.close()

    def move(self, x, y):
        self._send("NotifyPointerMotionAbsolute", "(sdd)", self.stream, float(x), float(y))

    def apart(self, x, y):
        """Wait until a click here cannot be taken for the second one of a double click."""
        when, where = self.clicked
        if where and abs(where[0] - x) < 20 and abs(where[1] - y) < 20:
            time.sleep(max(0, when + DOUBLE_S - time.monotonic()))

    def click(self, x, y, button, count, check=None):
        """`check` is called while the button is down for the first time; when it raises, there is no click."""
        try:
            for i in range(count):
                with self.holding([BUTTONS[button]], "button"):
                    if check and not i:
                        check()
                time.sleep(STEP)
        finally:
            self.clicked = (time.monotonic(), (x, y))

    def drag(self, start, goal, end, still):
        """Press at `start`, where the pointer is already, move in steps, let go. `still` is called just before that."""
        with self.holding([BUTTONS["left"]], "button"):
            try:
                time.sleep(0.05)
                for x, y in way(start, goal):
                    if time.monotonic() > end:
                        raise Late("the time was over in the middle of the drag; the button was let go there")
                    self.move(x, y)
                    time.sleep(STEP)
                time.sleep(0.1)            # the target must have accepted the offer before the drop
                still()
            except Exception as error:
                self.give_up(error)
                raise

    def give_up(self, error):
        """A drag failed, and the button is let go next. Here that happens where the pointer is."""

    def scroll(self, down, right, end):
        for axis, clicks in ((0, down), (1, right)):
            for _ in range(abs(clicks)):
                if time.monotonic() > end:
                    raise Late("the time was over in the middle of the scrolling")
                self._send("NotifyPointerAxisDiscrete", "(ui)", axis, 1 if clicks > 0 else -1)
                time.sleep(STEP)

    def press(self, held, key):
        with self.holding(held), self.holding([key]):
            pass
        time.sleep(STEP)
        self.keyed = time.monotonic()

    # --- the clipboard

    def selection(self, mime):
        """A pipe with what the clipboard holds. The shell ends a read a moment after the reader has seen its end, and
        refuses the next one until then (27 of 11529 times): it is asked again."""
        end = time.monotonic() + 1
        while True:
            try:
                answer, fds = self.con.call_with_unix_fd_list_sync(
                    RD, self.session, RD + ".Session", "SelectionRead", GLib.Variant("(s)", (mime,)), None, 0, CALL_MS,
                    None, None)
                return fds.get(answer.unpack()[0])
            except GLib.Error as e:
                if time.monotonic() > end or not e.matches(Gio.dbus_error_quark(), Gio.DBusError.LIMITS_EXCEEDED):
                    raise
                time.sleep(0.005)

    def _transfer(self, *signal):
        """A program reads the clipboard: write the text into the pipe it gets. One that does not read is given up."""
        serial = signal[5].unpack()[1]
        fd = None
        try:
            answer, fds = self.con.call_with_unix_fd_list_sync(
                RD, self.session, RD + ".Session", "SelectionWrite", GLib.Variant("(u)", (serial,)), None, 0, CALL_MS,
                None, None)
            fd = fds.get(answer.unpack()[0])
            os.set_blocking(fd, False)
            data, end = self.offer, time.monotonic() + 2
            while data:
                if not select.select([], [fd], [], max(0, end - time.monotonic()))[1]:
                    raise OSError("the program did not read the clipboard")
                data = data[os.write(fd, data):]
            os.close(fd)
            fd = None
            self._send("SelectionWriteDone", "(ub)", serial, True)
            self.served += 1
        except (OSError, GLib.Error) as e:
            self.failed = str(e)
            if fd is not None:
                os.close(fd)
            with contextlib.suppress(GLib.Error):
                self._send("SelectionWriteDone", "(ub)", serial, False)

    def _pump(self, seconds, test):
        context, end = GLib.MainContext.default(), time.monotonic() + seconds
        while not test():
            if time.monotonic() > end:
                return False
            if not context.iteration(False):
                time.sleep(0.002)
        return True

    def paste(self, text, held=(CTRL,)):
        """Offer the text on the session's clipboard and press Ctrl+V. True when a program then read it. The offer
        is taken back afterwards: its owner must wait for questions, and the helper does not. The shell keeps a copy of
        the text, as it does for any program that ends, until something else is copied or the session is over."""
        self.offer, self.failed, before = text.encode(), None, self.served
        types = GLib.Variant("as", ["text/plain;charset=utf-8", "UTF8_STRING", "text/plain"])
        if not self.clipboard:             # once: Mutter 50 takes no second one, not even after DisableClipboard
            self._send("EnableClipboard", "(a{sv})", {})
            self.clipboard = True
        try:
            self._send("SetSelection", "(a{sv})", {"mime-types": types})
            # the shell itself reads every new offer at once; only a request after Ctrl+V is the program's
            self._pump(0.3, lambda: self.served > before)
            before = self.served
            self.press(list(held), KEY_V)
            taken = self._pump(2, lambda: self.served > before or self.failed) and not self.failed
            seen = [self.served, time.monotonic()]

            def quiet():                   # some programs read it twice
                if seen[0] != self.served:
                    seen[:] = self.served, time.monotonic()
                return time.monotonic() - seen[1] > 0.1
            self._pump(1, quiet)
            return taken
        finally:
            self.offer = b""
            with contextlib.suppress(GLib.Error):
                self._send("SetSelection", "(a{sv})", {})      # without a type: the offer is taken back
