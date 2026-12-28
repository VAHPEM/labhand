"""The server's side of the real screen: the tools of a Session, asked of the helper beside the user's own session.

Only with the options --real or --real-only. It starts no session and no program, writes no picture and keeps no log.
"""
import json
import os

from . import real_target
from .answers import No, result
from .lines import Gone, Lines, Slow
from .session import ASK_S, BARE, HERE, SYSTEM_PYTHON, Session, answered

# the tools of the narrow server for a caller in a box: none starts a program, none takes the name of a file
ONLY = ("desktop_status", "ui_tree", "ui_find", "ui_act", "ui_set_text", "ui_screenshot", "ui_click", "ui_drag",
        "ui_scroll", "ui_key", "ui_type", "window_do")
IDLE_LOW, IDLE_HIGH = 1, 3600


def _none(what):
    @answered
    def refuse(self, *args, **kw):
        raise No(what)
    return refuse


class Real(Session):
    """The user's own session. `find_target` tells where it is; only tests give another one."""

    def __init__(self, find_target):
        super().__init__()
        self.find_target = find_target

    def _start_helper(self):
        target = self.find_target()
        n, prefix = self.helpers, ""
        while n >= 0:
            prefix, n = chr(97 + n % 26) + prefix, n // 26 - 1
        self.helpers += 1
        env = {**BARE, "HOME": target.home, "XDG_RUNTIME_DIR": target.runtime_dir,
               **{k: v for k, v in os.environ.items() if k == real_target.BLOCK}}
        helper = Lines([SYSTEM_PYTHON, HERE + "/real_helper.py", target.told(), "r" + prefix], env)
        try:
            event = helper.wait_event(("ready", "refused"), 30)
        except (Gone, Slow) as e:
            helper.close(0)
            raise No(f"the helper did not start ({type(e).__name__}); it needs {SYSTEM_PYTHON} with gi") from None
        if event["event"] == "refused":
            helper.close(1)
            raise No(f"the guard refused: {event['reason']}")
        self.helper = helper

    def _ask(self, op, seconds=ASK_S, **fields):
        if self.helper and self.helper.p.poll() is not None:
            self.helper.close(0)           # it ended with the session of the user, or was ended
            self.helper = None
        if not self.helper:
            self._start_helper()
        try:
            answer = self.helper.ask({"op": op, "seconds": seconds, **fields}, seconds + 5)
        except (Gone, Slow) as e:
            self.helper.close(0)           # the shell lets go of everything with the helper's connection
            self.helper = None
            why = "did not answer in time" if isinstance(e, Slow) else "ended"
            return result(False, "unverified", f"the helper of the real screen {why}; refs from before are stale")
        answer.pop("n", None)
        return answer

    @answered
    def status(self):
        return self._ask("real_status")

    def close(self):
        helper, self.helper = self.helper, None
        if helper:
            helper.close(3)

    start = _none("the user's own session is there already: nothing is started")
    stop = _none("the user's own session is never ended by a tool")
    open = _none("no program is started on the real screen: use the hidden one")
    read = _none("ui_read is not offered on the real screen: use ui_tree or ui_screenshot")
    record_start = record_stop = _none("the real screen is not recorded")
    look = _none("a workflow runs on the hidden screen only")

    def cancelled(self, call):
        pass


def seconds(text):
    """The value of --real-idle."""
    value = float(text)
    if not IDLE_LOW <= value <= IDLE_HIGH:
        raise ValueError(text)
    return value


def users(idle_s):
    """The real screen of the user who runs the server."""
    return Real(lambda: real_target.users_own(idle_s))

