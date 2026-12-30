"""Runs inside the hidden session under the system's Python: answers the server's requests about windows.

Started as a script with the session's state (JSON) as its argument and the session's environment. It checks both
before it connects. Requests and answers are JSON lines: {"n", "op", "seconds", ...} -> {"n", "ok", "status", ...}.
"""
import json
import os
import sys
import time
import unicodedata

import gestures
import guard
import naming
import procs
from atspi import (
    A,
    PLAIN,
    PROPS,
    SECRET,
    Bus,
    Fail,
    Node,
    _read,
    actions_of,
    apps,
    characters,
    chosen,
    connect,
    in_utf16,
    position,
    role_of,
    walk,
)

MASKS = "\u2022\u25cf*"                     # what a password field shows; GTK4 does not name its role
TEXT_SHOWN = 200
FOUND_MAX = 50
SHOWN = ("focused", "checked", "pressed", "selected", "expanded", "collapsed", "indeterminate", "invalid", "read-only")
EFFECT = ("checked", "pressed", "selected", "expanded", "collapsed", "indeterminate", "showing")


class No(Exception):
    """The request ends with ok: false; status is `refused` when nothing was done, else `unverified`."""

    def __init__(self, reason, status="refused"):
        super().__init__(reason)
        self.status = status


def nfc(text):
    return unicodedata.normalize("NFC", text)


def quote(text):
    more = len(text) - TEXT_SHOWN
    return json.dumps(text[:TEXT_SHOWN], ensure_ascii=False) + (f"(+{more} characters)" if more > 0 else "")


def wait_until(test, seconds):
    """Ask again until the test holds or the time is over; returns its last value."""
    end = time.monotonic() + seconds
    while not (value := test()) and time.monotonic() < end:
        time.sleep(0.03)
    return value


class Helper:
    No = No

    def __init__(self, state, prefix):
        guard.check(state, os.environ)
        self.state, self.prefix, self.refs, self.known, self.gestures = state, prefix, {}, {}, None
        self.session = session = Bus(connect(state["bus"]))
        end = time.monotonic() + 15
        daemon = ("org.freedesktop.DBus", "/org/freedesktop/DBus")
        pid = session.one(end, daemon, daemon[0], "GetConnectionUnixProcessID", "(s)", "org.gnome.Shell")
        st = procs.stat_of(pid)
        if pid != state["shell_pid"] or not st or st[2] != state["shell_start"]:
            raise guard.Refused("the shell on this bus is not the one we started")
        address = session.con.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0,
                                        10000, None).unpack()[0]
        self.bus = Bus(connect(guard.check_address(state, address)))

    def check(self):
        """Before a picture: it is still the hidden session's environment."""
        guard.check(self.state, os.environ)

    # --- refs

    def ref(self, node):
        if node.key not in self.known:
            self.known[node.key] = f"{self.prefix}{len(self.known) + 1}"
        ref = self.known[node.key]
        self.refs[ref] = node
        return ref

    def ended(self, key):
        """Whether the program that owned a node has left the accessibility bus."""
        try:
            daemon = ("org.freedesktop.DBus", "/org/freedesktop/DBus")
            return not self.bus.one(time.monotonic() + 3, daemon, daemon[0], "NameHasOwner", "(s)", key[0])
        except Fail:
            return True

    def node(self, ref, end):
        """The node of a ref as it is now; a ref whose object is gone or became another thing is refused."""
        old = self.refs.get(ref)
        if not old:
            raise No(f"stale ref: {ref!r} is not known in this session; read the window again")
        try:
            role = role_of(self.bus, old.key, end)
        except Fail as e:
            if e.kind == "slow":
                raise No("the program did not answer in time") from None
            if self.ended(old.key):
                raise No(f"stale ref: the program {old.app!r} has ended") from None
            raise No("stale ref: this part of the window is gone; read the window again") from None
        if role != old.role:
            raise No("stale ref: something else is in its place; read the window again")
        now = Node(old.key, old.app)
        _read(self.bus, [now], end)
        return now

    # --- reading

    def trees(self, app, end, hidden=False):
        """(chosen programs, nodes not in view, everything read?) with the programs' trees filled in."""
        everything = apps(self.bus, end)
        roots = chosen(everything, app)
        if app and not roots:
            raise No(f"no program with {app!r} in its name is open")
        off, complete = walk(self.bus, roots, end, hidden)
        return roots, off, complete and not self.bus.silent

    def useful(self, n, above):
        """Whether a reader needs this node: it says something new or can be used."""
        if n.name or n.text:
            return not (n.role in ("label", "static") and above and n.name == above.name)
        return (n.role not in PLAIN and bool(n.actions)) or bool(n.states & {"editable", "checkable"}) \
            or n.role in (SECRET, "window", "frame", "dialog") or n.value is not None and n.role not in PLAIN

    def line(self, n, depth):
        out = f"{' ' * depth}{self.ref(n)} {n.role}"
        if n.name:
            out += " " + quote(n.name)
        if n.text is not None and n.text != n.name and (n.text or "editable" in n.states):
            out += " = " + quote(n.text)
        elif n.role == SECRET:
            out += " = (hidden)"
        elif isinstance(n.value, (int, float)):
            out += f" = {n.value:g}"
        flags = [s for s in SHOWN if s in n.states]
        if "checkable" in n.states and "checked" not in n.states:
            flags.append("not checked")
        if not n.states & {"enabled", "sensitive"}:
            flags.append("disabled")
        return out + (f" [{', '.join(flags)}]" if flags else "")

    def shown(self, n, depth, above):
        """(depth, None, node) of every node below this one that a reader needs."""
        for c in n.children:
            if c.visible:
                if keep := self.useful(c, above):
                    yield depth, None, c
                yield from self.shown(c, depth + keep, c if keep else above)

    def tree(self, q, end):
        roots, off, complete = self.trees(q["app"], end)
        lines, total = [], 0
        for app in roots:
            if app.children:
                lines.append(f"program {quote(app.name)} pid {app.pid}")
                for depth, _, c in self.shown(app, 1, None):
                    total += 1
                    if total <= q["max_nodes"]:
                        lines.append(self.line(c, depth))
        out = {"tree": "\n".join(lines), "nodes": min(total, q["max_nodes"]), "off_view": off}
        if total > q["max_nodes"]:
            out["missing"] = total - q["max_nodes"]
            lines.append(f"... {out['missing']} more nodes: raise max_nodes or name an app")
            out["tree"] = "\n".join(lines)
        if self.bus.silent or not complete:
            silent = [a.name for a in roots if a.key[0] in self.bus.silent]
            why = f"no answer from {', '.join(map(repr, silent))}" if silent else "too large, or no time left"
            return {**out, "ok": bool(total), "status": "unverified", "reason": f"not all was read: {why}"}
        return out

    def find(self, q, end):
        roots, _, complete = self.trees(q["app"], end, hidden=True)
        role, name, hits = q["role"].casefold(), nfc(q["name"]).casefold(), []

        def look(n):
            for c in n.children:
                label = nfc(c.name).casefold()
                if (not role or c.role.casefold() == role) and name in label and (c.name or role):
                    hits.append((label != name, len(hits), c))
                look(c)

        for app in roots:
            look(app)
        hits.sort(key=lambda h: h[:2])     # the exact name first
        nodes = [{"ref": self.ref(c), "role": c.role, "name": c.name[:TEXT_SHOWN], "app": c.app,
                  "states": sorted((c.states - (set() if c.visible else {"showing"}))
                                   | (set() if c.visible else {"off-view"}))} for _, _, c in hits[:FOUND_MAX]]
        out = {"nodes": nodes, "missing": max(0, len(hits) - FOUND_MAX)}
        if not complete:
            return {**out, "ok": bool(nodes), "status": "unverified", "reason": "not every window could be read"}
        return out if nodes else {**out, "reason": "nothing matches"}

    def windows(self, q, end):
        roots = [a for a in apps(self.bus, end) if a.name != "gnome-shell"]
        kids = self.bus.many([(a.key, A + "Accessible", "GetChildren", None) for a in roots], end)
        found = [(a, Node(tuple(k), a.app)) for a, r in zip(roots, kids) if not isinstance(r, Fail) for k in r[0]]
        _read(self.bus, [n for _, n in found], end)
        out = {"windows": [{"key": list(n.key), "app": a.name, "pid": a.pid, "title": n.name[:TEXT_SHOWN]}
                           for a, n in found if "showing" in n.states],
               "silent": sorted(self.bus.silent)}      # for app_open only: the server takes it out of its answers
        if self.bus.silent or time.monotonic() >= end:
            silent = [f"{a.name!r} (pid {a.pid})" for a in roots if a.key[0] in self.bus.silent]
            why = f"no answer from {', '.join(silent)}" if silent else "no time left"
            return {**out, "status": "unverified", "reason": f"not every window could be read: {why}"}
        return out

    # --- acting

    def act(self, q, end):
        n = self.node(q["ref"], end)
        if "Action" not in n.interfaces:
            raise No(f"this {n.role} offers no action; something inside it may, else it needs a pointer")
        names = actions_of(self.bus, [n], end)[0]
        if isinstance(names, Fail):
            raise names
        if not names:
            raise No(f"this {n.role} offers no action; something inside it may, else it needs a pointer")
        want = q["action"].casefold()
        index = next((i for i, a in enumerate(names) if a.casefold() == want), None) if want else 0
        if index is None:
            raise No(f"no action {q['action']!r}; it has: {', '.join(names)}")
        if not n.states & {"enabled", "sensitive"}:
            raise No(f"this {n.role} is disabled")
        done = {"role": n.role, "name": n.name, "action": names[index]}
        try:
            if not self.bus.one(end, n.key, A + "Action", "DoAction", "(i)", index):
                return {**done, "ok": False, "status": "refused", "reason": "the program did not take the action"}
        except Fail as e:
            why = {"slow": "the program did not answer in time; the action may have run",
                   "gone": "the program ended during the action"}.get(e.kind, f"the program answered: {e}")
            return {**done, "ok": e.kind == "gone", "status": "unverified", "reason": why}

        def look():
            now = Node(n.key, n.app)
            _read(self.bus, [now], end)
            if n.key[0] in self.bus.silent:
                return "silent"
            if now.fail:
                return "gone"
            changed = sorted((now.states ^ n.states) & set(EFFECT))
            changed += [k for k in ("name", "text", "value") if getattr(now, k) != getattr(n, k)]
            return (now, changed) if changed else None

        seen = wait_until(look, 0.4)
        if seen == "silent":
            return {**done, "status": "unverified", "reason": "the action was taken; the program did not answer in "
                    "time after it"}
        if seen == "gone":
            return {**done, "status": "unverified", "reason": "the action was taken; the node is gone since, which may "
                    "be its effect or the program's end"}
        if not seen:
            return {**done, "status": "unverified", "reason": "the program took the action; the node itself shows no "
                    "change, so read the window to see the effect"}
        return {**done, "changed": seen[1], "states": sorted(seen[0].states)}

    def read_text(self, n, end):
        return self.bus.one(end, n.key, A + "Text", "GetText", "(ii)", 0, -1)

    def set_text(self, q, end):
        n, text = self.node(q["ref"], end), q["text"]
        if "EditableText" not in n.interfaces or "read-only" in n.states or "editable" not in n.states:
            no_way = "editable" in n.states and "read-only" not in n.states
            raise No(f"this {n.role} cannot be edited" + (
                ": its program offers no way to set a text; click into it and use ui_type" if no_way else ""))
        if not n.states & {"enabled", "sensitive"}:
            raise No(f"this {n.role} is disabled")
        edit = A + "EditableText"
        before = self.read_text(n, end)
        if q["mode"] == "insert":
            told = self.bus.one(end, n.key, PROPS, "Get", "(ss)", A + "Text", "CaretOffset")
            wide = in_utf16(self.bus, n.key[0], end)
            count = characters(before, told, wide)
            wanted, at = before[:count] + text + before[count:], position(before, count, wide)
            # told the bytes, Qt also writes what lies behind the text
            size = position(text, len(text), True) if wide else len(text.encode())
        else:
            at, wanted = 0, text
        try:
            if q["mode"] == "insert":
                taken = self.bus.one(end, n.key, edit, "InsertText", "(isi)", at, text, size)
            else:
                taken = self.bus.one(end, n.key, edit, "SetTextContents", "(s)", text)
            now = wait_until(lambda: nfc(got) == nfc(wanted) and got if (got := self.read_text(n, end)) else not wanted,
                             1.0)
            got = wanted if now else self.read_text(n, end)
        except Fail as e:
            why = "ended" if e.kind == "gone" else "did not answer in time" if e.kind == "slow" else f"answered: {e}"
            raise No(f"the program {why}; the text may have been set", "unverified") from None
        out = {"role": n.role, "name": n.name, "length": len(got)}
        if n.role == SECRET or got and wanted and not got.strip(MASKS) and wanted.strip(MASKS):
            if nfc(got) == nfc(wanted):
                return {**out, "secret": True}
            same = len(got) == len(wanted)
            return {**out, "secret": True, "ok": same, "status": "unverified", "reason": "a password field does "
                    f"not show its text; its length is {'right' if same else 'wrong'}"}
        out["text"] = got[:TEXT_SHOWN]
        if nfc(got) == nfc(wanted):
            return out
        return {**out, "ok": False, "status": "unverified" if taken else "refused",
                "reason": "the field holds another text than was asked for; `text` is what it holds"}

    def ask(self, q):
        self.bus.silent.clear()
        op = OPS.get(q.get("op"))
        try:
            if not op:
                raise No("unknown request")
            return {"ok": True, "status": "confirmed", "reason": "", **op(self, q, time.monotonic() + q["seconds"])}
        except No as e:
            return {"ok": False, "status": e.status, "reason": str(e)}
        except Fail as e:
            why = {"gone": "the program ended", "slow": "the program did not answer in time"}.get(e.kind, str(e))
            return {"ok": False, "status": "unverified", "reason": why}
        except Exception as e:  # noqa: BLE001 - a failure is an answer
            return {"ok": False, "status": "unverified", "reason": f"{type(e).__name__}: {e}"}


# What the server may ask for. All of it runs inside the session, behind the guard, and answers in the same form.
OPS = {"tree": Helper.tree, "find": Helper.find, "windows": Helper.windows, "act": Helper.act,
       "set_text": Helper.set_text, **{name: gestures.request(name) for name in
                                       ("click", "drag", "scroll", "key", "type", "window_do", "screenshot", "read",
                                        "status", *naming.REQUESTS)}}


def say(message):
    print(json.dumps(message), flush=True)


def main():
    try:
        helper = Helper(json.loads(sys.argv[1]), sys.argv[2])
    except Exception as e:  # noqa: BLE001
        say({"event": "refused", "reason": str(e)})
        return 1
    say({"event": "ready"})
    for line in sys.stdin:
        q = json.loads(line)
        say({"n": q.get("n"), **helper.ask(q)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
