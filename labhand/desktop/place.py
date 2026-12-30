"""Where a node is on the screen. Runs in the helper.

A program tells places in its own window only; where the window is, the shell tells (extension.js). Two traps of GTK4,
both measured with GTK 4.22:
- A popover's place is told in the parent's surface, shadow included, while a popover is a window of its own. So a node
  in a popover is placed by the popover's own window.
- The place of a child leaves out its parent's padding and border, and these errors add up on the way down. The error is
  never told, but it is bounded: a child ends inside its parent, so padding is at most the room that is left there, all
  of it on one side perhaps. A click goes where the node is under every padding that fits; without such a point
  proof.py finds the true place, or the click is refused.
"""
import json
import time

from atspi import A, PROPS, Fail, Node, _read, extents, states_of, toolkit

SHELL = ("org.gnome.Shell", "/org/labhand/Hidden")
SIZE_MAX = 100000                          # the room of a parent that tells no box
INSIDE = 2                                 # pixels kept from a border
DEPTH_MAX = 80
CHILDREN_MAX = 4000                        # below one parent; the last is drawn on top, so none is left out
NEAR = 60                                  # how far a popover's told place may be from its window's
BORDER_MAX, TITLE_MAX = 12, 80             # of a window that Qt decorates itself; measured with Qt 6.10: 1 and 39
HOLDERS = {"generic", "panel", "filler", "group", "window", "frame", "section", "unknown", "", "redundant object"}
ACTIVE = 1                                 # the AT-SPI state of the window that has the focus


class NotThere(Exception):
    """There is no sure point; the text says why."""


class Screen:
    """What the shell says about its windows."""

    def __init__(self, bus, width, height):
        self.bus, self.size, self.known = bus, (width, height), {}

    def windows(self, end):
        return json.loads(self.bus.one(end, SHELL, "org.labhand.Hidden", "Windows", None))

    def window(self, name, end):
        return next((w for w in self.windows(end) if w["id"] == name), None)

    def at(self, x, y, end):
        return json.loads(self.bus.one(end, SHELL, "org.labhand.Hidden", "At", "(ii)", int(x), int(y)))

    def do(self, name, action, end, place=(0, 0, 0, 0)):
        return self.bus.one(end, SHELL, "org.labhand.Hidden", "Do", "(ss(iiii))", name, action, place)


def _same(a, b):
    return abs(a[0] - b[0]) <= 1 and abs(a[1] - b[1]) <= 1


def fits(frame, window):
    """The place on the screen of a window's own (0,0), when the size it tells is the shell's; else None. GTK4 leaves
    the shadow out, GTK3 does not."""
    if frame.view:
        for key in ("frame", "buffer"):
            if _same(frame.view[2:], window[key][2:]):
                return window[key][:2]
    return None


def in_border(told, frame):
    """The same for Qt, which draws its own title bar and border on Wayland and tells neither: the size it tells is that
    of the inside. The border is the same left, right and below, the rest above is the title bar. None when that does not
    fit."""
    wide, high = frame[2] - told[2], frame[3] - told[3]
    side = wide // 2
    if wide < 0 or wide % 2 or side > BORDER_MAX or not side <= high - side <= TITLE_MAX:
        return None
    return [frame[0] + side, frame[1] + high - side]


def room(view, kids, axis):
    """(the most that the padding at the start of a node can be, whether its content is larger than itself)."""
    boxes = [k.view for k in kids if k.view and k.view[axis + 2] > 0 and k.shown]
    if not boxes:
        return view[axis + 2], False
    left = view[axis] + view[axis + 2] - max(b[axis] + b[axis + 2] for b in boxes)
    if left < 0 or min(b[axis] for b in boxes) < view[axis]:
        return view[axis + 2], True        # what sticks out hides how much room there is
    return left, False


def usual(space):
    """A guess at the padding, only for where to look first: the same on both sides."""
    return (space + 1) // 2 if space <= 80 else 0


class Places:
    def __init__(self, bus, screen):
        self.bus, self.screen = bus, screen
        self.windows_of = {}               # the accessibility object of a window -> the shell's id

    def chain(self, node, end):
        """The node and all above it up to its window, read; the program's own object is left out."""
        out, key = [], node.key
        while len(out) < DEPTH_MAX:
            here = Node(key, node.app)
            out.append(here)
            parent = tuple(self.bus.one(end, key, PROPS, "Get", "(ss)", A + "Accessible", "Parent"))
            above = self.bus.one(end, parent, A + "Accessible", "GetRoleName", None) if parent[0] else "application"
            if above in ("application", "desktop frame"):
                break
            key = parent
        else:
            raise NotThere("it lies too deep in the window to tell its place; click a point of a picture instead")
        kids = _read(self.bus, out, end)
        for one, below in zip(out, kids):
            one.children = [Node(tuple(k), node.app, one) for k in below]
        return out

    def pid(self, node, end):
        return self.bus.one(end, ("org.freedesktop.DBus", "/org/freedesktop/DBus"), "org.freedesktop.DBus",
                            "GetConnectionUnixProcessID", "(s)", node.key[0])

    def _active(self, frame, end):
        return bool(self.bus.one(end, frame.key, A + "Accessible", "GetState", None)[0] >> ACTIVE & 1)

    def window_of(self, frame, pid, end):
        """The shell's window of an accessibility window. Several that look alike are told apart by the focus."""
        now = {w["id"]: w for w in self.screen.windows(end) if w["pid"] == pid and w["kind"] != "popup"}
        if (known := now.get(self.windows_of.get(frame.key))):
            return known
        taken = {v for k, v in self.windows_of.items() if k != frame.key and v in now}
        left = [w for w in now.values() if w["id"] not in taken]
        for better in (lambda w: " ".join(w["title"].split()) == frame.name, lambda w: fits(frame, w)):
            left = [w for w in left if better(w)] or left
        if len(left) > 1:
            left = self._by_focus(frame, left, end)
        if len(left) != 1:
            raise NotThere("the shell shows no window for it yet" if not left else "several windows of the program "
                           "look the same and cannot be told apart; click a point of a picture instead")
        self.windows_of[frame.key] = left[0]["id"]
        return left[0]

    def _by_focus(self, frame, windows, end):
        before = next((w["id"] for w in self.screen.windows(end) if w["focused"]), None)
        try:
            for w in windows:
                self.screen.do(w["id"], "focus", end)
                until = min(end, time.monotonic() + 0.4)
                while time.monotonic() < until:
                    now = self.screen.window(w["id"], end)
                    if now and now["focused"] and self._active(frame, end):
                        return [w]
                    time.sleep(0.03)
            return windows
        finally:
            if before:
                self.screen.do(before, "focus", end)

    def _surface(self, chain, end):
        """(index in the chain of the node with a window of its own, that window, the place of the node's (0,0))."""
        frame = chain[-1]
        pid = self.pid(frame, end)         # a web page in it belongs to another process
        window = self.window_of(frame, pid, end)
        popups = [w for w in self.screen.windows(end) if w["pid"] == pid and w["kind"] == "popup"]
        by_id = {w["id"]: w for w in self.screen.windows(end)}
        for i, n in enumerate(chain[:-1]):
            if not n.view:
                continue
            for p in popups:
                above = by_id.get(p["parent"])
                if not above or not _same(n.view[2:], p["buffer"][2:]):
                    continue
                told = [p["buffer"][k] - above["buffer"][k] - n.view[k] for k in (0, 1)]
                if above["kind"] == "popup" or max(map(abs, told)) <= NEAR:
                    return i, p, [p["buffer"][0] - n.view[0], p["buffer"][1] - n.view[1]]
        origin = self.origin(frame, window, end)
        if origin is None:
            raise NotThere("the size the program tells for its window is not the shell's; click a point of a picture "
                           "instead")
        return len(chain) - 1, window, origin

    def origin(self, frame, window, end):
        """The place on the screen of a window's own (0,0), None when it cannot be told."""
        place = fits(frame, window)
        if place is None and frame.view and toolkit(self.bus, frame.key[0], end)[0].casefold() == "qt":
            return in_border(frame.view, window["frame"])
        return place

    def _forgets_padding(self, node, end):
        """GTK4 does, and so may a toolkit that does not say its name; others tell the place as it is, a web page too."""
        if node.key[0] in self.bus.web:
            return False
        name, version = toolkit(self.bus, node.key[0], end)
        self.answered(node, end)
        return not name or name.casefold().startswith("gtk") and not version.startswith("3.")

    def answered(self, node, end, *answers):
        """Raises when the program of a node left a call without an answer in this request, or has ended: then what is
        known of its window is not whole, and nothing may be concluded from what is missing."""
        if bad := next((a for a in answers if isinstance(a, Fail) and a.kind in ("slow", "gone")), None):
            raise bad
        if node.key[0] in self.bus.silent or time.monotonic() >= end:
            raise Fail("slow", "the program did not answer in time")

    @staticmethod
    def _padding(chain):
        """For each axis (likely, limit): how much further right and down the node is than told."""
        out = [[0, 0], [0, 0]]
        for n in chain[1:]:
            for axis in (0, 1):
                space = room(n.view, n.children, axis)[0] if n.view else SIZE_MAX
                out[axis][0] += usual(space)
                out[axis][1] += space
        return out

    def locate(self, node, end):
        """{window, box: the likely place on the screen, middle: of its visible part, point: where the node is under
        every padding that fits, or None: then only proof.py can tell, loose: the error's limit, ...}."""
        chain = self.chain(node, end)
        self.answered(node, end)
        if not chain[0].view or chain[0].view[2] <= 0 or chain[0].view[3] <= 0:
            raise NotThere(f"this {node.role} has no place of its own")
        top, window, origin = self._surface(chain, end)
        within = chain[:top + 1]
        self._boxes([k for n in within[1:] for k in n.children], end)
        shift = self._padding(within) if top and self._forgets_padding(node, end) else [[0, 0], [0, 0]]
        box, middle, point = [0, 0, *chain[0].view[2:]], [0, 0], [0, 0]
        for axis in (0, 1):
            low = chain[0].view[axis]
            high = low + chain[0].view[axis + 2]
            likely, most = shift[axis]
            box[axis] = origin[axis] + low + likely
            for n in within[1:]:           # a scrolled parent shows only a part
                if n.view and n.view[axis + 2] > 0:
                    if low >= n.view[axis] + n.view[axis + 2] or high <= n.view[axis]:
                        side = (("right", "down"), ("left", "up"))[high <= n.view[axis]][axis]
                        raise NotThere(f"this {node.role} is out of view: scroll {side} first (ui_scroll)")
                    low, high = max(low, n.view[axis]), min(high, n.view[axis] + n.view[axis + 2])
            last = min(self.screen.size[axis] - 1, origin[axis] + high - INSIDE)
            first = max(0, origin[axis] + low + most + INSIDE)
            middle[axis] = min(max(0, origin[axis] + likely + (low + high) // 2), self.screen.size[axis] - 1)
            if first > last:
                point = None
            elif point:
                point[axis] = min(max(middle[axis], first), last)
        return {"window": window, "origin": origin, "box": box, "point": point, "middle": middle, "told": chain[0].view,
                "within": within, "loose": max(shift[0][1], shift[1][1]),
                "popups": [w["buffer"][2:] for w in self.screen.windows(end) if w["kind"] == "popup"]}

    # --- what is at a told place. GetAccessibleAtPoint is no help: GTK4 answers without regard to what lies above

    def _boxes(self, nodes, end):
        boxes = self.bus.many([extents(self.bus, n.key) for n in nodes], end)
        states = self.bus.many([(n.key, A + "Accessible", "GetState", None) for n in nodes], end)
        if nodes:
            self.answered(nodes[0], end, *boxes, *states)
        for n, box, bits in zip(nodes, boxes, states):
            n.view = None if isinstance(box, Fail) else box[0]
            n.shown = not isinstance(bits, Fail) and "showing" in states_of(bits[0])

    def topmost(self, nodes, x, y, end, depth=DEPTH_MAX):
        """The deepest thing with a meaning at a place told in the window, of nodes drawn in this order; as a list from
        it upwards. Boxes that only hold others, or hold nothing there, do not count."""
        self._boxes(nodes, end)
        for n in reversed(nodes):          # what comes later is drawn above
            if not n.view or not (0 <= x - n.view[0] < n.view[2] and 0 <= y - n.view[1] < n.view[3]):
                continue
            kids = _read(self.bus, [n], end)[0]
            self.answered(n, end)
            if "showing" not in n.states:
                continue
            if len(kids) > CHILDREN_MAX:
                raise NotThere(f"the {n.role} there has too many parts to tell what is on top")
            below = [Node(tuple(k), n.app, n) for k in kids]
            if depth and (found := self.topmost(below, x, y, end, depth - 1)):
                return [*found, n]
            if n.role not in HOLDERS or n.untold:      # what did not tell its parts may hold something there
                return [n]
        return []

    def cover(self, place, end):
        """What lies over the middle of a node inside its own window, such as a dialog drawn there, or None."""
        chain, view = place["within"], place["told"]
        x, y = view[0] + view[2] // 2, view[1] + view[3] // 2
        for here, parent in zip(chain, chain[1:]):
            keys = [k.key for k in parent.children]
            if len(keys) > CHILDREN_MAX or here.key not in keys:
                raise NotThere("what is drawn over it cannot be told: its window has too many parts, or changes just "
                               "now")
            later = parent.children[keys.index(here.key) + 1:]
            later = [n for n in later if not (n.view and any(_same(n.view[2:], size) for size in place["popups"]))]
            if later and (found := self.topmost(later, x, y, end)):
                return next((n for n in found if n.name), found[0])
        return None
