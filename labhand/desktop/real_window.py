"""What a whole window of the real screen holds: whose processes made it, which fields have the keyboard, and where it asks
for a password. Runs in the helper.

A window with a password field is a password dialog, whatever its title says: nothing in it is pressed. In a web page that
holds for the form around the field, and for the whole page when there is no form; the rest of a page is not part of a login.
"""
import time

from atspi import A, Fail, Node, _read, apps, walk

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
            _, whole = walk(bus, frames, end, hidden)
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
