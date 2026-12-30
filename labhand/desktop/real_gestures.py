"""The requests of gestures.py and windows.py on the real screen, with the guard before every input. Runs in the helper.

`allow` is asked by the engine right before each input, not once per call: a terminal or a dialog can come to the front
between two keys. It looks at the window that gets this input, the program of that window, and the field with the focus.
"""
import contextlib
import time

import engine
import keys
import real_guard
import real_screen
import real_window
from atspi import WHOLE_MAX, Fail, Node, _read
from gestures import NO_WINDOW, Gestures
from place import Places
from real_engine import RealEngine
from windows import Refuse, listed

ONE_SCREEN = ("pointer actions are off with more than one monitor or a scaled one: that has not been tested; "
              "ui_act, ui_set_text and keys work")


UNREAD = (f"it could not be read whole (up to {WHOLE_MAX} parts in a few seconds), so it may hold a password field; "
          "a shorter page or the hidden screen helps")
READ_S = 4                                 # for one window as a whole
PRESS_S = 0.6
HELD_S = 1                                 # for the one question to the field with the focus while a modifier is held
ALT = 0xffe9
PRESSES = {0xff0d, 0xff8d, 0xfe34, 0x20, 0xff80}       # Return (three of them) and the space bar (two)


class RealGestures(real_window.Moment, Gestures):
    def __init__(self, helper, screen):
        self.helper, self.bus, self.state, self.screen = helper, helper.bus, helper.state, screen
        self.places = Places(self.bus, screen)
        self.engine = RealEngine(helper.session.con, *screen.size, helper.watch, self.allow, self.still)
        self.engine.landed, self.engine.free, self.engine.look_along = self.landed, self.free, self.look_along
        self.engine.came = self.came
        self.programs = real_guard.Programs(helper.shell)
        self.pids = {}                     # of the connections on the accessibility bus
        self.raised, self.busy = None, False
        self.monitors, self.judged = (), None      # the window that was looked at, and the point, for `still`
        self.start(0, set())

    def use(self, screen, monitors):
        """The level and the monitors as they are at this request."""
        if type(screen) is not type(self.screen):
            self.places = Places(self.bus, screen)
        self.screen = self.places.screen = screen
        self.monitors, self.engine.size = monitors, screen.size

    def start(self, end, there):
        """A new request: `there` are the windows before it."""
        self.end, self.before, self.expected, self.holder, self.looked = end, there, None, None, None
        self.sure = None                   # the window that was judged for the combination that is being sent
        self.pressed = None                # the window in which a button went down, and the point
        self.listed = there                # the windows at the last look
        self.meant = None                  # the window at the point when the request began to send; {} when not told

    # --- the guard

    def refused(self, pid):
        """Why nothing may be done in the windows of this process now, or ""."""
        return self.programs.refused(pid) or real_guard.chooser_open(self.helper.session, pid)

    def never(self, window):
        """Why this window is never touched, or ""."""
        return self.refused(window["pid"]) or real_guard.by_title(window["title"], window["kind"])

    def check_window(self, window):
        if why := self.never(window):
            raise Refuse(f"the window {self._title(window, why)} ({window['id']}) is never touched: {why}")

    def _title(self, window, why):
        return "(title withheld)" if real_guard.keeps_secrets(why, window["name"]) else repr(window["title"][:80])

    def owners_refused(self, names, end):
        """Why one of these connections belongs to a program that is never touched, or "": a part of a window can be made
        by another process than the window."""
        for name in names:
            if name not in self.pids:
                try:
                    self.pids[name] = self.places.pid(Node((name, ""), ""), end)
                except Fail:
                    return "a part of it belongs to a process that cannot be identified"
            if why := self.refused(self.pids[name]):
                return why
        return ""

    def whole(self, window, end):
        """The window read as a whole. Raises when one of its owners is refused, or when it cannot be read. That can take
        seconds, in which a key of the user would be taken together with what we hold: never while something is held."""
        if self.engine.down:
            raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) would have to be read again while a key or "
                         "a button is held: the action ended there")
        frames = real_window.frames_of(self.bus, window["pid"], end)
        if len(frames) > 1:
            frames = [f for f in frames if self._is(f, window, end)] or frames
        look = real_window.Whole(self.bus, frames, min(end, time.monotonic() + READ_S))
        if why := self.owners_refused(look.owners(), end):
            raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) is never touched: {why}")
        if not frames:
            raise Refuse(f"the program of the window {window['title'][:80]!r} is not on the accessibility bus, so it "
                         "cannot be told whether it holds a password field")
        return look

    def no_login(self, window, end, keys=(), look=None):
        """Raises when a press in this window, at a node with these keys, could answer a question for a password."""
        look = look or self.whole(window, end)
        if not look.complete:
            raise Refuse(f"nothing is pressed in the window {window['title'][:80]!r} ({window['id']}): {UNREAD}")
        if why := look.login_at(real_guard.secret_field, keys):
            raise Refuse(f"nothing is pressed in the window {window['title'][:80]!r} ({window['id']}): {why}")

    def allow(self, method, values, point):
        """Raises unless the window that gets this input may get it."""
        end, key, self.judged = self.end, method == "NotifyKeyboardKeysym", None
        if not key:
            self.pointer()
        if self.screen.extension and (why := self.screen.desktop(end)):
            raise Refuse(f"{why}: nothing is sent to it")
        if not self.screen.extension and real_screen.locked(self.helper.session.con):
            raise Refuse("the screen is locked: nothing is sent to it")
        there = self.screen.windows(end)
        self.listed = {w["id"] for w in there}
        self.dragging = bool(self.pressed and self.engine.down and method == "NotifyPointerMotionAbsolute")
        if self.dragging and self.engine.begun and not self.engine.bar:
            self.engine.home = False       # also when there is no answer
            self.engine.home = self.screen.at(*self.engine.begun, end)["window"] == self.pressed[0]["id"]
        if self.dragging and (below := self.crosses(point)):
            self._no_new_dialog(there)
            self.judged = below, point
            return
        if self.dragging:
            there = self.moves_on(point, there)
            self.listed = {w["id"] for w in there}
        self._no_new_dialog(there)
        if key:
            self._allow_key(values[0], there, point)
        elif method != "NotifyPointerMotionAbsolute" or self.engine.down:      # only to move there does nothing
            window = self._at(point, there)
            if method != "NotifyPointerMotionAbsolute":
                self._same_window(window, method == "NotifyPointerButton")
            if method == "NotifyPointerButton":
                self._press_at(window, point, end)
                self.pressed = window, point
            self.judged = window, point
            if self.dragging and window["id"] == self.pressed[0]["id"]:        # it is moved and comes along: no desktop here
                self.engine.crossed.pop(tuple(map(int, point)), None)

    def _same_window(self, window, press):
        """All presses and all steps of the wheel of one request are for the window that lay there at first. Only a tooltip
        or a menu of its program may get a step of the wheel too, and what lay below when it closes; a press there would
        choose something."""
        if self.meant is None or window["id"] == self.meant.get("id"):
            return
        same = window["pid"] == self.meant.get("pid")
        if not press and same and self.meant["kind"] == "popup":
            self.meant = window            # from now on it is for this one
        elif press or not same or window["kind"] != "popup":
            raise Refuse(f"{'another window of the same' if same else 'a window of another'} program ({window['id']}) came "
                         "to lie there: the action ended there")

    def _at(self, point, there):
        """The window at a point, which must be an allowed one."""
        over = self.screen.at(*point, self.end)
        window = next((w for w in there if w["id"] == over["window"]), None)
        if not window:
            raise Refuse(f"a part of the desktop itself lies there ({over.get('title', '')}): it is never touched")
        self.check_window(window)
        return window

    def _no_new_dialog(self, there):
        for w in there:
            if w["kind"] == "dialog" and w["id"] not in self.before:
                self._aside(there)
                raise Refuse(f"the dialog {w['title'][:80]!r} ({w['id']}) opened during the action, which ended there")

    def _press_at(self, window, point, end):
        """What a press at this point would hit. A second press at the same place, of a double click, is not looked at
        again: it would come too late to be one. With a modifier it was looked at before that went down."""
        if self.looked and self.looked[:2] == (window["id"], point) and (
                self.engine.down or time.monotonic() < self.looked[2] + PRESS_S):
            return
        if self.engine.down:
            raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) came to lie there while a key was held: "
                         "the action ended there")
        nodes = self._nodes_at(*point, end)
        self._no_secret_under(nodes)
        self.no_login(window, end, {n.key for n in real_window.above(nodes[0])} if nodes else ())
        self.looked = window["id"], point, time.monotonic()

    def _allow_key(self, key, there, point):
        """All that needs the whole window is judged before the first key of a combination, for the whole of it. While a
        modifier is held only short questions are asked."""
        if why := real_guard.shortcut(self.engine.down, key):
            raise Refuse(why)
        window = next((w for w in there if w["focused"]), None)
        if not window:
            raise Refuse("no window that can be identified has the keyboard")
        if self.expected and window["id"] != self.expected:
            raise Refuse(f"the focus went to the window {window['title'][:80]!r} ({window['id']}) during the action, "
                         "which ended there")
        self.check_window(window)
        if self.engine.down:
            self._still_sure(window)
        else:
            self.sure = None
            self.no_secret(window)
            if not self.engine.coming:     # a modifier for a click
                self._press_at(self._at(point, there), point, self.end)
            elif self.engine.coming[1] in PRESSES or ALT in self.engine.coming[0]:     # Alt with a letter presses too
                self._press_by_key(window)
            self.sure = window["id"]
        self.judged = window, None

    def _still_sure(self, window):
        """Between a modifier and its key: the window and the field with the focus are still those that were judged."""
        if window["id"] != self.sure:
            raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) was not looked at before the keys went "
                         "down: the action ended there")
        if self.holder:                    # else nothing in it has the focus, and it has no field
            node = self._asked_again(min(self.end, time.monotonic() + HELD_S))
            if node.fail or "focused" not in node.states:
                raise Refuse(f"the focus moved in the window {window['title'][:80]!r} ({window['id']}) while a key was "
                             "held: the action ended there")
            self._judge(window, [node], self.holder[2])

    def _asked_again(self, end):
        """The node that had the focus at the last look, as it is now."""
        node = Node(self.holder[1].key, self.holder[1].app)
        _read(self.bus, [node], end)
        return node

    def _press_by_key(self, window):
        """Return or the space bar can press a button, and Return also the one of the whole dialog."""
        look = self.whole(window, self.end)
        focused = look.focused()
        self.no_login(window, self.end, {n.key for n in real_window.above(focused[-1])} if focused else (), look)

    def pointer(self):
        if not self.screen.extension:
            self.screen.at()               # it raises, and says how to get the extension
        if len(self.monitors) != 1 or self.monitors[0][4] != 1:
            raise Refuse(ONE_SCREEN)

    def no_secret(self, window):
        """The field with the focus, which must not be one for a password. What cannot be told is refused."""
        if self.holder and self.holder[0] == window["id"]:
            node = self._asked_again(self.end)
            # what holds a page stays "focused" while the keyboard goes from field to field in it: read again
            page = node.web or node.role == "scroll pane" or node.role.startswith(real_window.PAGE)
            if not node.fail and "focused" in node.states and ("editable" in node.states or not page):
                return self._judge(window, [node], self.holder[2])
        look = self.whole(window, self.end)
        # that took a moment, in which the focus can have gone to a window that nobody judged
        self._no_new_dialog(there := self.screen.windows(self.end))
        now = next((w for w in there if w["focused"]), None)
        if not now or now["id"] != window["id"]:
            raise Refuse(f"the focus left the window {window['title'][:80]!r} ({window['id']}) at that moment")
        if not look.seen:
            raise Refuse(f"nothing is typed into the window {window['title'][:80]!r} ({window['id']}): {UNREAD}")
        focused = look.focused()
        # a page says it too while a field in it, out of view and not read, has the keyboard
        told = focused and (look.complete or "editable" in focused[-1].states)
        if not told and not (look.complete and self._no_field(window, look)):
            raise Refuse("the program does not tell which field has the keyboard, so it may be one for a password")
        return self._judge(window, focused, look.owners())

    def _no_field(self, window, look):
        """Keys may go to a window in which nothing has the focus only when no part of it could take a password: it was
        read whole, has no field, and shows no web page, which may tell nothing of its own."""
        return not any("editable" in n.states or n.web or n.role.startswith(real_window.PAGE) for n in look.nodes) \
            and not self.programs.browses(window["pid"])

    def _judge(self, window, focused, owners):
        if why := self.owners_refused(owners, self.end):
            raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) is never touched: {why}")
        self.holder = (window["id"], focused[-1], owners) if focused else None
        for node in focused:
            if why := real_guard.secret_field(node):
                raise Refuse(f"the {node.role} with the keyboard is never filled in: {why}")
        return self.holder and focused[-1]

    def _focus(self, end):
        """As in gestures.py; the field is the one that was judged, also when it is out of view."""
        window = next((w for w in self.screen.windows(end) if w["focused"]), None)
        return window, self.no_secret(window) if window else None

    def _no_secret_under(self, nodes):
        for n in nodes:
            if (n.text or n.name or n.actions or n.role == real_guard.SECRET_ROLE or "editable" in n.states) and (
                    why := real_guard.secret_field(n)) and "cannot be told" not in why:
                raise Refuse(f"the {n.role} there is never touched: {why}")

    def _is(self, frame, window, end):
        return frame.key == window["key"] if "key" in window else super()._is(frame, window, end)

    # --- the requests

    def _point_of(self, ref, end):
        node = self.helper.node(ref, end)
        if why := self.owners_refused({n.key[0] for n in self.places.chain(node, end)}, end):
            raise Refuse(f"the program {node.app!r} is never touched: {why}")
        self._no_secret_under([node])
        return super()._point_of(ref, end)

    def _raise(self, window, end):
        self.check_window(window)
        return super()._raise(window, end)

    def _hit(self, x, y, end, wanted="", nodes=()):
        """What lies there now gets the whole request, see `_same_window`."""
        self._no_secret_under(nodes)
        hit = super()._hit(x, y, end, wanted, nodes)
        self.meant = next((w for w in self.screen.windows(end) if w["id"] == hit), {})
        return hit

    def _nodes_at(self, x, y, end):
        self._under(x, y, end)
        return super()._nodes_at(x, y, end)

    def _under(self, x, y, end):
        """Refuses a window at a point before the pointer goes there."""
        over = self.screen.at(x, y, end)
        if window := over["window"] and self.screen.window(over["window"], end):
            self.check_window(window)

    def click(self, q, end):
        self.pointer()
        if why := real_guard.shortcut(keys.modifiers(q["modifiers"]), 0):
            raise Refuse(why)
        with self._counted(q["count"], "clicks"):
            return super().click(q, end)

    def _undone(self, *args):
        self.engine.done = 0               # the press was taken back
        return super()._undone(*args)

    def scroll(self, q, end):
        self.pointer()
        with self._counted(abs(q["down"]) + abs(q["right"]), "wheel steps"):
            return super().scroll(q, end)

    @contextlib.contextmanager
    def _counted(self, number, what):
        """When a request of several inputs ends before its last one, the answer says how many went out."""
        self.engine.done = 0
        try:
            yield
        except Exception:
            if self.engine.done and number > 1:
                self.engine.partly = f"{self.engine.done} of {number} {what} went out"
            raise

    def drag(self, q, end):
        self.pointer()
        for x, y in ((q["x1"], q["y1"]), (q["x2"], q["y2"])):
            self._on_screen(x, y)
            self._no_secret_under(nodes := self._nodes_at(x, y, end))
        # the window at the start is read whole before the press; of the goal this is all that is asked. The bare desktop has
        # no password field: a window that is moved comes along, and `allow` refuses the movement there for all else
        why = self.untold.replace(NO_WINDOW, "") or next((
            f"the {n.role or 'part'} there does not tell what it holds" for n in nodes if n.fail or n.untold), "") \
            or next(filter(None, map(real_guard.secret_field, nodes)), "")
        if why:
            raise Refuse(f"it cannot be told what lies at the goal, and it may be a password field: {why}")
        return super().drag(q, end)

    def _may_type(self, end):
        """The window that has the keyboard, looked at before the first input; the others must be the same."""
        window = next((w for w in self.screen.windows(end) if w["focused"]), None)
        if not window:
            raise Refuse("no window that can be identified has the keyboard")
        self.check_window(window)
        self.no_secret(window)
        self.expected = window["id"]

    def key(self, q, end):
        presses = keys.parse(q["keys"])
        for held, key in presses:
            if why := real_guard.shortcut(held, key):
                raise Refuse(why)
        self._may_type(end)
        self._no_characters(presses)
        with self._counted(len(presses), "keys"):
            return super().key(q, end)

    def _no_characters(self, combinations):
        """A key goes to the window that has the keyboard when it arrives, and that can be another one than a moment
        ago. A character is text there, perhaps in a terminal; ui_type gives it to the field itself."""
        field = self.holder and "editable" in self.holder[1].states
        for held, key in combinations:
            if "!" <= chr(key) <= "~" and set(held) <= {engine.SHIFT} and (field or not self.screen.extension):
                raise Refuse(f"{chr(key)!r} is a character: give it to ui_type, which writes into the field itself"
                             + ("" if self.screen.extension else "; as a key it needs labhand's shell extension"))

    def type(self, q, end):
        self._may_type(end)
        return super().type(q, end)

    def _insert(self, node, text, end):
        if not self.holder or node.key != self.holder[1].key:          # another one than _may_type looked at
            raise Refuse("the keyboard went to another field during the action, which ended there")
        if why := real_guard.secret_field(node):
            raise Refuse(f"the {node.role} with the keyboard is never filled in: {why}")
        self.helper.watch.look()
        return super()._insert(node, text, end)

    def window_do(self, q, end):
        if not self.screen.extension:
            self.screen.do()
        window = self.screen.window(q["window"], end)
        if window:
            self.check_window(window)
        return super().window_do(q, end)

    def _shown(self, q, end):
        if (q["ref"] or q["window"]) and not (self.screen.extension and len(self.monitors) == 1):
            raise Refuse("without labhand's shell extension, or with more than one monitor, only a picture of the whole "
                         "screen can be taken: give no ref and no window")
        return super()._shown(q, end)

    def rows(self, end):
        """The windows for desktop_status, each with why it is never touched."""
        out = []
        for w in self.screen.windows(end):
            if w["kind"] == "popup":
                continue
            row = listed({"maximized": False, "fullscreen": False, **w})
            if not self.screen.extension:
                row = {k: v for k, v in row.items() if k not in ("x", "y", "width", "height", "state")}
            row = {"app": w["name"] or f"pid {w['pid']}", **row}
            why = self.refused(w["pid"])
            if real_guard.keeps_secrets(why, w["name"]):
                row["title"] = "(withheld)"
            if why := why or real_guard.by_title(w["title"], w["kind"]):
                row["never_touched"] = why
            out.append(row)
        return out

    def blocked_by_dialog(self, node, end):
        """The modal dialog of a program that lies over the window of this node, or None; the accessibility layer
        would act behind it."""
        top = self.places.chain(node, end)[-1]
        for w in self.helper.tree_screen.windows(end):
            if w["key"][0] == top.key[0] and w["key"] != top.key and w["kind"] == "dialog":
                return w
        return None
