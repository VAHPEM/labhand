"""How a workflow file names a node, a window or a point, and how that is found again: a part of Gestures.

A target is {"app", "window" (its title), "role", "name"} and, where several nodes are alike, one of
  "beside": the names in the largest part of the window that holds only this one of them (a row of a list), or
  "place", "of": the how-manieth of how many.
Without a role it is the window itself. Whatever is not there exactly once is not found: no nearest one is taken.
"""
import time
import unicodedata

from atspi import SECRET, apps, walk
from windows import Refuse

MASKS = "\u2022\u25cf*"                     # as in helper.py: what a password field shows
BESIDE_MAX, NAME_MAX, AROUND = 30, 1000, 40


def nfc(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def app_name(app):
    return "" if app.name == f"pid {app.pid}" else nfc(app.name)


def below(node):
    yield node
    for child in node.children:
        yield from below(child)


def names_beside(node, top):
    """The names in the part `top`, in order, each once, without those of the node itself."""
    inside, names = {id(x) for x in below(node)}, {}
    for other in below(top):
        if other.name and id(other) not in inside:
            names[nfc(other.name)] = None
    return list(names)


def besides(equals):
    """For each of these nodes the names beside it."""
    shared, out = {}, []
    for n in equals:
        while n:
            shared[id(n)], n = shared.get(id(n), 0) + 1, n.parent
    for n in equals:
        top = n
        while top.parent and shared[id(top.parent)] == 1:
            top = top.parent
        out.append(names_beside(n, top)[:BESIDE_MAX])
    return out


def stands_beside(node, wanted):
    """Whether some part of the window around the node holds exactly these names beside it. That they are somewhere in
    the window says nothing: the row that is left can be another one."""
    top = node.parent
    while top:
        names = names_beside(node, top)
        if names[:BESIDE_MAX] == wanted:
            return True
        if len(wanted) < BESIDE_MAX and not set(names) <= set(wanted):
            return False                   # a larger part only holds more
        top = top.parent
    return False


def among(equals, one):
    """The words that tell this node from the ones that are alike."""
    if len(equals) == 1:
        return {}
    at = next(i for i, n in enumerate(equals) if n is one)
    names = besides(equals)
    if names[at] and names.count(names[at]) == 1:
        return {"beside": names[at]}
    return {"place": at + 1, "of": len(equals)}


def pick(equals, want, what):
    """The one that is meant, or the refusal that says why it cannot be told."""
    if want.get("beside"):
        wanted = [nfc(x) for x in want["beside"]]
        if len(equals) == 1:               # alone now: how large its row is cannot be told by the others
            found = [n for n in equals if stands_beside(n, wanted)]
        else:
            found = [n for n, names in zip(equals, besides(equals)) if names == wanted]
        if len(found) != 1:
            raise Refuse(f"{len(equals)} of {what}, {len(found) or 'none'} of them beside {', '.join(wanted)!r}")
        return found[0]
    of = want.get("of", 1)
    if len(equals) != of:
        raise Refuse(f"no {what}" if not equals else f"{len(equals)} of {what}, where the file says {of}: it is not "
                     "clear which one is meant")
    return equals[want.get("place", 1) - 1]


class Names:
    """Uses the fields `helper`, `bus`, `screen` and `engine` of Gestures."""

    # --- reading

    def _programs(self, wanted, end, hidden=True):
        """The programs for which wanted(program) holds, with their whole trees."""
        everything = apps(self.bus, end)
        roots = [a for a in everything if a.name != "gnome-shell" and wanted(a)]
        _, complete = walk(self.bus, roots, end, hidden)
        if not complete or self.bus.silent:
            raise Refuse("not every window could be read in time")
        return roots

    @staticmethod
    def _equals(roots, want):
        title, role, name = nfc(want["window"]), want["role"], nfc(want["name"])
        return [n for a in roots for frame in a.children if nfc(frame.name) == title for n in below(frame)
                if n.role == role and nfc(n.name) == name]

    def _named(self, key, end):
        """(the node with this key in a fresh tree, its target)."""
        mine = [a for a in apps(self.bus, end) if a.key[0] == key[0]]
        if not mine:
            raise Refuse("its program is not there any more")
        name = app_name(mine[0])
        roots = self._programs(lambda a: app_name(a) == name, end)
        node = next((n for a in roots for f in a.children for n in below(f) if n.key == key), None)
        if not node:
            raise Refuse("it is not in the tree of its program")
        frame = node
        while frame.parent.parent:
            frame = frame.parent
        out = {"app": name, "window": nfc(frame.name), "role": node.role, "name": nfc(node.name)}
        if max(map(len, out.values())) > NAME_MAX:
            raise Refuse("its name is too long to be saved")
        out.update(among(self._equals(roots, out), node))
        return node, {**out, **({} if node.visible else {"hidden": True})}

    def _find(self, want, end):
        roots = self._programs(lambda a: app_name(a) == nfc(want["app"]), end)
        what = f"{want['role']} {want['name']!r} in a window {want['window']!r} of {want['app']!r}"
        return pick(self._equals(roots, want), want, what)

    # --- windows of the shell

    def _windows_named(self, end):
        """[(window, its target without its place among equals)], the oldest first."""
        names = {a.pid: app_name(a) for a in apps(self.bus, end)}
        out = [(w, {"app": names.get(w["pid"]) or nfc(w["name"]), "window": nfc(w["title"]),
                    **({"popup": True} if w["kind"] == "popup" else {})}) for w in self.screen.windows(end)]
        return sorted(out, key=lambda x: int(x[0]["id"][1:]))

    def _window_target(self, name, end):
        there = self._windows_named(end)
        mine = next((t for w, t in there if w["id"] == name), None)
        if not mine:
            raise Refuse(f"no window {name!r}")
        equals = [w["id"] for w, t in there if t == mine]
        return {**mine, **({"place": equals.index(name) + 1, "of": len(equals)} if len(equals) > 1 else {})}

    def _find_window(self, want, end):
        plain = {"app": nfc(want["app"]), "window": nfc(want["window"]),
                 **({"popup": True} if want.get("popup") else {})}
        equals = [w for w, t in self._windows_named(end) if t == plain]
        return pick(equals, want, f"window {want['window']!r} of {want['app']!r}")

    # --- requests: a target for what was used

    def name_node(self, q, end):
        old = self.helper.refs.get(q["ref"])
        if not old:
            raise Refuse("the ref is not known")
        return {"target": self._named(old.key, end)[1]}

    def name_window(self, q, end):
        return {"target": self._window_target(q["window"], end)}

    def name_point(self, q, end):
        """The window at a point with its size, and where it begins: the point is saved from there."""
        over = self.screen.at(q["x"], q["y"], end)["window"]
        window = self.screen.window(over, end) if over else None
        if not window:
            return {"target": "none", "origin": [0, 0]}
        return {"target": {**self._window_target(over, end), "size": window["frame"][2:]},
                "origin": window["frame"][:2]}

    def _focus_now(self, end):
        """(the window with the focus or None, the key of the node in it that has it or None)."""
        window, node = self._focus_or_no(end)
        return window, node and node.key

    def name_focus(self, q, end):
        """What has the focus. `shows`: secret, plain (its text can be read), nothing (it holds no text), unknown."""
        window, key = self._focus_now(end)
        if not window:
            return {"target": "none", "key": None, "shows": "unknown"}
        if not key:
            return {"target": self._window_target(window["id"], end), "key": None, "shows": "unknown"}
        node, target = self._named(key, end)
        text = node.text or ""
        if node.role == SECRET or text and not text.strip(MASKS):
            shows = "secret"
        elif "editable" in node.states:
            shows = "plain" if text else "unknown"
        else:
            shows = "nothing"
        return {"target": target, "key": list(key), "shows": shows}

    # --- requests: is it there now?

    def find_node(self, q, end):
        """`shown` is false while it is out of view and was not so when it was saved, `ready` also while it is
        disabled."""
        n = self._find(q["want"], end)
        shown = n.visible or bool(q["want"].get("hidden"))
        return {"ref": self.helper.ref(n), "shown": shown, "ready": shown and bool(n.states & {"enabled", "sensitive"})}

    def find_window(self, q, end):
        return {"window": self._find_window(q["want"], end)["id"]}

    def find_point(self, q, end):
        """The points of the screen for points that are told from the window's corner."""
        want, points = q["want"], q["points"]
        window = {"id": "", "frame": [0, 0]} if want == "none" else self._find_window(want, end)
        if want != "none" and window["frame"][2:] != want["size"]:
            raise Refuse(f"the window {want['window']!r} is {'x'.join(map(str, window['frame'][2:]))} and was "
                         f"{'x'.join(map(str, want['size']))}: the point may be something else now")
        points = [[x + window["frame"][0], y + window["frame"][1]] for x, y in points]
        for i, (x, y) in enumerate(points):
            self._on_screen(x, y)
            if not i and (over := self.screen.at(x, y, end))["window"] != window["id"]:
                raise Refuse(f"{over['title']!r} is at the point ({x}, {y}) now")
        return {"points": points}

    def find_focus(self, q, end):
        window, key = self._focus_now(end)
        if q["want"] == "none":
            if window:
                raise Refuse(f"the window {window['title']!r} has the focus, where the file says none")
            return {}
        if not window:
            raise Refuse("no window has the focus")
        if "role" in q["want"]:
            if self._find(q["want"], end).key != key:
                raise Refuse(f"the focus is not on {q['want']['role']} {q['want']['name']!r}")
        elif self._find_window(q["want"], end)["id"] != window["id"]:
            raise Refuse(f"the window {window['title']!r} has the focus")
        elif key:
            raise Refuse("a node of the window has the focus, where the file knows of none")
        return {}

    def see_text(self, q, end):
        """Whether a text is shown: in a node, in a window or anywhere."""
        want, text = q["want"], nfc(q["text"])
        if want and "role" in want:
            nodes = [self._find(want, end)]
        else:
            roots = self._programs(lambda a: not want or app_name(a) == nfc(want["app"]), end, hidden=False)
            nodes = [n for a in roots for f in a.children if not want or nfc(f.name) == nfc(want["window"])
                     for n in below(f) if n.visible]
        for n in nodes:
            if text in nfc(n.name) or n.role != SECRET and (
                    text in nfc(n.text or "") or isinstance(n.value, (int, float)) and text == f"{n.value:g}"):
                return {}
        raise Refuse(f"the text is not shown there ({len(nodes)} nodes were looked at)")

    def around(self, q, end):
        """The part of the tree around a target that was not found, as in ui_tree: its window, else every one."""
        want = q["want"] if isinstance(q["want"], dict) else {}
        end = min(end, time.monotonic() + 5)
        roots = [a for a in apps(self.bus, end) if a.name != "gnome-shell"]
        walk(self.bus, roots, end)
        title = nfc(want.get("window", ""))
        frames = [(a, f) for a in roots for f in a.children if f.visible]
        frames = [(a, f) for a, f in frames
                  if want and app_name(a) == nfc(want["app"]) and nfc(f.name) == title] or frames
        rows = []
        for a, frame in frames:
            rows.append((0, f"program {a.name!r} pid {a.pid}", None))
            rows += [(1, None, frame), *self.helper.shown(frame, 2, frame)]
        role, name, best = want.get("role"), nfc(want.get("name", "")).casefold(), (0, 0)
        for i, (_, _, n) in enumerate(rows):
            if n and role:
                near = 2 * (nfc(n.name).casefold() == name) + (n.role == role)
                best = max(best, (near, -i))
        first = max(0, min(-best[1] - AROUND // 2, len(rows) - AROUND))
        lines = [text or self.helper.line(n, depth) for depth, text, n in rows[first:first + AROUND]]
        if len(rows) > AROUND:
            lines.append(f"... {len(rows) - AROUND} more nodes: ui_tree shows them")
        return {"tree": "\n".join(lines)}


REQUESTS = ("name_node", "name_window", "name_point", "name_focus", "find_node", "find_window", "find_point",
            "find_focus", "see_text", "around")
