"""What the helper does with windows and pictures: the requests behind window_do, ui_screenshot and desktop_status."""
import os
import time

import guard
from place import NotThere

SETTLE_S = 2.0                             # a window answers a new size or place in its own time
TITLE_MAX = 200


class Refuse(Exception):
    """Nothing was done, or not all of it: then `status` is unverified."""

    def __init__(self, reason, status="refused"):
        super().__init__(reason)
        self.status = status


def listed(w):
    x, y, width, height = w["frame"]
    state = next((s for s in ("minimized", "fullscreen", "maximized") if w[s]), "normal")
    return {"id": w["id"], "title": w["title"][:TITLE_MAX], "pid": w["pid"], "x": x, "y": y, "width": width,
            "height": height, "state": state, "focused": w["focused"]}


class Windows:
    """A part of Gestures, which has the fields `helper`, `state`, `screen` and `places`."""

    def window_do(self, q, end):
        action, name = q["action"], q["window"]
        window = self.screen.window(name, end)
        if not window or window["kind"] == "popup":
            raise Refuse(f"no window {name!r}; desktop_status lists them")
        place = list(window["frame"])
        if action in ("move", "resize"):
            for i, value in enumerate((q["x"], q["y"], q["width"], q["height"])):
                place[i] = value if value != -1 else place[i]
            if window["maximized"] or window["fullscreen"] or window["minimized"]:
                raise Refuse(f"the window is {listed(window)['state']}: unmaximize or focus it first")
            if not window["movable"] or place[2:] != window["frame"][2:] and not window["resizable"]:
                raise Refuse("the window does not allow that")
        others = {w["id"] for w in self.screen.windows(end)}
        self.engine.open()
        if not self.screen.do(name, "place" if action in ("move", "resize") else action, end, tuple(place)):
            raise Refuse("the window is gone")
        done = {"focus": lambda w: w and w["focused"] and not w["minimized"], "close": lambda w: not w,
                "minimize": lambda w: w and w["minimized"], "maximize": lambda w: w and w["maximized"],
                "unmaximize": lambda w: w and not w["maximized"]}.get(action, lambda w: w and w["frame"] == place)
        # the shell tells the new state first; the size, or the focus of the next window, follows a moment later
        late = {"minimize": lambda w: w["focused"]}
        if window["maximized"] != (action == "maximize"):
            late["maximize"] = late["unmaximize"] = lambda w: w["frame"] == window["frame"]
        until = min(end, time.monotonic() + SETTLE_S)
        while time.monotonic() < until:
            now = self.screen.window(name, end)
            if done(now) and not (now and late.get(action, lambda w: False)(now)):
                break
            time.sleep(0.03)
        right = done(now := self.screen.window(name, end))
        out = {"window": listed(now)} if now else {}
        if right:
            return out
        if not now:
            raise Refuse("the window is gone", "unverified")
        new = [w for w in self.screen.windows(end) if w["id"] not in others and w["kind"] != "popup"]
        focus = next((w for w in self.screen.windows(end) if w["focused"]), None)
        why = {"close": "it was asked to close and is still open", "focus": "another window has the focus"}.get(
            action, "the window did not take it as asked; `window` is how it is now")
        if action == "close" and new:
            why += f"; it opened {new[0]['title']!r} ({new[0]['id']})"
        elif action == "focus" and focus:
            why += f": {focus['title']!r} ({focus['id']})"
        return {**out, "ok": False, "status": "unverified", "reason": why}

    def screenshot(self, q, end):
        import picture                     # GStreamer is loaded when the first picture is wanted
        crop, cast, note, name = [0, 0, *self.screen.size], None, {}, q["window"]
        if q["ref"]:
            try:
                place = self.places.locate(self.helper.node(q["ref"], end), end)
            except NotThere as e:
                raise Refuse(str(e)) from None
            name, box, room = place["window"]["id"], place["box"], 8 + min(place["loose"], 80)
            crop = [box[0] - room, box[1] - room, box[2] + 2 * room, box[3] + 2 * room]
            note["box"] = box
        there = self.screen.windows(end)
        window = next((w for w in there if w["id"] == name), None)
        if name and not window:
            raise Refuse(f"no window {name!r}; desktop_status lists them")
        origin = [0, 0]
        if window:
            if window["minimized"]:
                raise Refuse("the window is minimized, so it has no picture: window_do(window, 'focus') first")
            crop = crop if q["ref"] else list(window["frame"])
            if over := self._covering(window, crop, there):
                cast, origin = window["cast"], None
                note["covered_by"] = over
        x, y = max(0, crop[0]), max(0, crop[1])
        crop = [x, y, min(crop[0] + crop[2], self.screen.size[0]) - x, min(crop[1] + crop[3], self.screen.size[1]) - y]
        if crop[2] < 1 or crop[3] < 1:
            raise Refuse("nothing of it is on the screen")
        guard.check(self.state, os.environ)            # GStreamer finds PipeWire by the environment
        if cast:                           # the cast of a window shows its frame or, with the shadow, its surface
            crop = [crop[0] - window["frame"][0], crop[1] - window["frame"][1], *crop[2:]]
        try:
            out = picture.take(self.helper.session.con, crop, cast, q["max_side"], end)
        except picture.NoPicture as e:
            raise Refuse(str(e), "unverified") from None
        cropped, _size = out.pop("crop"), out.pop("cast")
        out["origin"] = cropped[:2] if origin else [window["frame"][0] + cropped[0], window["frame"][1] + cropped[1]]
        return {**out, **({"window": name} if name else {}), **note}

    def _covering(self, window, crop, there):
        """Titles of windows that lie over this part of the window; its own menus and dialogs belong to it."""
        above, family, out = False, {window["id"]}, []
        for w in there:
            if w["id"] == window["id"]:
                above = True
            elif w["parent"] in family:
                family.add(w["id"])
            elif above and not w["minimized"]:
                x, y, width, height = w["frame"]
                if x < crop[0] + crop[2] and crop[0] < x + width and y < crop[1] + crop[3] and crop[1] < y + height:
                    out.append(w["id"])
        return out

    def status(self, q, end):
        found = self.helper.windows(q, end)
        names = {w["pid"]: w["app"] for w in found["windows"]}
        rows = [{"app": names.get(w["pid"]) or w["name"] or f"pid {w['pid']}", **listed(w)}
                for w in self.screen.windows(end) if w["kind"] != "popup"]
        return {**{k: v for k, v in found.items() if k != "silent"}, "windows": rows}
