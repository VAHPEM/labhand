"""A drag on the real screen, and above all where its button is let go when it fails or is stopped: never where that would
drop something into a window that the user was not told of, as far as it can be avoided. Runs in the helper."""
import contextlib

from gi.repository import GLib

import engine
from atspi import Fail
from windows import Refuse

ASIDE = "the pointer went back to where the drag began, or to another free place, before the button was let go"
LET_GO = "the button was let go {}: something may have been dropped there"
STAYED = "where the pointer was"


class Stopped(Refuse):
    """The user touched something or halted us."""


class Drag(engine.Engine):
    parked = False                         # whether the pointer was moved aside in this drag, or no place was found for it
    dropped = ""                           # what is told when the button of a failed drag was not let go over a free place
    came = staticmethod(lambda: "")        # asked after a drag that was cut off: what to tell of a window that has opened
    # asked before a drag: ({point: the window it may cross there, no more}, a free point of the top bar or None)
    look_along = staticmethod(lambda way: ({}, None))
    crossed, bar, begun = {}, None, None   # in a drag: the answers to it, and the point where it began
    home = False                           # without a bar: whether that point still lay in its first window at the last look

    def free(self):
        """Moves the pointer to a place where letting go drops nothing. Raises Fail when none can be told."""
        raise Fail("missing")

    def over_desktop(self):
        """Whether the pointer is where a drag may cross the desktop, and must not drop."""
        return bool(self.at) and tuple(map(int, self.at)) in self.crossed

    def _known(self):
        """(where to let go without a question, how that is told): the bar as it was before the drag; else the start, unless
        something had come to lie over it at the last look; else None, and the pointer stays."""
        if self.bar:
            return self.bar, "over the bar at the top"
        return (self.begun, "where the drag began") if self.home else (None, STAYED)

    def gone(self):
        """The shell ended the session, by GNOME's own sign or the lock, and so let go of a held button by itself: where the
        pointer was. Not told when that was a free place, after `aside`. Called before `down` is emptied."""
        if self.begun and not self.parked and set(self.down) & set(engine.BUTTONS.values()):
            self.dropped = LET_GO.format(STAYED)

    def _cut_off(self, code):
        """Right before the button of a drag is let go at a stop: not over the desktop's icons, where a dropped file would
        move. There is no time to ask what lies where the pointer is. After `aside` it is in the best place already."""
        if code not in engine.BUTTONS.values() or not self.begun or self.parked or not (self.cut or self.over_desktop()):
            return
        where = STAYED
        if self.over_desktop() and self.session:
            to, told = self._known()
            with contextlib.suppress(GLib.Error):
                if to:
                    self._now("NotifyPointerMotionAbsolute", "(sdd)", (self.stream, *map(float, to)))
                    self.at, where = to, told
                    if to == self.bar:     # it takes nothing
                        return
        self.dropped = LET_GO.format(where)

    def drag(self, start, goal, end, still):
        self.parked = False
        self.crossed, self.bar = self.look_along(engine.way(start, goal)[:-1])
        self.begun, self.home = start, True
        try:
            self._drag(start, goal, end, still)
        finally:
            self.crossed, self.bar, self.begun, self.home = {}, None, None, False

    def _drag(self, start, goal, end, still):
        try:
            self._to_the_end(start, goal, end, still)
        except Stopped:
            raise
        except Refuse as e:
            if self.dropped:
                raise Refuse(f"{e}; {self.dropped}") from None
            raise
        except engine.Late:
            raise engine.Late(f"the time was over in the middle of the drag; {self.dropped or ASIDE}") from None
        except Fail as e:
            raise Refuse(f"it could not be told what lies there now ({'no answer in time' if e.kind == 'slow' else e}): "
                         f"{self.dropped or ASIDE}") from None
        self.landed()                      # a window can have opened between the last question and the release

    def _to_the_end(self, start, goal, end, still):
        """After a drag that was cut off, one more look: a window that opened as the button was let go may have the drop."""
        before = self.done
        try:
            super().drag(start, goal, end, still)
            if not self.session:           # it ended in the pause at the goal: the drop did not wait for the last question
                self.dropped = self.dropped or LET_GO.format(STAYED)
                raise Refuse("the remote session was ended before the button was let go")
        except Exception:
            if self.done > before and not self.dropped:        # the button did go down
                self.dropped = self.came()
            raise

    def give_up(self, error):
        """The button is not let go where a drag failed: what lies there may be what it failed for, or not be known. Not
        after `_aside`, which found a better place or none, nor when the shell has let go of it, see `gone`. The user's
        hand or a halt: it is let go at once, and nobody is asked anything before, see `_cut_off`."""
        if isinstance(error, Stopped):
            self.cut = True
        elif self.down and not self.parked:
            with contextlib.suppress(Refuse, GLib.Error):      # the hand came just now: at once too
                try:
                    self.free()
                except Fail:
                    to, where = self._known()
                    if to:
                        self.aside(*to)
                    self.parked = True
                    self.dropped = (f"the button was let go {where}, and it could not be told what lies there: "
                                    "something may have been dropped on it")

    def aside(self, x, y):
        """Before a button is let go in a refused action: the pointer goes where that does nothing. Nobody is asked again."""
        with self.mutex:
            try:
                self.watch.look()
            except Stopped:
                self.cut = True
                raise
            self.parked = True
            if self.session and self.down:
                try:
                    self._now("NotifyPointerMotionAbsolute", "(sdd)", (self.stream, float(x), float(y)))
                except GLib.Error:         # the session has ended, and its signal is still on the way
                    if self.begun:
                        self.dropped = LET_GO.format(STAYED)
                    raise
                self.at, self.count = (float(x), float(y)), self.count + 1
        self.watch.settle()
