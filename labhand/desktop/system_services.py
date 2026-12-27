"""sys_services and sys_journal: units and the journal, over systemctl and journalctl."""
import json
import re
import time

from . import system_guard as guard
from .session import No, result, whole
from .system_mask import CUT
from .system_run import (Slow, answered, clean, failed, fitting, good, left, one_of, plain_env, run, scaled, session_env,
                         settle, short, shown, word)

_UNIT = re.compile(r"[A-Za-z0-9:_.\\@][A-Za-z0-9:_.\\@-]*")
SHOWN = ("Result", "MainPID", "UnitFileState", "ActiveEnterTimestamp", "MemoryCurrent",
         "InvocationID", "Type", "RemainAfterExit", "Job")
SETTLE_S = 12
PRIORITIES = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")
SCAN = 5000                                # journal records looked at in one call
LINE = 300


def _env(scope):
    return session_env() if scope == "user" else plain_env()


def _unit_name(unit):
    word("unit", unit)
    if not _UNIT.fullmatch(unit):
        raise No("unit must be the name of one unit, without patterns, paths or blanks")
    return guard.full_name(unit)


def show(names, scope="user"):
    """The properties of units, as a list of dicts. A name that systemd does not know is a unit `not-found`."""
    text = good("systemctl", f"--{scope}", "--no-ask-password", "--no-pager", "show",
                "--property=" + ",".join(guard.PROPERTIES + SHOWN), "--", *names, env=_env(scope))
    units = [dict(line.partition("=")[::2] for line in block.split("\n")) for block in text.strip("\n").split("\n\n")]
    if len(units) != len(names) or not all(u.get("Id") for u in units):
        raise No("the answer of systemctl could not be read")
    return units


def _free(name, key, scope="user"):
    """A property of a unit that is free text. Always read alone: a line of it can look like any other property."""
    return good("systemctl", f"--{scope}", "--no-ask-password", "--no-pager", "show", "--value", f"--property={key}",
                "--", name, env=_env(scope)).strip("\n")


def _texts(name, scope="user"):
    return {key: _free(name, key, scope) for key in ("Description", "ExecStart")}


def _one(name, scope):
    unit = show([name], scope)[0]
    if unit.get("LoadState") != "loaded":
        raise No(f"{name}: {unit.get('LoadState') or 'unknown'}")
    return unit


def _facts(unit, texts):
    command = re.findall(r"argv\[\]=(.*?) ; ignore_errors=", texts["ExecStart"], re.S)
    memory = unit.get("MemoryCurrent", "")
    facts = {"unit": unit["Id"], "active": unit.get("ActiveState", ""), "sub": unit.get("SubState", ""),
             "result": unit.get("Result", ""), "enabled": unit.get("UnitFileState", ""),
             "pid": int(unit.get("MainPID") or 0), "since": unit.get("ActiveEnterTimestamp", ""),
             "memory_mb": round(int(memory) / 2**20, 1) if memory.isdigit() and int(memory) < 2**60 else None,
             "description": shown(texts["Description"]), "command": shown(" ; ".join(command), 400)}
    return {k: v for k, v in facts.items() if v not in ("", None, 0)}


def _list(part, scope):
    text = good("systemctl", f"--{scope}", "--no-ask-password", "--no-pager", "list-units", "--all",
                "--type=service", "--output=json", env=_env(scope))
    try:
        units = [u for u in json.loads(text or "[]") if part.casefold() in u["unit"].casefold()]
    except (ValueError, KeyError, TypeError):
        raise No("the list of systemctl could not be read") from None
    order = {"failed": 0, "activating": 1, "deactivating": 1, "reloading": 1, "active": 2}
    units.sort(key=lambda u: (order.get(u["active"], 3), u["unit"]))
    lines = []
    for u in units:
        about = shown(u.get("description", ""), 40)
        lines.append(f"{clean(u['unit'])} {u['active']}/{u['sub']}" + (f" - {about}" if about != u["unit"] else ""))
    kept, missing = fitting(lines)
    return result(units=kept, total=len(lines), left_out=missing,
                  reason=f"{missing} more; give a part of the name as unit" if missing else "")


def check_services(action, unit, scope):
    """Refuse what the arguments alone show to be wrong; the full name of the unit, for list the part of a name."""
    one_of("action", action, ("list", "status", "start", "stop", "restart"))
    one_of("scope", scope, ("user", "system"))
    if action == "list":
        return word("unit", unit, empty=True)
    if scope == "system" and action != "status":
        raise No("system units are read only: changing them needs an administrator")
    return _unit_name(unit)


@answered
def services(action, unit, scope):
    name = check_services(action, unit, scope)
    if action == "list":
        return _list(name, scope)
    before = _one(name, scope)
    if action == "status":
        return result(**_facts(before, _texts(before["Id"], scope)))
    if why := guard.why_not(action, before, show, lambda name: _free(name, "ExecStart")):
        raise No(f"refused: {why}")
    return _change(action, before)


def _change(action, before):
    # the id, not the typed name: what was looked at is what is acted on
    name, note = before["Id"], ""
    texts = _texts(name)                   # now: a failure after the change must not read as a refusal
    if action == "start" and before.get("ActiveState") == "active":
        return result(reason="it was active already", was="active", **_facts(before, texts))
    try:
        out = run("systemctl", "--user", "--no-ask-password", "--no-pager", "--no-block", action, "--", name,
                  env=session_env())
        if out.code:
            raise failed("systemctl", out)
    except Slow as e:
        note = f"{e}; "

    def there(unit):
        state, fresh = unit["ActiveState"], unit.get("InvocationID") != before.get("InvocationID")
        if unit.get("Job", "0") not in ("", "0"):
            return False
        if action == "stop":
            return state in ("inactive", "failed")
        ran = fresh and unit.get("Type") == "oneshot" and state == "inactive" and unit.get("Result") == "success"
        return ran or state == "active" and (fresh or not before.get("InvocationID"))

    def read():
        return show([name])[0]

    def over(unit):
        return there(unit) or unit["ActiveState"] == "failed" and unit.get("Job", "0") in ("", "0") and (
            unit.get("InvocationID") != before.get("InvocationID"))

    after, why = settle(read, over, SETTLE_S)
    was = before.get("ActiveState", "")
    if after is None or why:
        return result(False, "unverified", f"{note}{action} was asked for, the state could not be read: {why}",
                      unit=name, was=was)
    if there(after):
        return result(was=was, **_facts(after, texts))
    return result(False, "unverified", f"{note}{action} was asked for; the unit is {after['ActiveState']}/"
                  f"{after.get('SubState', '')}, result {after.get('Result', '')}", was=was, **_facts(after, texts))


def _since(text):
    """A time for journalctl: 90s, 30m, 1h, 2d, 1w before now, or a date with or without a time."""
    if found := re.fullmatch(r"(\d{1,6})\s?(s|m|min|h|d|w)", text):
        unit = {"s": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "w": 604800}[found[2]]
        return f"@{max(0, int(time.time()) - int(found[1]) * unit)}"
    if text in ("today", "yesterday") or re.fullmatch(r"\d{4}-\d\d-\d\d([ T]\d\d:\d\d(:\d\d)?)?", text):
        return text.replace("T", " ")
    raise No("since must be like 30m, 1h, 2d, today, or 2026-01-31 14:00")


def _level(text):
    level = {"error": "err", "warn": "warning", "critical": "crit"}.get(text, text)
    if level.isascii() and level.isdigit() and int(level) < 8:
        level = PRIORITIES[int(level)]
    one_of("priority", level, PRIORITIES)
    return level


def _record(line, whole_text):
    """(time, who, masked message) of one JSON line of the journal, None when it is broken. The message is cut unless
    a text is searched in it."""
    try:
        one = json.loads(line)
        said = one.get("MESSAGE")
        if isinstance(said, list):         # bytes that are not text
            said = bytes(said).decode("utf-8", "replace") if all(isinstance(x, int) for x in said) else said[0]
        at = time.localtime(int(one["__REALTIME_TIMESTAMP"]) / 1e6)
        who = one.get("SYSLOG_IDENTIFIER") or one.get("_COMM") or "?"
        who = f"{shown(who, 40)}[{one.get('_PID', '?')}]"
        return time.strftime("%m-%d %H:%M:%S", at), who, shown(said or "", None if whole_text else LINE * 4)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None


@answered
def journal(unit, since, priority, text, lines, scope):
    one_of("scope", scope, ("user", "system"))
    whole("lines", lines, 1, 500)
    # --all: without it a message of more than 4096 bytes comes as null
    args = [f"--{scope}", "--no-pager", "--all", "--reverse", f"--lines={SCAN}", "--output=json",
            "--output-fields=MESSAGE,SYSLOG_IDENTIFIER,_COMM,_PID", "--since=" + _since(word("since", since))]
    if unit:
        args.append(f"--unit={_unit_name(unit)}")
    if priority:
        args.append("--priority=" + _level(word("priority", priority)))
    if text:
        word("text", text)
        args += ["--case-sensitive=no", "--grep=" + r"\Q" + text.replace(r"\E", r"\E\\E\Q") + r"\E"]
    out = run("journalctl", *args, env=_env(scope), limit=15)
    if out.code and (out.err.strip() or out.code != 1):
        raise failed("journalctl", out)
    raw = [x for x in (out.out.split("\n")[:-1] if out.cut else out.out.split("\n")) if x and x[0] != "-"]
    records = []
    for x in raw:
        if left() < 2:
            break
        records.append(_record(x, bool(text)))
    found = [r for r in records if r and (not text or clean(text).casefold() in r[2].casefold())]
    broken = sum(1 for r in records if not r)
    unseen = sum(1 for r in records if r and CUT in r[2] and r not in found)
    newest = [f"{at} {who}: {short(said, LINE)}" for at, who, said in found[:lines]]
    kept, _ = fitting(newest, scaled(lines, 50))
    more, capped = len(found) - len(kept), out.cut or len(raw) >= SCAN or len(records) < len(raw)
    notes = [f"{'at least ' if capped else ''}{more} older lines left out"] if more or capped else []
    if broken:
        notes.append(f"{broken} records could not be read")
    if unseen:                             # journalctl found the text behind the part that is masked
        notes.append(f"{unseen} records left out: too long to be searched to their end")
    if hint := shown(out.err.strip()):     # journalctl says there when some of the journal is not readable
        notes.append(hint)
    return result(True, "unverified" if hint else "confirmed", "; ".join(notes), lines=kept[::-1], left_out=more)

