"""Which windows of the real screen are never touched: terminals, ccbridge, password managers, the keyring, every dialog
that asks for a password, and whatever cannot be identified. Runs in the helper.

A window is judged by its processes, which the bus or the shell tells, and by those above them: the executable, the
script that an interpreter runs, and whether one holds the master side of a pseudo-terminal, which every terminal must. What a
program says of itself (title, class) can only refuse a window, never allow one. No argument of a tool changes this.
"""
import fnmatch
import os
import re
import time
import unicodedata

import procs
from atspi import DAEMON, Fail

TERMINALS = ("ptyxis*", "gnome-terminal*", "kgx", "gnome-console*", "konsole*", "xterm*", "uxterm", "rxvt*", "urxvt*",
             "alacritty*", "kitty*", "foot", "footclient", "wezterm*", "ghostty*", "tilix*", "terminator*", "guake*",
             "tilda", "yakuake", "xfce4-terminal*", "mate-terminal*", "lxterminal*", "qterminal*", "terminology*", "st",
             "blackbox*", "cool-retro-term", "warp*", "rio", "contour", "deepin-terminal*", "hyper", "tabby",
             "waveterm*", "x-terminal-emulator", "org.gnome.ptyxis*", "org.gnome.console*", "org.gnome.terminal*")
SECRETS = ("keepass*", "bitwarden*", "1password*", "seahorse*", "enpass*", "proton-pass*", "protonpass*", "lastpass*",
           "dashlane*", "nordpass*", "kwallet*", "qtpass*", "gopass*", "buttercup*", "secrets", "gnome-passwordsafe*",
           "authenticator*", "*passwordsafe*", "org.gnome.seahorse*", "org.keepassxc*")
ASKERS = ("gnome-keyring*", "gcr-*", "gcr4-*", "polkit*", "*-polkit-*", "pkexec", "pinentry*", "*askpass*", "gdm*",
          "gnome-shell*", "swaylock*", "xscreensaver*", "gnome-screensaver*", "gnome-initial-setup*")
OURS = ("ccbridge*", "ccb-*")
PORTALS = ("xdg-desktop-portal*",)          # its dialogs share the screen, allow input and give permissions
KEEPS, ASKS = "a password manager", "a part of the login, the keyring or the authorisation"
KINDS = ((TERMINALS, "a terminal"), (SECRETS, KEEPS), (ASKERS, ASKS), (OURS, "ccbridge's own window"),
         (PORTALS, "the desktop portal, whose dialogs give programs permissions"))
LAUNCHERS = ("gnome-shell", *PORTALS)      # as a parent: it starts what the user chose, and that is not a part of it
SANDBOX = ("xdg-dbus-proxy", "bwrap")
GENERAL = {"app", "main", "index", "init", "cli", "run", "start", "launch", "launcher", "server", "background", "electron",
           "resources", "dist", "build", "src", "bin", "lib", "lib64", "libexec", "share", "usr", "opt", "out", "current",
           "python", "python3", "node", "node_modules", "scripts", "program", "gui"}
ABOVE_MAX = 64
GONE = "a process above it ended just now"
CHOOSERS = ("org.gnome.Nautilus", "org.gnome.NautilusDevel")       # the file manager shows the portal's (GNOME 50)
ASKING = "/org/freedesktop/portal/desktop/request"     # below it lies an object for each dialog that is open
INTERPRETERS = ("python*", "node", "nodejs", "gjs*", "java", "perl*", "ruby*", "bash", "sh", "dash", "zsh", "lua*",
                "electron*", "wine*", "env")
PASSWORD = ("password", "passphrase", "passcode", "passwort", "mật khẩu", "mot de passe", "contraseña")
# whole words in the name of a field, beside those
NAMED = re.compile(r"(?<![^\W_])(?:pin|pincode|secret|security code|access key|api key|token|otp|mật mã|mã xác nhận|mã bảo mật)(?![^\W_])")
LOGIN = ("log in", "login", "sign in", "unlock", "authentication", "authenticate", "đăng nhập", "xác thực", "mở khóa")
MASKS = "\u2022\u25cf*"
SECRET_ROLE = "password text"
SHOW = b"peek"                             # GTK's action that shows a password; as text a test takes it for a tool's name
FRESH_S = 0.5                              # so long the look at the process table is good


def _match(name, table):
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in table)


def _kind(name):
    name = os.path.basename(name).casefold()
    for end in (".py", ".js", ".sh", ".jar", ".real", ".appimage", "-bin"):
        name = name.removesuffix(end)
    return next((what for table, what in KINDS if _match(name, table)), "")


def _named(words):
    """The words that name a script. A general name (app.asar, main.js) says nothing: then its folder does, the first one
    upwards with a name of its own; "" when there is none."""
    out = []
    for word in words:
        parts = [p for p in word.split("/") if p not in ("", ".", "..")]
        ours = "ccbridge" in parts
        while parts and _plain(parts[-1]) in GENERAL:
            parts.pop()
        out += [parts[-1] if parts else "", *(["ccbridge"] if ours else [])]
    return out


def _plain(name):
    return name.casefold().removeprefix("__").split(".")[0].removesuffix("__")


def _apart(words, exe):
    """Electron writes its command line again as one word with spaces. The script in it is the path after the options, which
    may have spaces in it: just one way to read it must be a file that is there. Else no script is told, which is refused
    as one that cannot be identified."""
    if not _match(os.path.basename(exe).casefold(), ("electron*",)) or any(words[1:]) or " " not in words[0]:
        return words
    pieces, out = words[0].removeprefix(exe).split(" ")[1:], [exe]
    for i, piece in enumerate(pieces):
        if piece.startswith("/"):
            ends = [j for j in range(i + 1, len(pieces) + 1) if os.path.exists(" ".join(pieces[i:j]))]
            return [*out, " ".join(pieces[i:ends[0]]), *pieces[ends[0]:]] if len(ends) == 1 else [exe]
        if piece and not piece.startswith("-"):
            return [exe]                   # a path from an unknown folder, or the rest of an option with a space
        out += [piece] if piece else []
    return out


class Programs:
    """What the process of a window is. Asked anew before every input, as a process may become another program.

    The window that the user sees can be made by several processes: a web page has one of its own. So the processes above
    are judged too, up to where the program was started from: the shell of the session or what started that; a portal,
    which only starts what the user chose; and a process that leads a terminal's session, as the shell in a terminal does.
    What is above that one is the terminal it was started in, which says nothing about the program."""

    def __init__(self, shell=0):
        self.seen = {}                     # (pid, start time, with those below): (when, whether it holds a terminal)
        self.shell = shell                 # the process of the session's shell

    def refused(self, pid):
        """Why nothing may be done in the windows of this process, or ""."""
        for _ in range(3):                 # a process above that ends meanwhile gives its place to another one
            why = self._refused(pid)
            if why != GONE:
                break
        return why

    def _refused(self, pid):
        st = _stat(pid) if isinstance(pid, int) and pid > 0 else None
        if not st:
            return "its process cannot be identified"
        if why := self._one(pid, st, True):
            return why
        top = self._top()
        for _ in range(ABOVE_MAX):
            leads, pid = st[3] == pid and st[4], st[1]
            if leads or pid <= 1 or pid in top or self._launches(pid):
                return ""
            if not (st := _stat(pid)):
                return GONE
            if why := self._one(pid, st, False):
                return f"it belongs to another program: {why}"
        return "the program that it belongs to cannot be identified"

    def _top(self):
        """The session's shell and all that is above it."""
        out, pid = set(), self.shell
        while pid > 0 and pid not in out:
            out.add(pid)
            pid = (_stat(pid) or ("", 0))[1]
        return out

    @staticmethod
    def _launches(pid):
        try:
            return _match(os.path.basename(os.readlink(f"/proc/{pid}/exe")).casefold(), LAUNCHERS)
        except OSError:
            return False

    def _one(self, pid, st, owner):
        """Why one process is refused. `owner`: of the window or a node in it; else a parent, of which less must be known."""
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                return "it is a program of another user"
            exe = os.readlink(f"/proc/{pid}/exe").removesuffix(" (deleted)")
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                words = _apart(f.read(8192).decode("utf-8", "replace").split("\0"), exe)
        except OSError:
            return "its executable cannot be identified"
        if what := _kind(exe):
            return f"it is {what}"
        name = os.path.basename(exe).casefold()
        if name in SANDBOX:                # it stands before the program, and does not tell which one
            return "it is in a sandbox and cannot be identified" if owner else ""
        if any(os.path.basename(w).split(".")[0] == "ccbridge" for w in words[:4]):
            return "it is ccbridge's own window"
        if _match(name, INTERPRETERS):
            script = _named(self._script(words))
            if what := next(filter(None, map(_kind, script)), ""):
                return f"it is {what}"
            if owner and not any(script):
                return "it runs in an interpreter and its script cannot be identified"
        try:
            if self._terminal(pid, st[5], owner):
                return "it is a terminal, or has one in it"
        except OSError:
            return "its open files cannot be read, so it may be a terminal"
        return ""

    @staticmethod
    def _script(words):
        """What an interpreter was told to run: the words that are no options, up to the script itself."""
        found = []
        for i, word in enumerate(words[1:12], 1):
            if word in ("-c", "-e", "--eval", "-p"):
                return []
            if word == "-m" and i + 1 < len(words):
                return [words[i + 1]]
            if word and not word.startswith("-"):
                found.append(word)
                if os.path.exists(word):
                    break
        return found

    def _terminal(self, pid, start, owner):
        when, answer = self.seen.get((pid, start, owner), (-99.0, False))
        if time.monotonic() - when < FRESH_S:
            return answer
        answer = self._masters(pid)
        for child in procs.descendants(pid) if owner and not answer else ():
            try:
                answer = answer or self._masters(child)
            except OSError:                # it ended, or belongs to another user: a sudo in a terminal has a parent
                continue
        self.seen = {k: v for k, v in self.seen.items() if time.monotonic() - v[0] < 60}
        self.seen[pid, start, owner] = time.monotonic(), answer
        return answer

    @staticmethod
    def _masters(pid):
        folder = f"/proc/{pid}/fd"
        for fd in os.listdir(folder):
            try:
                if os.readlink(f"{folder}/{fd}") in ("/dev/ptmx", "/dev/pts/ptmx"):
                    return True
            except FileNotFoundError:
                continue
        return False

    @staticmethod
    def browses(pid):
        """Whether a process below shows web pages: then one that tells nothing may have the keyboard."""
        for child in procs.descendants(pid):
            try:
                with open(f"/proc/{child}/cmdline", "rb") as f:
                    line = f.read(4096)
            except OSError:
                continue
            program = os.path.basename(line.split(b"\0")[0])
            # Chromium and Electron write their line again, as one word with spaces
            if b"--type=renderer" in line.replace(b"\0", b" ").split(b" ") or \
                    program.startswith((b"WebKitWeb", b"QtWebEngine")):
                return True
        return False


def _stat(pid):
    """(state, parent, group, session, terminal, start time) of a process, None when it is gone."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return (fields[0], *map(int, fields[1:5]), int(fields[19]))
    except (OSError, IndexError, ValueError):
        return None


def chooser_open(bus, pid):
    """Why nothing may be done in the windows of the file manager now, or "": it also shows the portal's file chooser, and
    which of its windows that is cannot be told, so all of them are left alone while one is open."""
    end, unsure = time.monotonic() + 1, "it cannot be told whether it shows the file chooser of the desktop portal"
    for name in CHOOSERS:
        try:
            if bus.one(end, DAEMON, DAEMON[0], "GetConnectionUnixProcessID", "(s)", name) != pid:
                continue
        except Fail as e:
            if e.kind != "gone":           # else nobody has that name
                return unsure
            continue
        try:
            tree = bus.one(end, (name, ASKING), DAEMON[0] + ".Introspectable", "Introspect", None)
        except Fail as e:
            if e.kind != "missing":        # else it never showed one
                return unsure
            continue
        if "<node name=" in tree:
            return "it shows the file chooser of the desktop portal, and which of its windows that is cannot be told"
    return ""


def keeps_secrets(why, *names):
    """Whether this reason of `refused`, or what a program calls itself, is that of a password manager or the keyring.
    Their texts are not told either."""
    return KEEPS in why or ASKS in why or any(_kind(name) in (KEEPS, ASKS) for name in names)


def by_title(title, kind="window"):
    """Why a window with this title is not touched, or "". A title can only refuse."""
    text = " ".join(title.casefold().split())
    if "ccbridge" in text:
        return "its title says that it is ccbridge's"
    if any(word in text for word in PASSWORD) or any(
            text.startswith(word) or kind == "dialog" and word in text for word in LOGIN):
        return "its title says that it asks for a password or a login"
    return ""


def secret_field(node):
    """Why this field may be one for a password, or "". Not every field tells it, as an entry of GTK4 that was only made
    invisible: it shows dots, and an empty one looks like every other field, so without a name it is refused."""
    if node.role == SECRET_ROLE or node.secret:
        return "it is a password field"
    if "editable" not in node.states:
        return ""
    if node.role in ("", "unknown") or node.untold:    # GTK4 tells its password field by the role's number alone
        return "it does not tell what it is, so it may be a password field"
    name = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", node.name).casefold())
    name = " ".join(name.replace("-", " ").replace("_", " ").split())
    if any(word in name for word in PASSWORD) or NAMED.search(name):
        return "its name says that it is a password field"
    if any(a.casefold().encode() == SHOW for a in node.actions):
        return "it is a password field"
    if node.text and not node.text.strip(MASKS):
        return "it shows dots like a password field"
    if node.role in ("text box", "entry", "text") and not node.text and not node.name:
        return "it is an empty field without a name, which cannot be told from a password field"
    return ""


def shortcut(held, key):
    """Why a combination is not sent, or "": the desktop itself takes it, wherever the focus is."""
    ctrl, alt, meta = 0xffe3 in held, 0xffe9 in held, 0xffeb in held or key == 0xffeb
    if meta or ctrl and alt or alt and (0xffbe <= key <= 0xffc9 or key in (0xff09, 0xff1b, 0x20, 0x60)) or key == 0xff61:
        return "this combination belongs to the desktop itself, not to the window; use window_do for windows"
    return ""
