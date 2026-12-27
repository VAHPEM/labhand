"""The file of a workflow: its form, its limits, reading, checking and writing it. docs/DESKTOP.md shows one.

The file is data from outside. check() goes through the whole of it before anything is done, and lets the tools' own
methods look at the arguments (class _Dry; the CHECKS of system tools), so that what a tool refuses by hand is refused
here too.
"""
import inspect
import json
import os
import re
import stat

from .session import Session, plain, whole

VERSION = 1
BYTES_MAX, STEPS_MAX, PARAMS_MAX, DEPTH_MAX = 500_000, 200, 50, 6
TEXT_MAX, NAME_MAX, TITLE_MAX, LIST_MAX = 20000, 1000, 200, 100
WAIT_S, WAIT_MAX = 10, 60                  # how long a step waits for its node by default and at most
POINT_MAX = 10000
NODE, POINT, FOCUS, WINDOW, SYSTEM = "node", "point", "focus", "window", "system"
# tool: (the method of Session behind it, what it acts on)
STEPS = {"desktop_start": ("start", ""), "app_open": ("open", ""), "ui_act": ("act", NODE),
         "ui_set_text": ("set_text", NODE), "ui_click": ("click", NODE), "ui_scroll": ("scroll", NODE),
         "ui_drag": ("drag", POINT), "ui_key": ("key", FOCUS), "ui_type": ("type", FOCUS),
         "window_do": ("window_do", WINDOW), "sys_notify": ("", SYSTEM), "sys_audio": ("", SYSTEM),
         "sys_services": ("", SYSTEM), "sys_settings": ("", SYSTEM)}
OWN = ("wait_for", "check_text")           # steps that only look
PAIRS = {"ui_click": (("x", "y"),), "ui_scroll": (("x", "y"),), "ui_drag": (("x1", "y1"), ("x2", "y2"))}
RESERVED = ("open", "home", "session")     # {{open}} is a brace; the others are folders that are not told
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_PUT = re.compile(r"\{\{([a-z][a-z0-9_]{0,39})\}\}")


class Bad(Exception):
    """The file, or what was given for it, is refused; nothing was done."""


# --- texts with parameters

def literal(text):
    """A text as it is written in a file. No brace of it may be taken for the beginning of a parameter."""
    return re.sub(r"\{(?=\{)", "{{open}}", text)


def names_in(text):
    if "{{" in _PUT.sub("\0", text):
        raise Bad("`{{` begins a parameter, {{name}}; a brace itself is written {{open}}")
    return set(_PUT.findall(text))


def fill(text, values):
    return _PUT.sub(lambda m: values[m[1]], text)


def strings(thing):
    """Every text in a step that can hold parameters."""
    if isinstance(thing, str):
        yield thing
    elif isinstance(thing, dict):
        for key, value in thing.items():
            if key not in ("tool", "role", "note"):
                yield from strings(value)
    elif isinstance(thing, list):
        for value in thing:
            yield from strings(value)


def mapped(thing, change):
    """A step with every such text changed."""
    if isinstance(thing, str):
        return change(thing)
    if isinstance(thing, dict):
        return {k: v if k in ("tool", "role", "note") else mapped(v, change) for k, v in thing.items()}
    return [mapped(v, change) for v in thing] if isinstance(thing, list) else thing


# --- reading and writing

def _path(path):
    plain("path", path, 4000)
    if not os.path.isabs(path) or not path.endswith(".json"):
        raise Bad("path must be a full path that ends in .json")


def _once(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise Bad("the file has a name twice in one place")
    return out


def _no_number(word):
    raise Bad(f"{word} is no number of a workflow")


def read(path):
    """The file as data; of its form only that it is a small, plain JSON file."""
    _path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        raise Bad("the path is a link" if os.path.islink(path) else f"it cannot be read: {e.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Bad("the path is not a plain file")
        with open(fd, "rb", closefd=False) as f:
            data = f.read(BYTES_MAX + 1)
    except OSError as e:
        raise Bad(f"it cannot be read: {e.strerror}") from None
    finally:
        os.close(fd)
    if len(data) > BYTES_MAX:
        raise Bad(f"the file is larger than {BYTES_MAX} bytes")
    try:
        found = json.loads(data.decode(), object_pairs_hook=_once, parse_constant=_no_number)
        json.dumps(found, ensure_ascii=False).encode()         # half a surrogate pair is no text
    except RecursionError:
        raise Bad("it is nested too deeply") from None
    except ValueError as e:
        raise Bad(f"it is not JSON in UTF-8: {str(e)[:100]}") from None
    level, depth = [found], 0
    while level := [v for x in level if isinstance(x, (dict, list))
                    for v in (x.values() if isinstance(x, dict) else x)]:
        if (depth := depth + 1) > DEPTH_MAX:
            raise Bad("it is nested too deeply")
    return found


def write(path, document, overwrite):
    """A new file, or with `overwrite` in place of an older workflow. A half-written one never stays."""
    _path(path)
    data = (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode()
    if len(data) > BYTES_MAX:
        raise Bad(f"the workflow is larger than {BYTES_MAX} bytes")
    if os.path.lexists(path):
        if not overwrite:
            raise Bad("the file is there already: give another path, or overwrite=true")
        old = read(path)
        if not isinstance(old, dict) or "labhand_workflow" not in old:
            raise Bad("the file that is there is no workflow, so it is not overwritten")
    part = f"{path}.{os.getpid()}.part"
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            with open(fd, "wb") as f:
                f.write(data)
            if overwrite:
                os.replace(part, path)
            else:
                os.link(part, path)        # fails when a file came to be there meanwhile
        finally:
            if os.path.lexists(part):
                os.unlink(part)
    except OSError as e:
        raise Bad(f"it cannot be written: {e.strerror}") from None
    return len(data)


# --- checking

class _Reached(Exception):
    pass


class _Dry(Session):
    """Its methods check their arguments as always and end where they would begin to do something."""

    def __init__(self):
        super().__init__()
        self.watcher = self

    def _watch(self, *_a, **_k):
        raise _Reached()

    _ask = _watch


def _fields(thing, what, needed, allowed=()):
    if not isinstance(thing, dict):
        raise Bad(f"{what} must be an object")
    if unknown := sorted(set(thing) - set(needed) - set(allowed)):
        raise Bad(f"{what} has unknown fields: {', '.join(x[:40] for x in unknown[:5])}")
    if missing := [x for x in needed if x not in thing]:
        raise Bad(f"{what} has no {', '.join(missing)}")


def _target(want, what, node):
    """A node, or a window where that is asked for. The form of naming.py."""
    if node:
        _fields(want, what, ("app", "window", "role", "name"), ("beside", "place", "of", "hidden"))
    else:
        _fields(want, what, ("app", "window"), ("place", "of", "popup", "size"))
    for key in ("app", "window", "role", "name"):
        if key in want:
            plain(f"{key} of {what}", want[key], NAME_MAX)
    if node and not want["role"]:
        raise Bad(f"{what} has no role")
    if ("place" in want) != ("of" in want) or "place" in want and "beside" in want:
        raise Bad(f"{what} needs both place and of, or beside")
    if "place" in want:
        whole("of", want["of"], 2, 10000)
        whole("place", want["place"], 1, want["of"])
    if "beside" in want:
        if not isinstance(want["beside"], list) or not 0 < len(want["beside"]) <= LIST_MAX:
            raise Bad("beside must be a list of names")
        for name in want["beside"]:
            plain("each name of beside", name, NAME_MAX)
    for key in ("hidden", "popup"):
        if key in want and want[key] is not True:
            raise Bad(f"{key} can only be true")


def _arguments(args, tool, function, left_out):
    """The names and kinds of the arguments, as the tool's signature has them."""
    takes = {k: p for k, p in inspect.signature(function).parameters.items() if k not in left_out}
    needed = [k for k, p in takes.items() if p.default is inspect.Parameter.empty]
    _fields(args, "args", needed, takes)
    for key, value in args.items():
        kind = takes[key].annotation
        if kind == list[str]:
            right = isinstance(value, list) and all(isinstance(v, str) for v in value)
        else:
            right = isinstance(value, kind) and (kind is bool or not isinstance(value, bool))
        if not right:
            raise Bad(f"{key} of {tool} must be {getattr(kind, '__name__', kind)}")


def _step(step, functions):
    """Check one step with its values filled in."""
    if not isinstance(step, dict) or not isinstance(step.get("tool"), str):
        raise Bad("a step must be an object with a tool")
    tool, args = step["tool"], step.get("args", {})
    more = ("args", "note", "wait_s")
    if "note" in step:
        plain("note", step["note"], NAME_MAX)
    whole("wait_s", step.get("wait_s", 0), 0, WAIT_MAX)
    if tool == "wait_for":
        _fields(step, "the step", ("tool", "node"), more)
        _fields(args, "args", ())
        return _target(step["node"], "node", True)
    if tool == "check_text":
        _fields(step, "the step", ("tool", "args"), (*more, "node", "window"))
        _fields(args, "args", ("text",))
        plain("text", args["text"], TEXT_MAX)
        if not args["text"].strip():
            raise Bad("text is empty")
        if "node" in step and "window" in step:
            raise Bad("give a node or a window")
        for key in ("node", "window"):
            if key in step:
                _target(step[key], key, key == "node")
        return None
    if tool not in STEPS:
        raise Bad(f"{tool[:40]!r} is no step of a workflow")
    method, on = STEPS[tool]
    if tool not in functions:
        raise Bad(f"{tool} needs a server that was started with --system")
    pairs = PAIRS.get(tool, ())
    if on == NODE and pairs and "node" not in step:
        on = POINT
    if step.get("expect", "unverified") != "unverified":
        raise Bad("expect can only be 'unverified'")
    where = {NODE: ("node",), POINT: ("window",), FOCUS: ("focus",), WINDOW: ("window",)}.get(on, ())
    _fields(step, "the step", ("tool", *where), (*more, "expect"))
    if args and isinstance(args, dict) and args.get("screen", "hidden") != "hidden":
        raise Bad("only the hidden screen can be used")
    left_out = {"ref"} if on in (NODE, POINT) else {"window"} if on == WINDOW else set()
    if on == NODE:
        left_out |= {name for pair in pairs for name in pair}
    _arguments(args, tool, functions[tool], left_out)
    if on:
        what = step[where[0]] if where else None
        if what is None and where:
            raise Bad(f"{where[0]} is not known: {step.get('note', 'write it into the file')}")
        if on == NODE or on == FOCUS and isinstance(what, dict) and "role" in what:
            _target(what, where[0], True)
        elif where and (what != "none" or on == WINDOW):
            _target(what, where[0], False)
            if on == POINT:
                if not isinstance(size := what.get("size"), list) or len(size) != 2:
                    raise Bad("the window of a point needs its size, [width, height]")
                for value in size:
                    whole("size", value, 1, POINT_MAX)
    signature = inspect.signature(functions[tool])
    if on == SYSTEM:
        from .system import CHECKS         # only here: a server without --system does not load it
        bound = signature.bind(**args)
        bound.apply_defaults()
        CHECKS[tool](*bound.arguments.values())
        return None
    use = dict(args)
    use.pop("screen", None)
    for name in [name for pair in pairs for name in pair] if on == POINT else ():
        if name not in use:
            raise Bad(f"a point needs {name}")
        whole(name, use[name], -POINT_MAX, POINT_MAX)          # from the corner of its window
        use[name] = 0
    use.update({NODE: {"ref": "a1"}, WINDOW: {"window": "w1"}}.get(on, {}))
    bound = signature.bind(**use)
    bound.apply_defaults()
    bound.arguments.pop("screen")
    answer = getattr(_Dry(), method)(*bound.arguments.values())
    if answer["status"] == "refused":
        raise Bad(answer["reason"])
    return None


def check(found, given, functions, home):
    """(the steps as they are written, the value of every parameter). The folder of the session is told by none of
    them: it can be another one when the step is reached."""
    if not isinstance(found, dict) or found.get("labhand_workflow") != VERSION \
            or isinstance(found["labhand_workflow"], bool):
        raise Bad(f"the file has not `labhand_workflow`: {VERSION}, the version that is known here")
    _fields(found, "the file", ("labhand_workflow", "title", "steps"), ("params", "screen"))
    plain("title", found["title"], TITLE_MAX)
    if "screen" in found:
        if not isinstance(found["screen"], list) or len(found["screen"]) != 2:
            raise Bad("screen must be [width, height]")
        for value in found["screen"]:
            whole("screen", value, 1, POINT_MAX)
    steps, params = found["steps"], found.get("params", {})
    if not isinstance(steps, list) or not 0 < len(steps) <= STEPS_MAX:
        raise Bad(f"steps must be a list of 1 to {STEPS_MAX}")
    if not isinstance(params, dict) or len(params) > PARAMS_MAX:
        raise Bad(f"params must be an object with at most {PARAMS_MAX} names")
    for name, value in params.items():
        if not NAME.fullmatch(name) or name in RESERVED:
            raise Bad(f"{name[:40]!r} cannot be the name of a parameter")
        if value is not None:
            plain(f"the parameter {name}", value, TEXT_MAX)
    if unknown := sorted(set(given) - set(params)):
        raise Bad(f"the file has no parameter {', '.join(x[:40] for x in unknown)}; it has "
                  f"{', '.join(params) or 'none'}")
    for name, value in given.items():
        plain(f"the parameter {name}", value, TEXT_MAX)
    values = {**params, **given, "home": home, "open": "{", "session": "/session"}
    for n, step in enumerate(steps, 1):
        try:
            here = set().union(*map(names_in, strings(step)))
        except Bad as e:
            raise Bad(f"step {n}: {e}") from None
        if undeclared := sorted(here - set(params) - set(RESERVED)):
            raise Bad(f"step {n}: the parameter {', '.join(undeclared)} is not in `params`")
    if missing := [name for name in params if values[name] is None]:
        raise Bad(f"no value for the parameter {', '.join(missing)}: give it in params")
    size = 0
    for n, step in enumerate(steps, 1):
        try:                               # counted first: a small file can ask for very long texts
            size += sum(len(text) + sum(len(values[name]) for name in _PUT.findall(text)) for text in strings(step))
            if size > 4 * BYTES_MAX:
                raise Bad("with its values the workflow is too large")
            _step(mapped(step, lambda text: fill(text, values)), functions)
        except Exception as e:  # noqa: BLE001 - Bad, or No of the tools' own checks
            raise Bad(f"step {n}: {e}") from None
    return steps, values
