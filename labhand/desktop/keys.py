"""The names of keys as people write them, `Ctrl+Shift+Tab`, as X keysyms. Pure: no session is needed."""
MODIFIERS = {"ctrl": 0xffe3, "control": 0xffe3, "shift": 0xffe1, "alt": 0xffe9, "super": 0xffeb, "meta": 0xffeb,
             "win": 0xffeb}
NAMED = {"return": 0xff0d, "enter": 0xff0d, "escape": 0xff1b, "esc": 0xff1b, "tab": 0xff09, "backspace": 0xff08,
         "delete": 0xffff, "del": 0xffff, "insert": 0xff63, "home": 0xff50, "end": 0xff57, "pageup": 0xff55,
         "pagedown": 0xff56, "left": 0xff51, "up": 0xff52, "right": 0xff53, "down": 0xff54, "space": 0x20,
         "plus": 0x2b, "minus": 0x2d, "menu": 0xff67, "print": 0xff61, **{f"f{i}": 0xffbd + i for i in range(1, 13)}}
COMBINATIONS_MAX = 50


class BadKey(ValueError):
    pass


def modifiers(text):
    """`Ctrl+Shift` as keysyms, each once."""
    out = []
    for name in filter(None, text.replace(" ", "").casefold().split("+")):
        if name not in MODIFIERS:
            raise BadKey(f"no modifier {name!r}; there are Ctrl, Shift, Alt and Super")
        if MODIFIERS[name] not in out:
            out.append(MODIFIERS[name])
    return out


def combination(text):
    """([modifiers], key) of one combination; a modifier alone is a key."""
    head, _, last = text.rpartition("+")
    if not last and text:                  # `+` itself, or `Ctrl++`
        head, last = text[:-1].removesuffix("+"), "plus"
    if not last:
        raise BadKey("give a key, for example Ctrl+S or Return")
    held, name = modifiers(head), last.casefold().replace("_", "")
    if name in MODIFIERS:
        return held, MODIFIERS[name]
    if name in NAMED:
        return held, NAMED[name]
    if len(last) == 1 and "!" <= last <= "~":
        return held, ord(last.lower())     # a letter names its key: a capital is Shift+A
    raise BadKey(f"no key {last!r}; text goes in with ui_type")


def parse(text):
    """The combinations of `Tab Tab Return`, in order."""
    found = [combination(part) for part in text.split()]
    if not 0 < len(found) <= COMBINATIONS_MAX:
        raise BadKey(f"give 1 to {COMBINATIONS_MAX} keys or combinations, separated by spaces")
    return found
