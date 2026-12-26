"""Where a node really is, when the program tells its place without the padding around it (GTK4). Runs in the helper.

The unknown is how much further right and down the node is than told: at least 0, at most the room that its ancestors
leave. A widget under the pointer is drawn in another colour, so a picture gives the true box of *some* widget, never
its name: the button above may light up just where this one was told. So the pointer is put on several places, and
after each one only those shifts are kept under which a known node can be there. Nodes below the same parents share
their parents' part of the shift; the rest is taken as unknown, which keeps a shift too many, never one too few. A place
is proven when one point lies in the node under every shift that is left. Else the click is refused.

What is assumed, and why an error there ends in a refusal:
- The box is any part of its node: the screen's edge, a scrolled parent or a layer may cut it. So each node that is as
  large or larger explains it, with all the shifts that this allows (`_spans`).
- A larger node is ruled out only by the pointer: where it stands in the node and the box is dark, the node is not what
  was lit. That does not count where another known node may lie in between (`_hidden`). A layer that the program
  does not tell may be there too: a node that is lit as a rule (LIGHT) must be dark at two points that no rectangle can
  hide without a part of the box (`around`). Others, and text fields (FIELDS), stay dark in GTK: one point will do.
- The box may also be larger than its node, by a glow (GLOW), and cut besides, or be several things at once, such as a
  row and the scroll bar that shows up: when no node is about as large as it, every node with the pointer explains it.
- Our node may stay dark: darkness rules out no shift. It only chooses where to look next. But a node that is lit as a
  rule is clicked only where it was lit.
- What says that it is disabled is not lit: GTK gives it no pointer. All others may be.
- Something unknown may be lit. A box that no node explains, or none under the shifts that are left, refuses: one of
  the boxes was read wrongly. And no point counts before the pointer was also beside its box (`_sides`), where a
  neighbour that was taken for our node, or our node itself, shows. A thing that the program does not tell leaves a gap
  between those it does tell, so a gap that is large enough explains a box too (`gaps`); behind the last one it leaves
  none, but then a thing is lit one step before where the first should be (`_before`), if two are told. Not caught: an
  untold thing in a gap of more than GAP times its length, or behind the only told one. That much free room is
  ordinary; to doubt all of it would refuse most clicks.
Pictures choose the point only: for a node that takes the focus when it is pressed, its program confirms it (press.py).
- A window that opens meanwhile, such as a tooltip, is not a box: that picture says nothing.
"""
import time

import picture
from atspi import A, PLAIN, Fail, Node, states_of
from boxes import FIELDS, LIGHT, Box, above, around, cut, gaps, order, widest, without
from place import INSIDE, room, usual
from windows import Refuse

NODES_MAX = 3000
LOOKS_MAX = 40                             # places the pointer is put on, about 0.1 s each
SEARCHED = 100                             # paddings up to this are searched for a first thing that is lit
IDLE_MAX = 12                              # so many places in a row that rule out nothing: more will not either
SECONDS, SPARE = 8, 2                      # the search, and what is kept of the request for the click after it
RING = 3.5                                 # GTK shows the focus so long after a key: its end would look like a light
SHIFTS_MAX = 400
DRAWN_LESS, DRAWN_MORE = 8, 4              # the lit part of a whole node: smaller (its border) or larger (a shadow)
GLOW = 40                                  # so much larger may it be for a node that is lit as a rule
SLACK = 2
BESIDE = 9                                 # how far beside a box is looked
SIDES_MAX = 3                              # of so many boxes at once, of the others when nothing else tells more
PIECES_MAX = 60
GAP = 3                                    # a gap up to so many times as long as a box may hold what was lit
MANY = 24                                  # shifts, and nodes for each, that are looked at to choose the next place


class Proof:
    def __init__(self, gestures, place, end):
        time.sleep(max(0, min(gestures.engine.keyed + RING - time.monotonic(), end - time.monotonic() - SPARE)))
        self.g, self.last, self.end = gestures, end, min(end - SPARE, time.monotonic() + SECONDS)
        self.origin, self.window = place["origin"], place["window"]["id"]
        self.nodes = self._tree(place["within"][-1], end)
        self.node = next((n for n in self.nodes if n.key == place["within"][0].key), None)
        if not self.node or not self.node.view:
            raise Refuse("its window does not show this node")
        self.above = above(self.node)
        self.most = [sum(a.room[axis] for a in self.above) for axis in (0, 1)]
        for n in self.nodes:
            self._relate(n)
        order(self.nodes[0])
        self.gaps = [g for n in self.nodes for g in gaps(n)]
        for g in self.gaps:
            self._relate(g)
        self.looked, self.found, self.dark_at = [], [], []

    def _tree(self, top, end):
        """Everything shown on the surface, each with its told box and `room`, the most its padding can be."""
        out, level = [], [Node(top.key, top.app)]
        while level:
            if len(out) + len(level) > NODES_MAX:
                raise Refuse("the window has too many parts to tell the place of this node for sure: take "
                             "ui_screenshot and click the point")
            answers = self.g.bus.many([c for n in level for c in (
                (n.key, A + "Accessible", "GetRoleName", None), (n.key, A + "Accessible", "GetState", None),
                (n.key, A + "Component", "GetExtents", "(u)", 1), (n.key, A + "Accessible", "GetChildren", None))], end)
            if slow := next((a for a in answers if isinstance(a, Fail) and a.kind in ("slow", "gone")), None):
                raise slow
            below = []
            if any(isinstance(a, Fail) for i, a in enumerate(answers) if i % 4 != 2):
                raise Refuse("the window changes just now, so the place of this node cannot be told for sure")
            for i, n in enumerate(level):
                role, states, view, kids = (None if isinstance(a, Fail) else a[0] for a in answers[4 * i:4 * i + 4])
                n.role, n.states, n.view = role or "", states_of(states or [0]), view
                n.shown = "showing" in n.states or not n.parent
                if n.shown:
                    out.append(n)
                    n.children = [Node(tuple(k), n.app, n) for k in kids or []]
                    below += n.children
            level = below
        for n in out:
            both = [room(n.view, n.children, axis) if n.view else (max(self.g.screen.size), True) for axis in (0, 1)]
            n.room, n.over = [b[0] for b in both], [b[1] for b in both]
        return out

    def _relate(self, n):
        """What of the shift this node shares with ours, and what each has alone: the most, and the usual."""
        over, mine = above(n), {id(a) for a in self.above}
        both = [a for a in over if id(a) in mine]
        ids = {id(a) for a in both}
        n.shares, n.alone, n.ours, n.guess, n.our_guess = [], [], [], [], []
        for axis in (0, 1):
            alone = [a.room[axis] for a in over if id(a) not in ids]
            ours = [a.room[axis] for a in self.above if id(a) not in ids]
            n.shares.append(sum(a.room[axis] for a in both))
            n.alone.append(sum(alone))
            n.ours.append(sum(ours))
            n.guess.append(sum(map(usual, alone)))
            n.our_guess.append(sum(map(usual, ours)))
        # what stands in something disabled is disabled too, whatever it says of itself
        n.reacts = bool(n.view) and min(n.view[2:]) > 0 and all(a.states & {"enabled", "sensitive"} for a in [n, *over])

    # --- what a lit box says

    def _spans(self, n, box, at, several):
        """How far `n` is from its told place, one range per axis, if it was lit in this box; None: it was not.
        `several`: the box may be more than one thing, so a smaller node counts too."""
        less = [n.view[a + 2] - box[a + 2] for a in (0, 1)]
        glow = min(less) >= -GLOW and (n.role in LIGHT or n.role not in PLAIN)
        if min(less) < -DRAWN_MORE and not glow and not several:
            return None
        out = []
        for a in (0, 1):
            ends = box[a] - n.view[a], box[a] - less[a] - n.view[a]
            # with a glow and a cut the node may start behind the box, or end before it, by no more than the glow; the
            # other side shows how wide that is, except at the edge of the screen, which may cut both
            more = SLACK + (0 if not glow else GLOW if self._at_edge(box, a) else
                            max(0, min(0, less[a]) - less[1 - a]) if less[1 - a] < -DRAWN_MORE else 0)
            span = cut((min(ends) - more, max(ends) + more), (0, n.shares[a] + n.alone[a]))
            # GTK lights a thing also when the pointer is just behind its end; the box ends there too, but for a glow
            end = SLACK if min(less) < -DRAWN_MORE or more > SLACK or min(
                at[a] - box[a], box[a] + box[a + 2] - at[a]) <= SLACK else 0
            span = span and cut(span, (at[a] - n.view[a] - n.view[a + 2] + 1 - end, at[a] - n.view[a] + end))
            if not span:
                return None
            out.append(span)
        return tuple(out)

    def _at_edge(self, box, a):
        low = box[a] + self.origin[a]
        return low <= 1 or low + box[a + 2] >= self.g.screen.size[a] - 1

    def _where(self, n, shifts, axis):
        """(the least, the most) that a node can be from its told place under these shifts of ours."""
        low, high = min(s[axis][0] for s in shifts), max(s[axis][1] for s in shifts)
        return max(0, low - n.ours[axis]), min(n.shares[axis], high) + n.alone[axis]

    def _hidden(self, n, x, y, shifts):
        """Whether something that is neither in `n` nor around it may lie at this point: the pointer is on that."""
        for m in self.nodes:
            if m.view and not (n.at <= m.at <= n.last or m.at <= n.at <= m.last):
                for axis, p in enumerate((x, y)):
                    low, high = self._where(m, shifts, axis)
                    if not low <= p - m.view[axis] < high + m.view[axis + 2]:
                        break
                else:
                    return True
        return False

    def _ours_if(self, n, span):
        """The shifts of our node when `n` is so far from its told place; None: that cannot be."""
        shared = [cut((span[a][0] - n.alone[a], span[a][1]), (0, n.shares[a])) for a in (0, 1)]
        return tuple((low, high + n.ours[a]) for a, (low, high) in enumerate(shared)) if all(shared) else None

    def _rule_out(self, found, at):
        """The pointer was at this point and the box was dark: no node is it that has the pointer there."""
        def hole(n, at):
            out = tuple((p - n.view[a] - n.view[a + 2] + 1 + SLACK, p - n.view[a] - SLACK) for a, p in enumerate(at))
            return out if all(low <= high for low, high in out) else None
        across = [p for p in found.dark if around(found.box, at, p)]
        found.dark.append(at)
        for n, spans in list(found.whys.items()):
            if not (here := hole(n, at)):
                continue
            holes = [((at,), here)]
            if n.role in LIGHT or n.role not in PLAIN and n.role not in FIELDS:
                holes = [((at, p), both) for p in across if (there := hole(n, p))
                         and all(both := [cut(here[a], there[a]) for a in (0, 1)])]
            for points, gone in holes:
                left = []
                for s in spans:
                    inside = tuple(cut(s[a], gone[a]) for a in (0, 1))
                    if not all(inside) or not (ours := self._ours_if(n, inside)) or any(
                            self._hidden(n, *p, [ours]) for p in points):
                        left.append(s)
                    else:
                        left += without(s, gone)
                spans = left if len(left) <= PIECES_MAX else spans
            found.whys[n] = spans
            if not spans:
                del found.whys[n]

    def _keep(self, shifts, found):
        """{shift: times it was contradicted by darkness}: those that also explain this box."""
        whys = set()
        for n, spans in found.whys.items():
            for span in spans:
                if ours := self._ours_if(n, span):
                    whys.add(ours)
        whys = widest(whys)
        out = {}
        for old, dark in shifts.items():
            for why in whys:
                if (x := cut(old[0], why[0])) and (y := cut(old[1], why[1])):
                    out[x, y] = min(dark, out.get((x, y), dark))
        out = {s: out[s] for s in widest(out)}
        if not out:
            raise Refuse("something is lit in this window that does not fit what the program tells of it, so the place "
                         f"of this {self.node.role} is not sure: take ui_screenshot(ref) and click the point")
        if len(out) > SHIFTS_MAX:
            raise Refuse("too much in this window looks the same to tell this node from what is beside it: take "
                         "ui_screenshot(ref) and click the point")
        return out

    def _point(self, shifts):
        """A point of the surface that is in our node, and in view, under each of the shifts; or None."""
        out = []
        for axis in (0, 1):
            told, size = self.node.view[axis], self.node.view[axis + 2]
            low = told + max(s[axis][1] for s in shifts)
            high = told + size + min(s[axis][0] for s in shifts)
            between = 0
            for a in self.above:           # what sticks out of a scrolled parent is not there to be clicked
                between += a.room[axis]
                if a.over[axis] and a.view:
                    low = max(low, a.view[axis] + max(s[axis][1] for s in shifts))
                    least = max(0, min(s[axis][0] for s in shifts) - between)
                    high = min(high, a.view[axis] + a.view[axis + 2] + least)
            edge = min(INSIDE, size // 4)  # on its first pixels GTK takes a press, but does not click
            if high - low < 2 + 2 * edge:
                return None
            out.append((low + edge, high - edge))
        for f in self.found:               # where it was lit nothing lies over it
            lit = [cut(out[a], (f.box[a] + 1, f.box[a] + f.box[a + 2] - 2)) for a in (0, 1)]
            if self.node in f.whys and all(lit):
                out = lit
                break
        return [(low + high) // 2 for low, high in out]

    # --- where to look

    def _guess(self, n, shift):
        """The box of a node on the surface under a shift of ours; a guess where the two do not share all parents."""
        out = []
        for axis in (0, 1):
            shared = min(max(0, sum(shift[axis]) // 2 - n.our_guess[axis]), n.shares[axis])
            out.append(n.view[axis] + shared + n.guess[axis])
        return (*out, *n.view[2:])

    def _seen_at(self, x, y):
        return any(f.whole and f.has(x, y) for f in self.found) or self._looked_at(x, y)

    def _looked_at(self, x, y):
        return any(abs(x - a) < 4 and abs(y - b) < 4 for a, b in self.looked)

    def _first(self):
        """Places for the start, while nothing was lit yet: this node, then what is near it, under usual paddings."""
        def far(n):
            return abs(n.view[0] - self.node.view[0]) + abs(n.view[1] - self.node.view[1])
        half = [sum(usual(a.room[axis]) for a in self.above) for axis in (0, 1)]
        some = [n for n in self.nodes if n.reacts and n is not self.node and n not in self.above
                and (n.role in LIGHT or n.role not in PLAIN)]
        near = sorted(some, key=lambda n: (n.role not in LIGHT, sum(n.alone) + sum(n.ours) > 0, far(n)))[:6]
        # the first of a list: where it is lit, nothing of the list can be further down than that
        ahead = [n for n in some if n.role in LIGHT and not sum(n.alone)]
        near = sorted(ahead, key=lambda n: n.view[0] + n.view[1])[:1] + near
        whole = [m if m <= 80 else h for m, h in zip(self.most, half)]
        for n, shift in [(self.node, half), *((n, half) for n in near), (self.node, (0, 0)), (self.node, whole)]:
            yield self._guess(n, tuple((s, s) for s in shift))
        x, y, w, h = self.node.view
        steps = [range(0, min(m, SEARCHED) + 1, max(8, size * 3 // 4)) for m, size in zip(self.most, (w, h))]
        for sx, sy in sorted(((a, b) for a in steps[0] for b in steps[1]), key=sum):
            yield x + sx, y + sy, w, h

    def _next(self, shifts):
        """The place that tells most: lit, it rules out the shifts under which nothing is there."""
        some = sorted(shifts, key=lambda s: (shifts[s], s))
        least = shifts[some[0]]
        step = max(1, len(some) // MANY)
        some = some[::step]
        near = sorted((n for n in self.nodes if n.reacts and (n.role not in PLAIN or n.role == "list item")),
                      key=lambda n: (sum(n.ours) + sum(n.alone) > 0,
                                     abs(n.view[0] - self.node.view[0]) + abs(n.view[1] - self.node.view[1])))
        near = near[:3 * MANY]
        there = {}
        for i, shift in enumerate(some):
            for n in near:
                box = self._guess(n, shift)
                there.setdefault((box[0] // 6, box[1] // 6), []).append((i, box))
        best = (0, 0, None)
        for (a, b), here in there.items():
            around = [e for dx in (-1, 0, 1) for dy in (-1, 0, 1) for e in there.get((a + dx, b + dy), [])]
            for _, box in here:
                x, y = box[0] + box[2] // 2, box[1] + box[3] // 2
                if self._seen_at(x, y) or not self._ours(x, y):
                    continue
                with_it = {i for i, o in around if all(abs(p - q) <= 5 for p, q in zip(o, box))}
                likely = {i for i, s in enumerate(some) if shifts[s] == least}
                score = (min(len(with_it & likely), len(likely - with_it)), len(some) - len(with_it)
                         if with_it & likely else 0)
                if score > best[:2]:
                    best = (*score, box)
        return best[2]

    def _ours(self, x, y):
        return all(0 <= p + o < size for p, o, size in zip((x, y), self.origin, self.g.screen.size))

    def _look(self, x, y):
        """Put the pointer on a point of the surface: whether the picture tells something. Then `lit` is the box there,
        on the surface, or None."""
        self.looked.append((x, y))
        sx, sy = x + self.origin[0], y + self.origin[1]
        if not self._ours(x, y) or self.g.screen.at(sx, sy, self.last)["window"] != self.window:
            return False
        self.g.engine.move(sx, sy)
        self.now = self.g.shot(self.last)
        if {w["id"] for w in self.g.screen.windows(self.last)} != self.windows:
            return False
        self.lit = None
        for narrow in (False, True):       # narrow: the thing at the pointer, without what lights up beside it
            lit = picture.lit(self.dark, self.now, sx, sy, narrow)
            lit = lit and (lit[0] - self.origin[0], lit[1] - self.origin[1], *lit[2:])
            if not self.lit or lit and self._whole(lit):
                self.lit = lit
            if not lit or self._whole(lit):
                break
        return True

    def _whole(self, box):
        """Whether some node is about as large as this box."""
        return any(n.reacts and all(-DRAWN_MORE <= n.view[a] - box[a] <= DRAWN_LESS for a in (2, 3))
                   for n in self.nodes)

    def _learn(self, x, y, shifts):
        """What the last picture says about the boxes; returns the shifts that are left."""
        if self.lit:
            new = Box(self.lit, (x, y))
            some = [n for n in self.nodes if n.reacts] + [
                g for g in self.gaps if g.reacts and g.view[g.axis + 2] <= GAP * new.box[g.axis + 2]]
            new.whole = self._whole(new.box)
            new.whys = {n: [s] for n in some if (s := self._spans(n, new.box, new.at, not new.whole))}
            self.found.append(new)
            for p, shot in self.dark_at:
                if self._same(shot, new):
                    self._rule_out(new, p)
        for f in self.found:
            if not f.has(x, y) and self._same(self.now, f):
                self._rule_out(f, (x, y))
            shifts = self._keep(shifts, f)
        self.dark_at = [*self.dark_at[-3:], ((x, y), self.now)]
        return shifts

    def _same(self, shot, found):
        """Whether it is dark again where the pointer was when this box was lit. Not the whole box: a scroll bar that
        shows up over its end is another thing."""
        (x, y), (dx, dy) = found.at, self.origin
        return not picture.differs(self.dark, shot, x + dx - 3, y + dy - 3, x + dx + 4, y + dy + 4)

    def _sides(self, point, shifts):
        """What is still to be looked at before a point counts: itself, and beside the box in which it lies, or which is
        next to it."""
        def far(f):
            return sum(max(f.box[a] - point[a], point[a] - f.box[a] - f.box[a + 2], 0) for a in (0, 1))
        near = min(self.found, key=far, default=None)
        if near and not self._seen_at(*point):
            return [tuple(point)]
        if near and not near.sides:
            return near.beside(BESIDE)
        return [p for p in self._before(shifts) if not self._looked_at(*p)] if near else []

    def _before(self, shifts):
        """One step before the first of the things in a row that are like ours: nothing may be lit there."""
        for a in [self.node, *self.above]:
            like = [k for k in a.parent.children if k.shown and k.view and k.role == a.role] if a.parent else []
            for axis in (0, 1):
                row = sorted((k for k in like if abs(k.view[axis ^ 1] - a.view[axis ^ 1]) < 4),
                             key=lambda k: k.view[axis]) if a.view else []
                if len(row) > 1:
                    (*at, w, h), step = self._guess(row[0], next(iter(shifts))), row[1].view[axis] - row[0].view[axis]
                    middle = [at[0] + w // 2, at[1] + h // 2]
                    middle[axis] -= max(step, row[0].view[axis + 2] // 2 + BESIDE)
                    return [tuple(middle)]
        return []

    def point(self):
        """The proven point on the screen; raises Refuse."""
        width, height = self.g.screen.size
        shifts, first = {tuple((0, m) for m in self.most): 0}, self._first()
        left = self.node.view[0] + self.origin[0] < width // 2
        self.g.engine.move(*((width - 2, height // 2) if left else (1, height // 2)))
        idle, beside, proven = 0, [], None
        time.sleep(0.25)               # what the pointer left fades
        self.dark = self.g.shot(self.last)
        self.windows = {w["id"] for w in self.g.screen.windows(self.last)}
        while len(self.looked) < LOOKS_MAX and time.monotonic() < self.end:
            point = self._point(shifts)
            if point and not beside and not (beside := self._sides(point, shifts)):
                proven = point
                break
            if not beside and (unseen := [f for f in self.found[:SIDES_MAX] if not f.sides]):
                beside = unseen[0].beside(BESIDE)   # it rules out what is around the box
            at, box = beside.pop(0) if beside else None, None
            if at:
                if self._looked_at(*at):
                    continue
            else:
                box = self._next(shifts) if self.found else None
                if not box and (unseen := [f for f in self.found if not f.sides]):
                    beside = unseen[0].beside(BESIDE)
                    continue
                box = box or next(first, None)
                if not box or idle > IDLE_MAX:
                    break
                at = box[0] + box[2] // 2, box[1] + box[3] // 2
                if self._seen_at(*at):
                    continue
                idle += bool(self.found)
            if not self._look(*at):
                continue
            kept = self._learn(*at, shifts)
            if kept.keys() != shifts.keys():
                idle = 0
            if not self.lit and box:
                kept = {s: d + any(n.reacts and n.role not in PLAIN and all(
                    abs(p - q) <= 5 for p, q in zip(self._guess(n, s), box)) for n in self.nodes)
                        for s, d in kept.items()}
            shifts = kept
        # a button that stays dark there: something may lie over it that the program does not tell
        dark = self.node.role in LIGHT and self.found and not any(f.has(*proven or (-1, -1)) for f in self.found)
        if proven and not dark and not self._hidden(self.node, *proven, shifts):
            return proven[0] + self.origin[0], proven[1] + self.origin[1]
        late = "the time was too short for enough pictures" if time.monotonic() >= self.end else \
            "pictures do not show which of the things there it is"
        raise Refuse(f"the program does not tell the place of this {self.node.role} exactly, and {late}, so a click "
                     "might hit what is beside it: take ui_screenshot(ref) and click the point")
