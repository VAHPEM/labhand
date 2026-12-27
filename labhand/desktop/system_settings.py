"""sys_settings: GNOME settings over gsettings.

A value is first set in a throw-away key file (GLib's own backend `keyfile`), never in the user's settings: GLib then
judges type and range itself, and tells how it writes the value, which is what is read back later.
"""
import fnmatch
import re
import tempfile

from .session import No, result
from .system_run import (Slow, answered, clean, failed, fitting, good, one_of, run, session_env, settle, short,
                         shown, word)

# (schema, key, why): never set. Lower-case patterns, compared in any case; the schema's path is compared too, since a
# schema that can be put at any path could else write the same place under another name. Reading is allowed.
REFUSED = (
    ("*.screensaver", "*", "locks or opens the screen"),
    ("org.gnome.desktop.session", "*", "the idle time after which the screen locks"),
    ("org.gnome.sessionmanager", "*", "what the session starts, and how it ends"),
    ("org.gnome.gnome-session", "*", "what the session starts, and how it ends"),
    ("org.gnome.desktop.lockdown*", "*", "forbids or allows locking, logging out and the command line"),
    ("*.login-screen*", "*", "how the machine is opened"),
    ("org.gnome.desktop.break-reminders*", "lock-screen", "locks the screen"),
    ("org.gnome.desktop.screen-time-limits*", "*", "locks the screen after a time"),
    ("org.gnome.desktop.notifications*", "*lock-screen", "what a locked machine shows"),
    ("*.smartcard*", "removal-action", "locks the screen or logs out"),
    ("*.plugins.power", "sleep-inactive-*", "sends the machine to sleep, which locks it, or logs out"),
    ("*.plugins.power", "lid-close-*", "sends the machine to sleep, which locks it, or logs out"),
    ("*.plugins.power", "power-button-action", "ends the session or sends the machine to sleep"),
    ("org.gnome.desktop.privacy", "usb-protection*", "lets devices in while the screen is locked"),
    ("*remote-desktop*", "*", "opens the screen to others"),
    ("org.gnome.vino*", "*", "opens the screen to others"),
    ("*.plugins.sharing*", "*", "opens files or the screen to others"),
    ("*.media-keys*", "custom-keybinding*", "a key that starts a program"),
    ("*.custom-keybinding*", "*", "a key that starts a program"),
    ("*.media-keys", "screensaver*", "the key that locks the screen"),
    ("*.media-keys", "logout*", "the key that ends the session"),
    ("org.gnome.desktop.default-applications*", "*", "which program is started"),
    ("org.gnome.desktop.applications*", "*", "which program is started"),
    ("org.gnome.desktop.media-handling", "auto*", "starts programs from a medium that is put in"),
    ("org.gnome.desktop.thumbnailers*", "*", "which programs are started for files"),
    ("org.gnome.desktop.a11y.applications", "*", "starts the screen reader, the magnifier or the keyboard"),
    ("org.gnome.shell", "*extension*", "loads code into the desktop shell"),
    ("org.gnome.shell", "development-tools", "opens the shell to code that is typed in"),
    ("org.gnome.shell", "*-history", "commands that the shell offers to run"),
    ("*", "toolkit-accessibility", "decides whether other tools can read the windows"),
    ("*", "*command*", "a program that is started"),
    ("*", "exec*", "a program that is started"),
    ("*system.proxy*", "*", "sends the network traffic elsewhere"),
    ("*gnome.crypto*", "*", "the keyring's own"),
    ("*seahorse*", "*", "the keyring's own"),
    ("*keyring*", "*", "the keyring's own"),
    ("*polkit*", "*", "the authorisation dialog's own"),
    ("*policykit*", "*", "the authorisation dialog's own"),
)
SETTLE_S = 3
VALUE_MAX = 4000


def _path_name(path):
    """A settings path in the form of a schema's name."""
    return path.strip("/").replace("/", ".")


def why_not_set(schema, path, key):
    """The reason of the line that forbids to set this key, or None."""
    names = [schema.casefold(), _path_name(path).casefold()]
    for pattern, keys, why in REFUSED:
        if fnmatch.fnmatchcase(key.casefold(), keys) and any(fnmatch.fnmatchcase(n, pattern) for n in names):
            return why
    return None


def _paths():
    """{schema: its fixed path}."""
    lines = good("gsettings", "list-schemas", "--print-paths", env=session_env()).splitlines()
    return {name: path for name, _, path in (x.partition(" ") for x in lines)}


def _list(schema):
    names = good("gsettings", "list-keys", schema, env=session_env()).split()
    values = {}
    for line in good("gsettings", "list-recursively", schema, env=session_env()).splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == schema.partition(":")[0]:
            values[parts[1]] = parts[2]
    lines = [shown(f"{k} = {values.get(k, '?')}", 200) for k in sorted(names)]
    kept, missing = fitting(lines)
    return result(schema=schema, keys=kept, left_out=missing, reason=f"{missing} more keys left out" if missing else "")


def _get(schema, key):
    return good("gsettings", "get", schema, key, env=session_env()).rstrip("\n")


def _trial(schema, key, value):
    """How GLib writes this value of this key; refuses when type or range do not fit. The user's settings are not
    touched: the key file is in a folder that is deleted at once."""
    with tempfile.TemporaryDirectory(prefix="labhand-") as folder:
        env = {**session_env(), "GSETTINGS_BACKEND": "keyfile", "XDG_CONFIG_HOME": folder}
        out = run("gsettings", "set", schema, key, value, env=env)
        if out.code:
            said = "it does not fit" if out.err.startswith("Usage") else shown(out.err or out.out, 200)
            takes = run("gsettings", "range", schema, key, env=env)
            raise No(f"value refused: {said}; the key takes: {short(clean(takes.out), 300)}")
        return good("gsettings", "get", schema, key, env=env).rstrip("\n")


def check_settings(action, schema, key, value):
    """Refuse what the arguments alone show to be wrong, also a key that REFUSED names."""
    one_of("action", action, ("get", "list", "set"))
    word("schema", schema)
    if not re.fullmatch(r"[A-Za-z0-9._-]+(:/([A-Za-z0-9._:@-]+/)+)?", schema):
        raise No("schema must be a schema's name, with :/its/path/ behind it only for one without a fixed path")
    if action == "list":
        return
    if not re.fullmatch(r"[A-Za-z0-9-]+", word("key", key)):
        raise No("key must be the name of a key")
    if action == "get":
        return
    if not value or len(value) > VALUE_MAX or any(
            c < " " or "\x7f" <= c <= "\x9f" or "\ud800" <= c <= "\udfff" for c in value):
        raise No(f"value must be 1 to {VALUE_MAX} characters without control characters; write a new line as \\n, "
                 "an empty text as ''")
    name, _, path = schema.partition(":")
    if why := why_not_set(name, path, key):
        raise No(f"refused: {why}")


@answered
def settings(action, schema, key, value):
    check_settings(action, schema, key, value)
    if action == "list":
        return _list(schema)
    if action == "get":
        said = _get(schema, key)
        return result(schema=schema, key=key, value=shown(said, 2500),
                      reason="the value is cut" if len(said) > 2500 else "")
    return _set(schema, key, value)


def _set(schema, key, value):
    name, _, path = schema.partition(":")  # again, now with the path that the schema has by itself
    if why := why_not_set(name, path or _paths().get(name, ""), key):
        raise No(f"refused: {why}")
    old = _get(schema, key)
    if len(old) > VALUE_MAX:
        raise No("the present value is too long to be given back, so it is not replaced")
    wanted = _trial(schema, key, value)
    if good("gsettings", "writable", schema, key, env=session_env()).strip() != "true":
        raise No("the administrator has locked this key")
    fields, note = {"schema": schema, "key": key, "old": old}, ""
    if old == wanted:
        return result(reason="it had this value already", value=wanted, **fields)
    try:
        out = run("gsettings", "set", schema, key, value, env=session_env())
        if out.code:
            raise failed("gsettings", out)
    except Slow as e:
        note = f"{e}; "
    now, why = settle(lambda: _get(schema, key), lambda v: v == wanted, SETTLE_S)
    if now is None or why:
        return result(False, "unverified", f"{note}it was set, the value could not be read: {why}", **fields)
    if now != wanted:
        return result(False, "unverified", f"{note}it was set, but the value reads otherwise", value=now, **fields)
    return result(value=now, **fields)
