"""The program itself says what a click by ref hits, when only pictures told the place (proof.py). Runs in the helper.

A GTK button takes the focus on the press, and acts on the release only. So between the two its program is asked which
node has the focus. Another one than ours: the pointer leaves with the button held and lets go where that does nothing,
so that a button is not clicked. A node that takes no focus on a click (a switch, a row) cannot be proven like this;
there only a focus that goes elsewhere speaks against it. So that a press on ours always shows, a focus that it has
already is moved on first (`free`). Silence never speaks for it.

Leaving cancels the click of a GTK button, link and check box, not of everything: an expander, which is told as a button
too, acts on the release wherever the pointer is, and a notebook's tab on the press. So an expander is not expected to
take the focus, and after a click that was taken back it is looked what changed (`around`, Gestures._undone).
"""
import time

from atspi import A, PLAIN, Fail, states_of
from boxes import FIELDS
from engine import STEP
from windows import Refuse

# roles that take the focus when they are pressed: without it the press was not theirs
TAKES = FIELDS | {"button", "toggle button", "link", "checkbox", "check box", "radio", "radio button"}
TAB = 0xff09
KEEPS = FIELDS | {"slider"}                # these act on the press and on moves, not on the release: let go in place
LOOK = "take ui_screenshot(ref) and click the point"
SECONDS = 1.0                              # so long the focus is waited for
QUIET = 0.3                                # so long another node may take it from one that says nothing
DOUBLE = 0.25                              # held longer, the next press would not make a double click


class Back(Refuse):
    """The click was taken back; `advice` is for when no effect of it was seen."""

    def __init__(self, reason, status="refused", advice=LOOK):
        super().__init__(reason, status)
        self.advice = advice


class Press:
    def __init__(self, gestures, proof, end):
        self.g, self.end, self.origin = gestures, end, proof.origin
        node = proof.node
        holder = next((n for n in [node, *proof.above] if "focusable" in n.states), None)
        self.node, self.takes = node, bool(holder) and holder.role in TAKES and not (
            holder.role == "button" and "expandable" in holder.states)
        self.ours = {n.key for n in proof.nodes if node.at <= n.at <= node.last} | ({holder.key} if holder else set())
        self.some = [n for n in proof.nodes if "focusable" in n.states or n.key in self.ours]
        self.near = [n for n in proof.nodes if n.view and ("focusable" in n.states or n.role not in PLAIN)]

    def free(self):
        """If our node has the focus already, a press on it would show nothing: move the focus on with Tab. False when
        this moved the node too, as in a scrolled list: its place must be proven again."""
        if not self.takes or self.node.role in FIELDS or not self._focused(self.end).keys() & self.ours:
            return True                    # in a text Tab may be a character
        self.g.engine.press([], TAB)
        until = min(self.end, time.monotonic() + QUIET)
        while self._focused(self.end).keys() & self.ours and time.monotonic() < until:
            time.sleep(0.01)
        time.sleep(0.05)                   # what scrolls to the new focus starts with the next picture
        return self.g.bus.one(self.end, self.node.key, A + "Component", "GetExtents", "(u)", 1) == self.node.view

    def ready(self, x, y, count):
        """Just before the press: who has the focus now, and where the button can be let go for nothing."""
        self.count, self.before = count, self._focused(self.end)
        width, height = self.g.screen.size
        spots = [(width * 3 // 4, 3), (width // 4, 3), (width - 3, height - 3), (3, height - 3)]
        self.at = x, y
        self.away = next((p for p in spots if not self.g.screen.at(*p, self.end)["window"]), None) or max(
            spots, key=lambda p: abs(p[0] - x) + abs(p[1] - y))

    def around(self, x, y):
        """The nodes that a press at this point may change, the nearest first; their told places are about right."""
        at = x - self.origin[0], y - self.origin[1]

        def far(n):
            return sum(max(n.view[a] - at[a], at[a] - n.view[a] - n.view[a + 2], 0) for a in (0, 1))
        return sorted(self.near, key=far)

    def _focused(self, end):
        """{key: node} of those that say that they have the focus. Raises when the program does not answer."""
        answers = self.g.bus.many([(n.key, A + "Accessible", "GetState", None) for n in self.some], end)
        if bad := next((a for a in answers if isinstance(a, Fail) and a.kind in ("slow", "gone")), None):
            raise bad
        return {n.key: n for n, a in zip(self.some, answers) if not isinstance(a, Fail)
                and "focused" in states_of(a[0])}

    def check(self):
        """Called while the button is down. Returns when it may be let go here; else it was moved away, and raises."""
        try:
            self._judge()
        except BaseException:              # whatever it is: a release here would be the click
            self._leave()
            raise

    def _leave(self):
        (x, y), (to_x, to_y) = self.at, self.away
        for part in (0.5, 1, 1):
            self.g.engine.move(x + (to_x - x) * part, y + (to_y - y) * part)
            time.sleep(STEP)

    def _judge(self):
        start = time.monotonic()
        had = self.before.keys() & self.ours
        sure = self.takes and not had      # then the focus must come
        end = min(self.end, start + (SECONDS if sure else QUIET))
        while True:
            last = time.monotonic() >= end # one more question after the time: its answer comes after the press
            try:
                now = self._focused(min(self.end, time.monotonic() + SECONDS))
            except Fail as e:
                ended = e.kind == "gone"
                raise Back(f"the program {'ended' if ended else 'did not answer in time'} while the button was "
                           "pressed; the click was taken back", "unverified") from None
            other = next((n for key, n in now.items() if key not in self.before and key not in self.ours), None)
            if other:
                self._other(other)
            if now.keys() & self.ours and not had:
                break
            if last:
                if sure or now.keys() != self.before.keys():
                    self._other(next(iter(now.values()), None), sure)
                break
            time.sleep(0.01)
        if self.count > 1 and time.monotonic() - start > DOUBLE and self.takes:
            raise Back("the program answered too slowly for a double click; the first press was taken back",
                       "unverified", "try again")

    def _other(self, n, had=False):
        """The press was not ours: say whose it was, or that this one `had` the focus before and has it still."""
        mine, back = self.node.role, "the click was taken back before the button was let go"
        reacted = "what was there may have reacted to the press itself"
        if not n:
            what = f"this {mine} did not take the focus when it was pressed, so something else may have got the press"
        else:
            name = self.g.bus.many([(n.key, "org.freedesktop.DBus.Properties", "Get", "(ss)", A + "Accessible",
                                     "Name")], min(self.end, time.monotonic() + SECONDS))[0]
            name = "" if isinstance(name, Fail) else name[0]
            what = f"the press reached the {n.role} {name!r} instead of this {mine}"
            if had:
                what = f"this {mine} did not take the focus when it was pressed, the {n.role} {name!r} still has it"
            elif n.role in KEEPS:
                self.away, back = self.at, "that one got the click"
                reacted = "its cursor or value may have changed"
            else:
                reacted = "that one has the focus now and may have reacted to the press itself"
        raise Back(f"{what}; {back}, but {reacted}")
