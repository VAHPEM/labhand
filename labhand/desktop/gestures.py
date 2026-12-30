"""What the helper does with the pointer and the keys: the requests behind ui_click, ui_drag, ui_scroll, ui_key and
ui_type. Each says what was looked at afterwards. Those about windows and pictures are in windows.py.
"""
import contextlib
import json
import time

import engine
import keys
from atspi import A, PROPS, SECRET, Fail, Node, _read, apps, characters, in_utf16, position
from naming import Names
from place import NotThere, Places, Screen
from press import Back
from windows import SETTLE_S, Refuse, Windows, listed

LOOK_S = 0.4                               # how long an effect is waited for; a tooltip opens later than that
SEEN = {"checked", "pressed", "selected", "expanded", "collapsed", "indeterminate", "focused", "showing"}
LOOKED = "looked at: the node there, the windows; read the window or take a picture to see the effect"
WATCHED = 40
NO_WINDOW = "no window lies there"


class Gestures(Windows, Names):
    untold = ""                            # why the last _nodes_at could not tell what lies there

    def __init__(self, helper):
        self.helper, self.bus, self.state = helper, helper.bus, helper.state
        self.screen = Screen(helper.session, self.state["width"], self.state["height"])
        self.places = Places(self.bus, self.screen)
        self.engine = engine.Engine(helper.session.con, *self.screen.size)
        self.raised, self.busy = None, False

    # --- effects

    def _watch(self, nodes, end):
        """What of these nodes and of the windows can change by an input."""
        nodes = [Node(n.key, n.app) for n in nodes[:WATCHED]]
        _read(self.bus, nodes, end)
        # what a program did not tell in time is no state of the node, neither before the input nor after it
        seen = {n.key: "silent" if n.key[0] in self.bus.silent else "gone" if n.fail in ("gone", "missing") else
                None if n.fail else (n.states & SEEN, n.name, n.text, n.value, n.view) for n in nodes}
        return nodes, seen, {w["id"]: w for w in self.screen.windows(end)}

    def _effect(self, before, end, seconds=LOOK_S, but=frozenset()):
        """What changed since: {changed, opened, closed}, asked again until something did or the time is over.
        `but`: states that do not count."""
        nodes, seen, windows = before
        until, out, silent = min(end, time.monotonic() + seconds), {}, "silent" in seen.values()
        while True:
            _, now, there = self._watch(nodes, end)
            for key, old in seen.items():
                new = now[key]
                if new == "silent":
                    silent = True
                if not isinstance(old, tuple) or new is None or new == "silent":
                    continue
                if new == "gone":
                    out.setdefault("changed", []).append("gone")
                    continue
                more = sorted((old[0] ^ new[0]) - but) + [name for name, a, b in zip(("name", "text", "value", "place"),
                                                                             old[1:], new[1:]) if a != b]
                if more:
                    out.setdefault("changed", []).extend(more)
            if "changed" in out:
                out["changed"] = sorted(set(out["changed"]))
            for word, some, others in (("opened", there, windows), ("closed", windows, there)):
                if new := [w for name, w in some.items() if name not in others]:
                    out[word] = [{"id": w["id"], "title": w["title"], "kind": w["kind"]} for w in new]
            if out or silent or time.monotonic() >= until:
                self.busy = silent
                return out
            time.sleep(0.03)

    def _undone(self, back, before, end):
        """What to answer after a click that was taken back. It is `refused` only when no effect was seen:
        not everything lets a press be taken back. That the focus moved is no effect, the text says it already."""
        effect, self.busy = None, False
        with contextlib.suppress(Fail, json.JSONDecodeError):
            effect = self._effect(before, end, but={"focused"})
        if effect:
            what = effect.get("changed", []) + [f"{word} the window {w['title']!r} ({w['id']})" for word in (
                "opened", "closed") for w in effect.get(word, [])]
            return Refuse(f"{back}; but since the press something changed near it: {', '.join(what)}. Look at the "
                          "window before you click again", "unverified")
        if effect is None or self.busy:
            return Refuse(f"{back}; whether it had an effect is not known, because there was no answer in time: look "
                          "at the window before you click again", "unverified")
        return Refuse(f"{back}; no effect was seen: {back.advice}", back.status)

    def _said(self, effect, what=LOOKED, **more):
        if effect:
            return {**more, **effect}
        if self.busy:
            return {**more, "status": "unverified", "reason": "it was sent, but the program did not answer in time "
                    "afterwards; what it did is not known yet: read the window later"}
        return {**more, "status": "unverified", "reason": f"it was sent, but nothing was seen to change ({what})"}

    # --- finding the point

    def _on_screen(self, x, y, name=""):
        width, height = self.screen.size
        if not (0 <= x < width and 0 <= y < height):
            raise Refuse(f"the point {name}({x}, {y}) is not on the screen of {width}x{height}")

    def _nodes_at(self, x, y, end):
        """The node at a point of the screen and a few above it, as far as the program tells; else []. `untold` says why
        when that is because it could not be told, and is "" when nothing special lies there."""
        self.untold = ""
        try:
            over = self.screen.at(x, y, end)["window"]
            window = self.screen.window(over, end) if over else None
            if not window:
                self.untold = NO_WINDOW
                return []
            for app in apps(self.bus, end):
                if app.pid != window["pid"]:
                    continue
                kids = self.bus.one(end, app.key, A + "Accessible", "GetChildren", None)
                frames = [Node(tuple(k), app.name) for k in kids]
                _read(self.bus, frames, end)
                for frame in frames:
                    if (origin := self.places.origin(frame, window, end)) is None or self.places.window_of(
                            frame, app.pid, end)["id"] != window["id"]:
                        continue
                    return self.places.topmost([frame], x - origin[0], y - origin[1], end)[:4]
            self.untold = "its program does not tell where its parts are"
        except Fail as e:                  # it is only what is looked at; in a hidden session no input depends on it
            self.untold = "its program did not answer in time" if e.kind == "slow" else f"its program answered: {e}"
        except NotThere as e:
            self.untold = str(e)
        return []

    def _raise(self, window, end):
        """Bring a window to the front; what was there before is kept for _put_back."""
        there = self.screen.windows(end)
        if not self.raised:
            self.raised = window, next((w for w in there if w["focused"]), None)
        return self.screen.do(window["id"], "focus", end)

    def _put_back(self):
        """After a refusal: the focus goes back to the window that had it. Returns what to say about it."""
        if not self.raised:
            return ""
        (window, before), self.raised = self.raised, None
        if before and before["id"] == window["id"]:
            return ""
        end = time.monotonic() + 1
        said = f"; for this the window {window['title']!r} ({window['id']}) was raised"
        with contextlib.suppress(Fail, json.JSONDecodeError):
            if window["minimized"]:
                self.screen.do(window["id"], "minimize", end)
                said += " and minimized again"
            if not before:
                return said + "; no window had the focus before"
            said += f", {before['title']!r} ({before['id']}) had the focus before"
            self.screen.do(before["id"], "focus", end)
            while time.monotonic() < end:
                now = self.screen.windows(end)
                if any(w["focused"] and w["id"] == before["id"] for w in now) and not (
                        window["minimized"] and any(w["id"] == window["id"] and not w["minimized"] for w in now)):
                    return said + " and has it again"
                time.sleep(0.03)
        return said + " and may not have it now"

    def _belongs(self, name, window, end):
        """Whether a window is a dialog or menu of another one: it stays above it, however that one is raised."""
        there, seen = {w["id"]: w for w in self.screen.windows(end)}, set()
        while (w := there.get(name)) and name not in seen:
            seen.add(name)
            name = w["parent"]
            if name == window["id"]:
                return True
        return False

    def _point_of(self, ref, end):
        """(x, y, place) of a node, with its window in front there; x is None when only pictures can tell the point.
        Never a point where something else is on top. What can be refused is refused before a window is raised."""
        node = self.helper.node(ref, end)
        self.engine.open()                 # a session without a keyboard has no active window
        raised, until = False, min(end, time.monotonic() + SETTLE_S)
        while True:
            retry = time.monotonic() < until
            try:
                place = self.places.locate(node, end)
            except NotThere as e:
                self.places.answered(node, end)        # else it was only not told
                if retry and "yet" in str(e) or retry and "size" in str(e):
                    time.sleep(0.05)       # a window that just opens or changes its size
                    continue
                raise Refuse(str(e)) from None
            window = place["window"]
            top = window
            while top["kind"] == "popup" and (above := self.screen.window(top["parent"], end)):
                top = above
            over = self.places.cover(place, end)
            self.places.answered(node, end)
            if over:
                raise Refuse(f"the {over.role} {over.name!r} lies over this {node.role} inside the window")
            x, y = place["point"] or place["middle"]
            over = {"window": ""} if top["minimized"] else self.screen.at(x, y, end)
            mine = over["window"] == window["id"]
            if mine and (place["point"] or top["focused"]):
                return x if place["point"] else None, y, place
            stays = over["window"] and self._belongs(over["window"], top, end) and not mine
            if not raised and not stays:   # only the active window answers to the pointer
                raised = self._raise(top, end)
            elif not retry and mine:
                raise Refuse(f"the window {top['title']!r} ({top['id']}) does not get the focus")
            elif not retry:
                what = f"the window {over['title']!r} ({over['window']})" if over["window"] else \
                    f"a part of the shell ({over.get('title', '')})"
                raise Refuse(f"{what} covers this {node.role} and stays above it")
            time.sleep(0.03)

    def shot(self, end):
        """A picture of the screen, to be compared with another one."""
        import picture
        self.helper.check()
        return picture.screen(self.helper.session.con, end)

    def _prove(self, place, end, clicks=True):
        """(the point of a node whose place the program tells only roughly, the Press for a click on it); proof.py
        and press.py say how."""
        from picture import NoPicture      # it loads GStreamer
        from press import Press
        from proof import Proof
        try:
            for _ in range(2):
                proof = Proof(self, place, end)
                point, press = proof.point(), Press(self, proof, end)
                if not clicks or press.free():
                    return point, press
            raise Refuse("its window scrolls when the focus moves: try again")
        except NoPicture as e:
            raise Refuse(f"the place of this node can be told only by pictures, and {e}: try again") from None

    def _go(self, q, end):
        """Move the pointer to the ref or the point of the request: ((x, y), nodes to look at, the window that
        must be hit or "", the Press that a click there needs or None)."""
        if q["ref"]:
            for _ in range(3):
                (x, y, place), press = self._point_of(q["ref"], end), None
                if x is None:
                    (x, y), press = self._prove(place, end, q.get("button") == "left")
                self.engine.move(x, y)
                time.sleep(engine.STEP)
                now = self.screen.window(place["window"]["id"], end)
                stays = now and now["frame"] == place["window"]["frame"]
                if stays and self.screen.at(x, y, end)["window"] == now["id"]:
                    return (x, y), place["within"][:3], now["id"], press
            raise Refuse("the window does not stay in its place")
        x, y = q["x"], q["y"]
        self._on_screen(x, y)
        self.engine.open()
        nodes = self._nodes_at(x, y, end)
        self.engine.move(x, y)
        time.sleep(engine.STEP)
        return (x, y), nodes, "", None

    def _hit(self, x, y, end, wanted="", nodes=()):
        """What gets an input at this point, asked just before it is sent; for a ref it must still be its window, and
        its program must have answered all that was asked."""
        over = self.screen.at(x, y, end)
        if wanted:
            self.places.answered(nodes[0], end)
        if wanted and over["window"] != wanted:
            raise Refuse(f"{over['title']!r} came to lie over it just now")
        self.raised = None                 # from here on something is sent: no way back
        return over["window"] or f"shell: {over['title']}"

    # --- the requests

    def click(self, q, end):
        (x, y), nodes, wanted, press = self._go(q, end)
        press = press if q["button"] == "left" and (q["count"] == 1 or press and press.takes) else None
        self.engine.apart(x, y)
        before = self._watch(nodes, end)
        if press:
            around = self._watch(press.around(x, y), end)
            press.ready(x, y, q["count"])
        raised = self.raised
        hit = self._hit(x, y, end, wanted, nodes)
        try:
            with self.engine.holding(keys.modifiers(q["modifiers"])):
                self.engine.click(x, y, q["button"], q["count"], press and press.check)
        except Back as back:               # the click was taken back, so the window goes back too
            out = self._undone(back, around, end)
            self.raised = raised
            raise out from None
        return self._said(self._effect(before, end), at=[x, y], window=hit)

    def drag(self, q, end):
        for name, x, y in (("from ", q["x1"], q["y1"]), ("to ", q["x2"], q["y2"])):
            self._on_screen(x, y, name)
        self.engine.open()
        nodes = self._nodes_at(q["x1"], q["y1"], end) + self._nodes_at(q["x2"], q["y2"], end)
        self.engine.move(q["x1"], q["y1"])
        time.sleep(0.05)
        self.engine.apart(q["x1"], q["y1"])
        before, hit = self._watch(nodes, end), self._hit(q["x1"], q["y1"], end)
        moved = {}

        def still():
            where = {w["id"]: w["frame"] for w in self.screen.windows(end)}
            moved.update({k: v for k, v in where.items() if k in before[2] and before[2][k]["frame"] != v})
            self.may_drop((q["x2"], q["y2"]))
        self.engine.drag((q["x1"], q["y1"]), (q["x2"], q["y2"]), end, still)
        effect = self._effect(before, end)
        if moved:
            effect["moved"] = [listed(w) for w in self.screen.windows(end) if w["id"] in moved]
        return self._said(effect, window=hit)

    def may_drop(self, goal):
        """The last thing before the button of a drag is let go. The real screen asks here what lies at the goal."""

    def scroll(self, q, end):
        (x, y), nodes, wanted, _ = self._go(q, end)
        before = self._watch(nodes, end)
        hit = self._hit(x, y, end, wanted, nodes)
        self.engine.scroll(q["down"], q["right"], end)
        return self._said(self._effect(before, end), at=[x, y], window=hit)

    def _focus(self, end):
        """(the shell's window with the focus, the node in it that has it or None)."""
        window = next((w for w in self.screen.windows(end) if w["focused"]), None)
        if not window:
            return None, None
        with contextlib.suppress(Fail):
            roots, _, _ = self.helper.trees(str(window["pid"]), min(end, time.monotonic() + 4))
            todo, best = [n for r in roots if r.pid == window["pid"] for n in r.children], None
            frames = {n.key: n for n in todo}
            if len(frames) > 1:            # each window of a program has a focus of its own
                mine = [n for n in todo if self._is(n, window, end)]
                todo = mine or todo
            while todo:
                n = todo.pop()
                best = n if "focused" in n.states and n.key not in frames else best
                todo += n.children
            return window, best
        return window, None

    def _is(self, frame, window, end):
        try:
            return self.places.window_of(frame, window["pid"], end)["id"] == window["id"]
        except NotThere:
            return False

    def _focus_or_no(self, end):
        self.engine.open()
        try:
            window, node = self._focus(end)
        except Exception as e:  # noqa: BLE001 - the program is not on the accessibility bus: only its window is known
            if type(e).__name__ != "No":
                raise
            window, node = next(w for w in self.screen.windows(end) if w["focused"]), None
        return window, node

    def key(self, q, end):
        presses = keys.parse(q["keys"])
        window, node = self._focus_or_no(end)
        before = self._watch([node] if node else [], end)
        for held, key in presses:
            if time.monotonic() > end:
                raise Refuse("the time was over before all keys were sent", "unverified")
            self.engine.press(held, key)
        effect = self._effect(before, end)
        focus = next((w["id"] for w in self.screen.windows(end) if w["focused"]), "")
        if focus != (window["id"] if window else "") and focus:
            effect["focus"] = focus
        return self._said(effect, "looked at: the node with the focus, the windows; read the window or take a picture",
                          window=window["id"] if window else "")

    def type(self, q, end):
        window, node = self._focus_or_no(end)
        if not window:
            raise Refuse("no window has the focus: click into one, or use window_do(window, 'focus')")
        out = {"window": window["id"], "role": node.role if node else ""}
        if node and "EditableText" in node.interfaces and "editable" in node.states and "read-only" not in node.states:
            return {**out, "way": "insert", **self._insert(node, q["text"], end)}
        if node and "read-only" in node.states:
            raise Refuse(f"the {node.role} with the focus is read-only")
        before = self._watch([node] if node else [], end)
        taken = self.engine.paste(q["text"])
        effect = self._effect(before, end)
        out["way"] = "clipboard"
        if not taken:
            return {**out, **effect, "ok": False, "status": "unverified",
                    "reason": "Ctrl+V was sent, but no program read the clipboard: what has the focus takes no text"}
        text = self._text(node, end)
        if text is not None and q["text"] in text and effect:
            return {**out, **effect}
        return {**out, **effect, "status": "unverified", "reason": "a program read the text from the clipboard; what "
                "it did with it cannot be read back"}

    def _text(self, node, end):
        if not node or "Text" not in node.interfaces or node.role == SECRET:
            return None
        found = self.bus.many([(node.key, A + "Text", "GetText", "(ii)", 0, -1)], end)[0]
        return None if isinstance(found, Fail) else found[0]

    def _insert(self, node, text, end):
        """As typing does: a selection is replaced, and the cursor stands behind the new text. The program's positions are
        turned into characters and back, so that none ever falls between the two halves of one."""
        chosen = self.bus.many([(node.key, A + "Text", "GetNSelections", None),
                                (node.key, A + "Text", "GetSelection", "(i)", 0)], end)
        wide = in_utf16(self.bus, node.key[0], end)
        if not any(isinstance(c, Fail) for c in chosen) and chosen[0][0] > 0:
            held = self.helper.read_text(node, end)
            first, last = (position(held, characters(held, at, wide), wide) for at in sorted(chosen[1][:2]))
            if last > first:
                self.bus.one(end, node.key, A + "EditableText", "DeleteText", "(ii)", first, last)
                self.bus.many([(node.key, A + "Text", "SetCaretOffset", "(i)", first)], end)
                try:
                    return self._put_in(node, text, wide, end)
                except Exception as e:     # Fail, or the helper's No
                    raise Refuse(f"the selected text was deleted, but the new text may not be there: {e}",
                                 getattr(e, "status", "unverified")) from None
        return self._put_in(node, text, wide, end)

    def _put_in(self, node, text, wide, end):
        told = self.bus.one(end, node.key, PROPS, "Get", "(ss)", A + "Text", "CaretOffset")
        held = self.helper.read_text(node, end)
        at = characters(held, told, wide)
        out = self.helper.set_text({"ref": self.helper.ref(node), "text": text, "mode": "insert"}, end)
        behind = position(held[:at] + text, at + len(text), wide)
        self.bus.many([(node.key, A + "Text", "SetCaretOffset", "(i)", behind)], end)
        return out


def request(name):
    """The method as an entry of the helper's OPS; its own exceptions become the helper's."""
    def run(helper, q, end):
        if not helper.gestures:
            helper.gestures = Gestures(helper)
        helper.session.silent.clear()      # a shell that was slow once is asked again
        helper.gestures.raised, helper.gestures.busy = None, False
        try:
            return getattr(helper.gestures, name)(q, end)
        except (Refuse, NotThere, keys.BadKey) as e:
            raise helper.No(str(e) + helper.gestures._put_back(), getattr(e, "status", "refused")) from None
        except engine.Late as e:
            raise helper.No(str(e), "unverified") from None
        except json.JSONDecodeError:
            raise helper.No("the shell's answer about its windows cannot be read", "unverified") from None
        finally:
            helper.gestures._put_back()    # after any other failure before something was sent
    return run
