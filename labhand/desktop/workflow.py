"""The steps of this session, and how they become a workflow file. The replay is in workflow_run.py.

Every call of a tool goes through Recorder.call. What worked is kept with what it acted on, named before the call: a
ref lives only as long as its tree. Nothing is written before workflow_save, and there no text is taken over that went
into a password field, or of which it cannot be told that it did not.
"""
import inspect
import os
import re
import threading
import unicodedata

from . import workflow_file as form
from .keys import MODIFIERS, NAMED, BadKey, combination
from .session import BUSY, No, plain, result
from .system_mask import HIDDEN, mask, mask_argv
from .workflow_file import FOCUS, NODE, PAIRS, POINT, STEPS, SYSTEM, WINDOW, Bad

KEPT_MAX = 2_000_000                       # characters of all steps together
CHANGES = {"sys_audio": ("volume", "mute", "default"), "sys_services": ("start", "stop", "restart"),
           "sys_settings": ("set",)}       # with another action these only read
TEXTS = {"ui_set_text": "text", "ui_type": "text", "ui_key": "keys"}
SHIFTED = str.maketrans("`1234567890-=[]\\;',./", '~!@#$%^&*()_+{}|:"<>?')      # as on a US keyboard
WORD_MAX = 200                             # a word typed key by key; what is longer is remembered in pieces
MASKS = "\u2022\u25cf*"
# a field whose name says so counts as one for passwords, also while it shows its text
_SECRET_NAME = re.compile(r"passw|passphrase|passcode|secret|token|credential|\bpin\b|\botp\b|m[aậ]t kh[aẩ]u", re.I)
_VALUE = re.compile(r"[:=]\s*\S|[^\s]{16}")
_WHOLE = ("keys", "modifiers", "button", "action", "mode", "screen", "scope", "urgency", "schema", "key")


def brief(step):
    """One line on a step as it is written in the file, so without any value of a parameter."""
    want = next((step[k] for k in ("node", "focus", "window") if isinstance(step.get(k), dict)), {})
    out = [step["tool"], *([want["role"]] if "role" in want else []),
           *([repr(want.get("name") or want["window"])] if want else [])]
    out += [f"{k}={v!r}" for k, v in step.get("args", {}).items()]
    line = " ".join(out)
    return line if len(line) <= 120 else line[:117] + "..."


def written(keys):
    """What each of these keys writes, "" for one that writes nothing and may move the focus."""
    out = []
    for one in keys.split():
        try:
            held, key = combination(one)
        except BadKey:
            held, key = [], 0
        text = chr(key) if " " <= chr(key) <= "~" and set(held) <= {MODIFIERS["shift"]} else ""
        out.append(text.upper().translate(SHIFTED) if held else text)
    return out


def erases(keys):
    """Which of these keys take away the character before the cursor."""
    out = []
    for one in keys.split():
        try:
            held, key = combination(one)
        except BadKey:
            held, key = [], 0
        out.append(key == NAMED["backspace"] and set(held) <= {MODIFIERS["shift"]})
    return out


def looks_secret(text):
    """Known forms of keys, and `password: x`; not a mere word such as in the name `Password field`."""
    return bool(_VALUE.search(text)) and mask(text).count(HIDDEN) > text.count(HIDDEN)


class Recorder:
    def __init__(self, session):
        self.session = session             # a function: the server's session now
        self.lock, self.steps, self.size, self.missed = threading.Lock(), [], 0, 0
        self.gaps = []                     # how many steps there were when a replay did something in this session
        self.base, self.screen = "", None
        self.secrets = {}                  # text: whether it counts only as a whole word; kept for later sessions
        self.word, self.at = "", None      # what secret keys wrote so far in one place, and the key of that node

    def follow(self):
        """Begin a new list when there is another session than before, whoever started it: a tool or a replay."""
        state = self.session().state       # read once: the session can end at any time
        with self.lock:
            if state and state["base"] != self.base:
                if self.base:              # a private folder of before, which {{session}} would not mean any more
                    self.secrets[self.base] = False
                self.word, self.at = "", None
                self.steps, self.size, self.missed, self.gaps = [], 0, 0, []
                self.base, self.screen = state["base"], [state["width"], state["height"]]

    def replayed(self):
        """A replay did something: its steps are not kept, but that they are missing is told."""
        self.follow()
        with self.lock:
            if len(self.steps) not in self.gaps:
                self.gaps.append(len(self.steps))

    def withhold(self, tool, given, step, before, answer):
        """Remember the text of this call when it went, or may have gone, into a password field."""
        text = given.get(TEXTS.get(tool), "")
        pieces = written(text) if tool == "ui_key" else [text]
        back = erases(text) if tool == "ui_key" else [False]
        session, after = self.session(), {}
        if tool == "ui_key" and "".join(pieces).strip():
            after = session.look("name_focus")
        hidden = bool(text) and self._hidden(tool, text, pieces, step, before, answer, after)
        with self.lock:
            if hidden:
                self.secrets[text] = False
            here = tool in ("ui_key", "ui_type") and bool(self.at) and before.get("key") == self.at
            slip = here and bool(back) and all(back)       # corrected in a call of its own
            if slip and answer.get("status") == "refused":
                return                     # no key went out
            if not here or not (hidden or slip):
                self.word = ""
            if slip or hidden and tool in ("ui_key", "ui_type"):
                self._join(pieces, back)
            self.at = (after or before).get("key") if hidden or slip else None

    def _join(self, pieces, back):
        """Remember the words that these keys write, also with what the calls before wrote in the same field. Where a
        word ends is not known, so what may be only a part of one counts as a whole word only. BackSpace takes the
        last character off."""
        erasing = False
        for piece, erase in zip(pieces, back):
            if erase:
                if not erasing:            # what stood there may have been a secret too
                    self._word()
                self.word, erasing = self.word[:-1], True
                continue
            erasing = False
            if len(self.word) + len(piece) > WORD_MAX or not piece:
                self._word()
                self.word = ""
            self.word += piece
        self._word()

    def _word(self):
        for word in (self.word, self.word.strip()):
            if word:
                self.secrets.setdefault(word, True)

    def call(self, tool, function, given):
        """Call the tool and keep the step when it worked."""
        if tool not in STEPS or given.get("screen", "hidden") != "hidden":
            return function(**given)
        self.follow()
        on = STEPS[tool][1]
        usual = {k: p.default for k, p in inspect.signature(function).parameters.items()}
        told = {k: v for k, v in given.items() if k != "screen" and (v != usual[k] or type(v) is not type(usual[k]))}
        if on == SYSTEM:
            answer = function(**given)
            if answer.get("ok") and (tool not in CHANGES or given.get("action") in CHANGES[tool]):
                self._keep({"tool": tool, "args": told}, answer)
            return answer
        session = self.session()
        with session.hold() as free:
            if not free:
                return result(False, "refused", BUSY)
            if on == NODE and not given.get("ref"):
                on = POINT
            step, before = self._before(session, tool, on, told)
            answer = function(**given)
            if tool == "desktop_start":
                if not answer.get("started"):
                    return answer
                self.follow()
            self.withhold(tool, given, step, before, answer)
            if answer.get("ok"):
                self._keep(step, answer)
            return answer

    def _before(self, session, tool, on, given):
        """(the step with its target, what was seen of the target); the target is None when it could not be named."""
        step, seen = {"tool": tool}, {}
        args = {k: v for k, v in given.items() if k not in ("ref", "window")}
        if on == NODE:
            args = {k: v for k, v in args.items() if k not in ("x", "y")}
            seen, key = session.look("name_node", ref=given["ref"]), "node"
        elif on == FOCUS:
            seen, key = session.look("name_focus"), "focus"
        elif on == WINDOW:
            seen, key = session.look("name_window", window=given.get("window", "")), "window"
        elif on == POINT:
            pairs, key = PAIRS[tool], "window"
            x, y = (given.get(k, -1) for k in pairs[0])
            if isinstance(x, int) and isinstance(y, int) and x >= 0 and y >= 0:
                seen = session.look("name_point", x=min(x, 10000), y=min(y, 10000))
                for pair in pairs if seen["ok"] else ():
                    for name, corner in zip(pair, seen["origin"]):
                        args[name] = given.get(name, -1) - corner
        if on:
            step[key] = seen.get("target")
            if step[key] is None:
                step["note"] = f"could not be named: {seen.get('reason', '')}"[:300]
        if args:
            step["args"] = args
        return step, seen

    @staticmethod
    def _hidden(tool, text, pieces, step, before, answer, after):
        """Whether the text went, or may have gone, into a password field."""
        keys = tool == "ui_key"
        if keys and not "".join(pieces).strip():
            return False                   # a password can be typed key by key, but these write nothing
        want = step.get("node") or step.get("focus")
        name = want.get("name", "") if isinstance(want, dict) else ""
        if answer.get("secret") or answer.get("role") == "password text" or before.get("shows") == "secret" \
                or _SECRET_NAME.search(unicodedata.normalize("NFC", name)) or not text.strip(MASKS):
            return True
        if not keys:
            return bool(answer.get("ok")) and "text" not in answer and not (
                tool == "ui_type" and answer.get("way") == "clipboard" and answer["status"] == "confirmed")
        # GTK4 does not tell an empty password field from another one: only what stands in it afterwards does
        if not (after["ok"] and after.get("key") and after["key"] == before.get("key")):
            return True
        if before["shows"] == "nothing":   # a terminal, or a list with shortcuts: any key may lead somewhere else
            return not (after["shows"] == "nothing" and answer["status"] == "confirmed" and pieces[0].strip()
                        and not "".join(pieces[1:]).strip())
        # a key that writes nothing may have moved the focus, and a later one moved it back
        moved = pieces.index("") if "" in pieces else len(pieces)
        return after["shows"] != "plain" or bool("".join(pieces[moved:]).strip())

    def _keep(self, step, answer):
        if answer["status"] == "unverified":
            step["expect"] = "unverified"
        size = sum(map(len, form.strings(step)))
        with self.lock:
            if self.missed or len(self.steps) >= form.STEPS_MAX or self.size + size > KEPT_MAX:
                self.missed += 1           # a hole in the middle would be worse than an end that is missing
            else:
                self.steps.append(step)
                self.size += size

    # --- the file

    def save(self, path, title, params, overwrite):
        self.follow()
        try:
            with self.lock:
                steps, missed, gaps = list(self.steps), self.missed, list(self.gaps)
                writer = _Writer(self.base, self.secrets, params)
            if gaps and not steps:
                raise Bad("no step was done by hand in this session: a replay ran, and its steps are not saved")
            document = writer.document(title, steps, self.screen)
            size = form.write(path, document, overwrite)
        except (Bad, No) as e:
            return result(False, "refused", str(e))
        why = []
        if missed:
            why.append(f"only the first {len(steps)} steps are in it: {missed} later ones were too many")
        if gaps:
            where = [f"before step {n + 1}" if n < len(steps) else "after the last step" for n in gaps]
            why.append(f"a replay ran {' and '.join(where)}: its steps are not in the file")
        if unnamed := [str(n) for n, s in enumerate(document["steps"], 1) if "note" in s]:
            why.append(f"what step {', '.join(unnamed)} acted on could not be named: write it into the file, else it "
                       "is refused")
        needed = [name for name, value in document["params"].items() if value is None]
        out = {"steps": [f"{n} {brief(s)}" for n, s in enumerate(document["steps"], 1)], "bytes": size,
               "params": list(document["params"]), "without_value": needed}
        return result(True, "unverified" if why else "confirmed", "; ".join(why), **out)


def _forms(text):
    """A text as it was given, and composed and decomposed: programs show either."""
    return dict.fromkeys((text, unicodedata.normalize("NFC", text), unicodedata.normalize("NFD", text)))


def _bounded(text):
    """The text as a pattern that does not match in the middle of a word."""
    return (r"(?<![^\W_])" if text[0].isalnum() else "") + re.escape(text) + (
        r"(?![^\W_])" if text[-1].isalnum() else "")


class _Writer:
    """Turns the kept steps into those of a file: values become parameters, secrets and folders go."""

    def __init__(self, base, secrets, params):
        if len(params) > form.PARAMS_MAX:
            raise Bad(f"at most {form.PARAMS_MAX} parameters")
        for name, value in params.items():
            if not form.NAME.fullmatch(name) or name in form.RESERVED:
                raise Bad(f"{name[:40]!r} cannot be the name of a parameter: small letters, digits and _, and not "
                          + ", ".join(form.RESERVED))
            plain(f"the parameter {name}", value, form.TEXT_MAX)
            if not value:
                raise Bad(f"the parameter {name} has no value to look for in the steps")
        if len(set(params.values())) < len(params):
            raise Bad("two parameters have the same value")
        self.params, self.used = dict(params), set()
        self.secret, self.number = {}, 0   # text: the name of its parameter
        self.whole = {form_ for text, only in secrets.items() if only for form_ in _forms(text)}
        for text in secrets:
            self.withhold(text)
        home = os.path.expanduser("~")
        self.folders = {folder: name for name, some in (("home", {home, os.path.realpath(home)}), ("session", {base}))
                        for folder in some if folder.count("/") > 1 or name == "home" and folder not in ("", "/")}

    def withhold(self, text):
        """The placeholder of a text that is not written into the file."""
        if text not in self.secret:
            name = next((k for k, v in self.params.items() if v == text), None)
            if not name:
                self.number += 1
                while f"secret_{self.number}" in self.params:
                    self.number += 1
                name = f"secret_{self.number}"
            self.secret[text] = name
        self.used.add(self.secret[text])
        return "{{" + self.secret[text] + "}}"

    def _pattern(self, secret):
        """How a secret is looked for: a short one, or what may be a part of one, only as a whole word."""
        return _bounded(secret) if len(secret) <= 3 or secret in self.whole else re.escape(secret)

    def _holds(self, text, longer=0):
        """Whether a private folder, or a secret of more than so many characters, stands in this text."""
        return any(folder in text for folder in self.folders) or any(
            re.search(self._pattern(form_), text) for one in self.secret if len(one) > longer for form_ in _forms(one))

    def _parts(self, text, names, pattern):
        """Replace every match; the rest goes on to the next kind."""
        at, out = 0, []
        for found in re.finditer(pattern, text) if names else ():
            out += [(text[at:found.start()], False), (names[found[0]], True)]
            at = found.end()
        return [*out, (text[at:], False)]

    def cover(self, text):
        """A text of a step as it is written into the file."""
        secret = {form_: name for one, name in self.secret.items() for form_ in _forms(one)}
        values = {form_: k for k, v in self.params.items() if k not in self.secret.values() for form_ in
                  (unicodedata.normalize("NFC", v), v)}
        kinds = ((secret, self._pattern),
                 ({**self.folders, **values}, lambda t: re.escape(t) + r"(?![\w-])" if t in self.folders
                  else _bounded(t)))
        parts = [(text, False)]
        for names, pattern in kinds:
            pattern = "|".join(pattern(t) for t in sorted(names, key=len, reverse=True))
            parts = [new for part, done in parts for new in
                     ([(part, True)] if done else self._parts(part, names, pattern))]
        self.used.update(part for part, done in parts if done)
        return "".join("{{" + part + "}}" if done else form.literal(part) for part, done in parts)

    def _whole(self, text):
        """Keys and other words of the tools: a parameter can stand for all of it only."""
        if text in self.secret:
            return self.withhold(text)
        name = next((k for k, v in self.params.items() if v == text), None)
        self.used.update([name] if name else [])
        return "{{" + name + "}}" if name else form.literal(text)

    def _argv(self, argv):
        """A secret can be told by the option before it."""
        out = []
        for i, one in enumerate(argv):
            head, equals, value = one.partition("=")
            if i and argv[i - 1].startswith("-") and not looks_secret(argv[i - 1]) and mask_argv(
                    argv[i - 1:i + 1]).count(HIDDEN) > mask_argv(argv[i - 1:i]).count(HIDDEN) + one.count(HIDDEN):
                out.append(self.withhold(one))
            elif equals and value and one.startswith("-") and looks_secret(one):
                out.append(self.cover(head + "=") + self.withhold(value))
            else:
                out.append(self._text(one))
        return out

    def _text(self, text):
        known = text in self.secret or len(text) > form.TEXT_MAX or looks_secret(text)
        return self.withhold(text) if known and text else self.cover(text)

    def step(self, step):
        out = {}
        for key, value in step.items():
            if key == "args":
                out[key] = {k: self._argv(v) if k == "argv" else self._whole(v) if k in _WHOLE else
                            self._text(v) if isinstance(v, str) else v for k, v in value.items()}
            else:
                out[key] = value if key == "note" else form.mapped(value, self._text)
        return out

    def document(self, title, steps, screen):
        plain("title", title, form.TITLE_MAX)
        if not steps:
            raise Bad("no step of this session has worked yet")
        # twice: a secret that is found in a late step may stand in an earlier one too
        for _ in range(2):
            self.used = set()
            out = [self.step(s) for s in steps]
        for step in out:
            if "note" in step:
                step["note"] = self.cover(step["note"]).replace("{{", "(").replace("}}", ")")
        if unused := [name for name in self.params if name not in self.used]:
            raise Bad(f"the value of {', '.join(unused)} is in no step: give it as it was used")
        for what, text in (("title", title), *(("name of a parameter", name) for name in self.params)):
            if looks_secret(text) or self._holds(text, longer=3):
                raise Bad(f"the {what} holds a secret text or a private folder")
        withheld = set(self.secret.values())
        params = {name: None if name in withheld or looks_secret(value) or self._holds(value) else value
                  for name, value in self.params.items()}
        params.update({name: None for name in sorted(withheld & self.used - set(params))})
        return {"labhand_workflow": form.VERSION, "title": title, **({"screen": screen} if screen else {}),
                "params": params, "steps": out}
