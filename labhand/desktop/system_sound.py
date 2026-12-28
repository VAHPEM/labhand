"""sys_audio over wpctl (WirePlumber) and sys_notify over gdbus."""
import re

from .session import No, plain, result
from .system_run import Slow, answered, clean, failed, good, one_of, run, session_env, settle, shown, word

URGENCY = {"low": 0, "normal": 1, "critical": 2}
SETTLE_S = 3
MOST_NODES = 12
_KINDS = {"Sinks": "output", "Sources": "input"}
_NODE = re.compile(r"[\s│]*(\*)?\s*(\d+)\.\s(.*?)\s*(?:\[vol: ([\d.]+)( MUTED)?\])?\s*")
_FILTER = re.compile(r"[\s│]*(\*)?\s*(\d+)\.\s(.*?)\s*\[Audio/(Sink|Source)\]\s*")


def _tree(*options):
    """The outputs and inputs in the section Audio of `wpctl status`."""
    nodes, audio, kind = [], False, None
    for line in good("wpctl", "status", *options, env=session_env()).splitlines():
        if re.fullmatch(r"\w+", line):
            audio, kind = line == "Audio", None
        elif found := re.match(r" [├└]─ (\w+):", line):
            kind = found[1]
        elif audio and kind in _KINDS and (found := _NODE.fullmatch(line)):
            nodes.append({"id": int(found[2]), "kind": _KINDS[kind], "name": found[3], "default": bool(found[1]),
                          "volume": found[4] and round(float(found[4]) * 100), "muted": bool(found[5])})
        elif audio and kind == "Filters" and (found := _FILTER.fullmatch(line)):
            nodes.append({"id": int(found[2]), "kind": _KINDS[found[4] + "s"], "name": found[3],
                          "default": bool(found[1]), "volume": None, "muted": False})
    return nodes


def _volume(node):
    text = good("wpctl", "get-volume", str(node), env=session_env())
    found = re.match(r"Volume: ([\d.]+)( \[MUTED\])?", text)
    if not found:                          # wpctl ends with 0 also when there is no such node
        raise No(shown(text) or "wpctl told no volume")
    return {"volume": round(float(found[1]) * 100), "muted": bool(found[2])}


def _nodes():
    nodes, technical = _tree(), {n["id"]: n["name"] for n in _tree("--name")}
    for node in nodes:
        node["node"] = technical.get(node["id"], "")
        if node["volume"] is None:
            node.update(_volume(node["id"]))
    return nodes


def _public(node):
    return {**node, "name": shown(node["name"], 80), "node": shown(node["node"], 100)}


def _pick(nodes, target):
    """The one node that `target` means: an id, a name, or the default output or input."""
    word("target", target, empty=True)
    if target in ("", "output", "input"):
        found = [n for n in nodes if n["default"] and n["kind"] == (target or "output")]
        if not found:
            raise No(f"there is no default {target or 'output'}")
    else:
        found = [n for n in nodes if target in (str(n["id"]), n["node"], n["name"])]
    if len(found) != 1:
        raise No(f"{len(found)} outputs and inputs are called {shown(target, 60)}; give the id that status shows")
    return found[0]


def _wanted(action, target, value):
    """(the field to change, the value it shall read)."""
    if action == "volume":
        found = re.fullmatch(r"(\d{1,3}) ?%?", value, re.A)
        if not found or int(found[1]) > 100:
            raise No("value must be a volume from 0 to 100 (percent)")
        return "volume", int(found[1])
    if action == "mute":
        if value not in ("on", "off"):
            raise No("value must be on or off")
        return "muted", value == "on"
    if value:
        raise No("default takes no value")
    if target in ("", "output", "input"):
        raise No("target is missing: the id or the name of an output or input")
    return "default", True


def check_audio(action, target, value):
    """Refuse what the arguments alone show to be wrong; the field and its new value, None for status."""
    one_of("action", action, ("status", "volume", "mute", "default"))
    word("target", target, empty=True)
    if action != "status":
        return _wanted(action, target, value)
    if value:
        raise No("status takes no value")
    return None


@answered
def audio(action, target, value):
    change = check_audio(action, target, value)
    if not change:
        nodes = _nodes()
        chosen = [_pick(nodes, target)] if target else nodes
        missing = max(0, len(chosen) - MOST_NODES)
        return result(nodes=[_public(n) for n in chosen[:MOST_NODES]], left_out=missing,
                      reason=f"{missing} more left out" if missing else "")
    key, wanted = change
    nodes = _nodes()
    node = _pick(nodes, target)
    old, note = node[key], ""
    if action == "default":
        old = next((n["node"] or n["name"] for n in nodes if n["default"] and n["kind"] == node["kind"]), "")
        args = ("set-default", str(node["id"]))
    elif action == "volume":
        args = ("set-volume", str(node["id"]), f"{wanted}%")
    else:
        args = ("set-mute", str(node["id"]), str(int(wanted)))
    try:
        out = run("wpctl", *args, env=session_env())
        if out.code or "not found" in out.out + out.err:
            raise failed("wpctl", out)
    except Slow as e:
        note = f"{e}; "

    def read():
        if action != "default":
            return {**node, **_volume(node["id"])}
        now = next((n for n in _tree() if n["id"] == node["id"]), None)
        if not now:
            raise No("the output or input is gone")
        return {**node, "default": now["default"]}

    now, why = settle(read, lambda n: n[key] == wanted, SETTLE_S)
    if now is None or why:
        return result(False, "unverified", f"{note}{action} was asked for, the state could not be read: {why}")
    fields = {"old": shown(old, 100) if isinstance(old, str) else old, "node": _public(now)}
    if now[key] != wanted:
        return result(False, "unverified", f"{note}{action} was asked for, but {key} reads {now[key]}", **fields)
    return result(**fields)


def _quoted(text):
    """A text as a GVariant string: gdbus reads every argument as one."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


def check_notify(title, body, urgency):
    """Refuse what the arguments alone show to be wrong."""
    one_of("urgency", urgency, tuple(URGENCY))
    plain("title", title, 200)
    plain("body", body, 2000)
    if not clean(title).strip():
        raise No("title is missing")


@answered
def notify(title, body, urgency):
    check_notify(title, body, urgency)
    body = "\n".join(clean(x) for x in body.splitlines())
    for mark, name in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):     # a body may hold markup; ours is text
        body = body.replace(mark, name)
    try:
        text = good("gdbus", "call", "--session", "--timeout", "5", "--dest", "org.freedesktop.Notifications",
                    "--object-path", "/org/freedesktop/Notifications",
                    "--method", "org.freedesktop.Notifications.Notify", "'labhand'", "uint32 0", "''",
                    _quoted(clean(title)), _quoted(body), "@as []", f"{{'urgency': <byte {URGENCY[urgency]}>}}",
                    "int32 -1", env=session_env())
    except No as e:
        if isinstance(e, Slow) or "imeout" in str(e):
            raise No(f"{e}; it may have been shown", "unverified") from None
        raise
    found = re.fullmatch(r"\(uint32 (\d+),\)\s*", text)
    if not found or found[1] == "0":
        raise No("the notification server returned no id", "unverified")
    return result(id=int(found[1]))
