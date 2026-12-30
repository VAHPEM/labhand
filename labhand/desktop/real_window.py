"""What a whole window of the real screen holds: whose processes made it, which fields have the keyboard, and where it asks
for a password. Runs in the helper.

A window with a password field is a password dialog, whatever its title says: nothing in it is pressed. In a web page that
holds for the form around the field, and for the whole page when there is no form; the rest of a page is not part of a login.
"""
import time

import engine
from atspi import A, Fail, Node, _read, apps, walk
from real_engine import FRESH_S
from windows import Refuse

INSIDE = 12                                # so far from its border a point is taken for one in the window
LATE_S = 0.03                              # older than this no answer counts before a drop, also after some tries
FREE_S = 1                                 # to find a place where the button of a failed drag can be let go
AFTER_S = 0.5                              # for the one look at the windows after that
BAR, BAR_Y = "panel", 12                   # the empty part of GNOME's top bar, as the shell names it, and a row in it
BAR_PARTS = 25, 75, 33, 67, 38, 62         # where along it, in percent: Activities, the clock and the icons lie elsewhere
FORM, PAGE = "form", "document"
UNTOLD = "text box"                        # GTK4's field; not each that hides its text tells it, other toolkits do


class Whole:
    """A window, read once. `complete`: all of it, also what is out of view, and each part told what lies in it; `seen`: at
    least all that is in view. Neither is ever true when a window told nothing below it, or when the time ran out."""

    def __init__(self, bus, frames, end):
        self.nodes, self.complete, self.seen = [], False, False
        for hidden in (True, False):       # a very large window can only be read as far as it is in view
            for frame in frames:
                frame.children = []
            _, whole = walk(bus, frames, end, hidden, lean=hidden)
            self.nodes = _below(frames)
            late = time.monotonic() >= end
            self.seen = bool(frames) and whole and not late and all(f.children and not f.fail for f in frames) \
                and not bus.silent & {n.key[0] for n in [*frames, *self.nodes]}
            if self.seen or late or not frames:
                self.complete = self.seen and hidden and not any(
                    n.fail or n.untold for n in [*frames, *self.nodes])
                break

    def owners(self):
        """The connections of the programs that made it."""
        return {n.key[0] for n in self.nodes}

    def focused(self):
        """The nodes that say they have the keyboard, the innermost last."""
        return sorted((n for n in self.nodes if "focused" in n.states), key=lambda n: len(above(n)))

    def login_at(self, secret_field, keys=()):
        """Why nothing may be pressed at a node with these keys (its own and those above it), or "". Without keys it is
        not known where in the window the press goes."""
        for n in self.nodes:
            if not (why := secret_field(n)):
                continue
            line, unsure = above(n), "cannot be told" in why
            page = next((i for i, a in enumerate(line) if a.role.startswith(PAGE)), None)
            if unsure and (n.role != UNTOLD or page is not None):
                continue                   # its toolkit would say so if it were one
            if page is None:
                return f"{why}, so it may be a password dialog" if unsure else \
                    "it holds a password field, so it is a password dialog"
            form = next((a for a in line[:page] if a.role == FORM), line[page])
            if not keys or form.key in keys:
                return "the login form of a web page lies there"
        return ""


class Moment:
    """What RealGestures asks in the moment of an input: right before it, right after it, and at each movement while a
    button is held. A window can open in between. From outside the shell the last milliseconds cannot be closed: what came
    into them is told, and the action ends."""
    dragging = False                       # whether the input that is judged is a movement with a button held

    def still(self):
        """The last question before the input, after all that takes longer."""
        if not self.judged or self.screen.still(*self.judged, self.end):
            return
        (window, point), why = self.judged, ""
        got = self.screen.at(*point, self.end)["window"] if point else ""
        there = self.screen.windows(self.end)                  # after `at`: a window that opens now is in both
        if point and self.pressed and self.engine.down:
            why = self._other(self.pressed[0], got, there, True)
            if why:
                self._aside(there)
        if not why:
            self._no_new_dialog(there)     # it opened since `allow` looked
            own = next((w for w in there if w["id"] == got and w["pid"] == self.pressed[0]["pid"]), None) \
                if self.dragging else None
            if own:                        # the drag itself opened it, as many programs do: `_other` found it allowed
                self.judged = own, point
                return
        raise Refuse(f"the window {window['title'][:80]!r} ({window['id']}) is no longer the one that gets the input"
                     f"{why and f', {why} is'}: the action ended there")

    def landed(self):
        """Right after an input: another window may have got it. An answer that does not come is no good one."""
        if not self.judged:
            return
        (window, point), why = self.judged, ""
        try:
            if point:
                got = self.screen.at(*point, self.end)["window"]
            elif self.screen.extension:
                why = self.screen.desktop(self.end)
                got = self.screen.state["focus"] or window["id"]
            else:
                got = self._keyboard(window)
            if not why:
                if got == window["id"]:
                    return
                there = self.screen.windows(self.end)
                if not (why := self._other(window, got, there, not point)):
                    return
                if point:
                    self._aside(there)
        except Fail as e:
            raise Refuse("it could not be told which window got the last input "
                         f"({'no answer in time' if e.kind == 'slow' else e}): the action ended there") from None
        raise Refuse(f"{why} {'lies there' if point else 'has the keyboard'} now and may have got the last input: "
                     "the action ended there")

    def _keyboard(self, window):
        """Without the extension: the window that has the keyboard after an input for `window`, or that one itself when none
        says that it has. Raises when a program did not answer that may have it."""
        try:
            if self.screen.still(window, None, self.end):
                return window["id"]
        except Fail as e:
            if e.kind not in ("gone", "missing"):
                raise
            # the input ended the program or closed the window, and another one may have the keyboard now
        now = next((w["id"] for w in self.screen.windows(self.end) if w["focused"]), "")
        if not now and self.bus.silent:
            raise Fail("slow", "no answer in time")
        return now or window["id"]

    def may_drop(self, goal):
        """The last question before a drag lets go. Since the last movement there was a pause, and a window can have opened
        in it. When there is no answer, the engine goes back to the start first."""
        for _ in range(3):                 # again when the answer took so long that it is old
            self.engine.watch.look()
            there = self.screen.windows(self.end)
            self._no_new_dialog(there)
            asked = time.monotonic()
            there = self.moves_on(goal, there)
            self._same_goal(goal, there)
            took = time.monotonic() - asked
            if took < FRESH_S:
                return
        if took < LATE_S:
            return
        raise Refuse("the answer to what lies at the goal came too late each time: the action ended there")

    def _same_goal(self, goal, there):
        """Refuses when another window lies at the goal than at the last movement, unless the drag itself brought it."""
        got = self.screen.at(*goal, self.end)["window"]
        if self.judged and got == self.judged[0]["id"]:
            return
        new = next((w for w in there if w["id"] == got), None)
        why = self._other(self.pressed[0], got, there, True) if new else "something else"
        if why:
            self._aside(there)
            raise Refuse(f"{why} came to lie at the goal before the button was let go: the action ended there")
        self.judged = new, goal

    def look_along(self, way):
        """Right before a drag: {point: (window, process)} where a window lies that the shell leaves out of its list, as it
        does with the desktop's icons. A movement may cross it there. It is never pressed, no goal, and gets no drop. What
        cannot be told is not in the answer, and then a movement there is refused. And a free point of the top bar or None:
        when the user's hand stops the drag there is no time to look for one."""
        try:
            bar = self._on_bar()
        except Fail:
            return {}, None
        return self._crossable(way), bar

    def _crossable(self, way):
        try:
            over = {tuple(map(int, point)): self.screen.at(*point, self.end) for point in way}
            listed = {w["id"] for w in self.screen.windows(self.end)}      # after `at`: what opens now is in both
            return {point: (o["window"], o["pid"]) for point, o in over.items()
                    if o["window"] and o["window"] not in listed and self._unlisted(o)}
        except Fail:
            return {}

    def _unlisted(self, over):
        """A window that the shell does not list, as far as it is known; None when it is never touched. An extension that was
        loaded before this one tells no process."""
        window = {"id": over["window"], "title": over["title"], "pid": over.get("pid", 0), "kind": "window"}
        return None if window["pid"] <= 0 or self.never(window) else window

    def crosses(self, point):
        """The window that a movement of a drag may cross here, which is the same one as before the drag; else None."""
        if not (known := self.engine.crossed.get(tuple(map(int, point)))):
            return None
        over = self.screen.at(*point, self.end)
        return self._unlisted(over) if (over["window"], over.get("pid")) == known else None

    def moves_on(self, point, there):
        """Before a movement with a button held: a new window there must not get what was begun in another one. Returns
        the windows, with one that opened since `there`."""
        got = self.screen.at(*point, self.end)["window"]
        if got and not any(w["id"] == got for w in there):
            there = self.screen.windows(self.end)
        if got and got not in self.before and (why := self._other(self.pressed[0], got, there, True)):
            self._aside(there)
            came = "opened there while a button was held" if any(w["id"] == got for w in there) else "lies there"
            raise Refuse(f"{why} {came}: the action ended there")
        return there

    def _other(self, window, got, there, own):
        """What the window `got` is when it may not get an input that was meant for `window`; else "". A menu of the same
        program may, and with `own` each of its windows; and what lay below when the input closed `window`. Never by its
        title: the user may not want that told."""
        if got == window["id"]:
            return ""
        gone = not any(w["id"] == window["id"] for w in there)
        new = next((w for w in there if w["id"] == got), None)
        if not new:
            return "" if gone else "a part of the desktop itself"
        old, same = got in self.before, new["pid"] == window["pid"]
        why = self.never(new)
        if not why and (own or old or new["kind"] == "popup" if same else gone and old):
            return ""
        return f"a {'' if old else 'new '}{new['kind']} of {'this' if same else 'another'} program ({got}" + \
            (f"; never touched: {why})" if why else ")")

    def free(self):
        """A drag failed for any reason: the same, with the windows as they are now, also when its time is over."""
        self.end = max(self.end, time.monotonic() + FREE_S)
        self._aside(self.screen.windows(self.end))

    def _aside(self, there):
        """Move back into the window where the button went down, so that letting go of it clicks or drops nothing in the
        other one. When that covers all of it, the bar at the top of the screen takes nothing either. When a window has
        opened since the action began, the bar comes first: the shell lists a window some milliseconds before it shows it,
        and then what looks free is not. When all is covered, the answer says what may have been dropped where. Without a
        button held there is nothing to let go of."""
        if not self.pressed or not set(engine.BUTTONS.values()) & set(self.engine.down):
            return
        self.listed = {w["id"] for w in there}
        new = [w for w in there if w["id"] not in self.before]
        for free in (self._on_bar, self._at_home) if new else (self._at_home, self._on_bar):
            if to := free(there):
                if new and (free == self._at_home or any(w.get("fullscreen") for w in new)):   # it may cover that place too
                    self.engine.dropped = "a window opened and may have covered the place where the button was let go: " \
                                          f"something may have been dropped on {self._named(new[-1]['id'], there)}"
                return self.engine.aside(*to)
        self.engine.parked = True          # no other place is better than where the pointer is; the start is covered too
        try:
            got = self.screen.at(*self.engine.at, self.end)["window"]
            what = "" if got == self.pressed[0]["id"] else self._named(got, there)
        except Fail:
            what = "what lies there, which could not be told"
        if what:
            self.engine.dropped = "no free place was left to let go of the button: something may have been dropped on " + what

    def _named(self, got, there):
        return self._other(self.pressed[0], got, there, False) or f"the window {got}"

    def _at_home(self, there):
        """A free point of the window where the button went down, or None."""
        (window, point), (wide, high) = self.pressed, self.screen.size
        if now := next((w for w in there if w["id"] == window["id"]), None):
            x, y, w, h = now["frame"]
            left, right, low = x + INSIDE, x + w - INSIDE, y + h - INSIDE
            for px, py in (point, (left, low), (right, low), (left, y + h // 2), (right, y + h // 2), (left, y + INSIDE)):
                if 0 <= px < wide and 0 <= py < high and self.screen.at(px, py, self.end)["window"] == window["id"]:
                    return px, py
        return None

    def _on_bar(self, there=()):
        """A free point of GNOME's top bar, or None. There is one screen only, else no button goes down."""
        for part in BAR_PARTS:
            x = self.screen.size[0] * part // 100
            over = self.screen.at(x, BAR_Y, self.end)
            if not over["window"] and over["title"].split(" in ")[0] == BAR:
                return x, BAR_Y
        return None

    def came(self):
        """Right after the button of a failed drag was let go: what to tell when a window opened since the last look. It
        may have been there already when the button was let go."""
        try:
            there = self.screen.windows(time.monotonic() + AFTER_S)
        except Fail:
            return "it could not be told whether a window opened as the button was let go: something may have been dropped on it"
        new = [w["id"] for w in there if w["id"] not in self.listed]
        return new and "a window opened as the button was let go: something may have been dropped on " + \
            self._named(new[-1], there) or ""


def _below(frames):
    out, todo = [], [n for f in frames for n in f.children]
    while todo:
        out.append(todo.pop())
        todo += out[-1].children
    return out


def above(node):
    """The node and all above it, as far as it was read."""
    out = [node]
    while out[-1].parent:
        out.append(out[-1].parent)
    return out


def frames_of(bus, pid, end):
    """The windows of a process as the accessibility tree has them, read."""
    roots = [app for app in apps(bus, end) if app.pid == pid]
    kids = bus.many([(app.key, A + "Accessible", "GetChildren", None) for app in roots], end)
    out = [Node(tuple(k), app.name) for app, r in zip(roots, kids) if not isinstance(r, Fail) for k in r[0]]
    _read(bus, out, end)
    return out
