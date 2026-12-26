"""Ranges, rectangles and the boxes that light up, for proof.py. Runs in the helper."""
from atspi import Node

EDGE = 3                                   # pixels at the edge of a box that do not count
GAP_MIN = 12                               # pixels: less room holds nothing that could be taken for a button
# roles: lit under the pointer as a rule; not lit by it, though not plain
LIGHT = {"button", "toggle button", "list item", "switch", "menu item", "link", "tab", "radio button"}
FIELDS = {"text box", "entry", "text", "password text"}


def cut(a, b):
    low, high = max(a[0], b[0]), min(a[1], b[1])
    return (low, high) if low <= high else None


def without(rect, hole):
    """The parts of a rectangle (one range per axis) that are not in another one."""
    if not all(cut(rect[a], hole[a]) for a in (0, 1)):
        return [rect]
    (x0, x1), (y0, y1) = rect
    (a0, a1), (b0, b1) = hole
    mid = max(x0, a0), min(x1, a1)
    parts = [((x0, a0 - 1), rect[1]), ((a1 + 1, x1), rect[1]), (mid, (y0, b0 - 1)), (mid, (b1 + 1, y1))]
    return [p for p in parts if p[0][0] <= p[0][1] and p[1][0] <= p[1][1]]


def around(box, a, b):
    """Whether one rectangle that holds these two points, both beside the box, would lie over a part of the box too: so
    for points on opposite sides, and for points left of it and below it."""
    inside = [min(EDGE, (n - 1) // 2) for n in box[2:]]
    return not any(all(box[i] <= p[i] < box[i] + box[i + 2] for i in (0, 1)) for p in (a, b)) and all(
        cut(sorted((a[i], b[i])), (box[i] + inside[i], box[i] + box[i + 2] - 1 - inside[i])) for i in (0, 1))


def widest(shifts):
    """Without those that lie inside another one: they say nothing of their own."""
    out = []
    for s in sorted(shifts, key=lambda s: -(s[0][1] - s[0][0] + 1) * (s[1][1] - s[1][0] + 1)):
        if not any(all(o[a][0] <= s[a][0] and s[a][1] <= o[a][1] for a in (0, 1)) for o in out):
            out.append(s)
    return out


def above(n):
    """The parents of a node, the nearest first."""
    out = []
    while n := n.parent:
        out.append(n)
    return out


def order(top):
    """n.at and n.last: a node, and the last one below it, in the order of the tree."""
    todo, at = [(top, False)], 0
    while todo:
        n, done = todo.pop()
        if done:
            n.last = at
        elif n.shown:
            at += 1
            n.at = at
            todo += [(n, True), *((k, False) for k in reversed(n.children))]


def gaps(parent):
    """The free room between the children of a node and before the first, as nodes that react: a thing may be there
    that the program does not tell. The room behind the last is as large as the padding: see Proof._before."""
    out, kids = [], [k.view for k in parent.children if k.shown and k.view and min(k.view[2:]) > 0]
    if not kids or not parent.view:
        return out
    for axis in (0, 1):
        end = parent.view[axis]
        for low, high in sorted((v[axis], v[axis] + v[axis + 2]) for v in kids):
            if low - end >= GAP_MIN:
                gap = Node(("", ""), parent.app, parent)
                gap.role, gap.states, gap.axis = "button", {"enabled"}, axis
                gap.at = gap.last = parent.at + 0.5        # below its parent, and beside the children
                gap.view = [*parent.view]
                gap.view[axis], gap.view[axis + 2] = end, low - end
                out.append(gap)
            end = max(end, high)
    return out


class Box:
    """Something lit: where, where the pointer was, and {node: how far it is from its told place if it was this}."""

    def __init__(self, box, at):
        self.box, self.at, self.whys, self.dark, self.sides, self.whole = box, at, {}, [], False, False

    def has(self, x, y):
        return all(self.box[a] <= p < self.box[a] + self.box[a + 2] for a, p in enumerate((x, y)))

    def beside(self, far):
        """Points on its four sides, at its middle: level with its edge, a node a little further on would not count."""
        self.sides = True
        x, y, w, h = self.box
        return [(x + w + far, y + h // 2), (x - far, y + h // 2), (x + w // 2, y + h + far), (x + w // 2, y - far)]
