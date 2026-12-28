"""Plays the user in a test session: a second client with a pointer and a keyboard of its own, and a clipboard.

Requests and answers are JSON lines. Every answer tells when the input was sent, on the clock that all processes share.
"""
import json
import os
import pathlib
import sys
import time

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[2] / "labhand" / "desktop")]

from atspi import connect  # noqa: E402
from gi.repository import GLib  # noqa: E402

import engine  # noqa: E402


class Hand(engine.Engine):
    contents = {}

    def _transfer(self, *signal):
        self.offer = self.contents.get(signal[5].unpack()[0], "").encode()
        super()._transfer(*signal)

    def do(self, q):
        at = time.monotonic()
        if q["do"] == "key":
            self._event("key", q["key"], True)
            time.sleep(q.get("hold", 0.03))
            self._event("key", q["key"], False)
        elif q["do"] == "keys":
            with self.holding(q["held"]), self.holding([q["key"]]):
                pass
        elif q["do"] == "nudge":
            self._send("NotifyPointerMotionRelative", "(dd)", float(q.get("dx", 2)), float(q.get("dy", 1)))
        elif q["do"] == "copy":
            self.contents = q["contents"]
            if not self.clipboard:
                self._send("EnableClipboard", "(a{sv})", {})
                self.clipboard = True
            self._send("SetSelection", "(a{sv})", {"mime-types": GLib.Variant("as", list(self.contents))})
            self._pump(0.3, lambda: False)
        elif q["do"] == "clipboard":
            return {"text": self.read("text/plain;charset=utf-8"), "html": self.read("text/html")}
        return {"at": at}

    def read(self, mime):
        try:
            answer, fds = self.con.call_with_unix_fd_list_sync(
                engine.RD, self.session, engine.RD + ".Session", "SelectionRead", GLib.Variant("(s)", (mime,)), None, 0,
                2000, None, None)
        except GLib.Error:
            return None
        fd, out, end = fds.get(answer.unpack()[0]), b"", time.monotonic() + 2
        os.set_blocking(fd, False)
        while time.monotonic() < end:
            GLib.MainContext.default().iteration(False)
            try:
                if not (data := os.read(fd, 65536)):
                    break
                out += data
            except BlockingIOError:
                time.sleep(0.002)
        os.close(fd)
        return out.decode()


def main():
    hand = Hand(connect(os.environ["DBUS_SESSION_BUS_ADDRESS"]), 1280, 800)
    hand.open()
    loop = GLib.MainLoop()

    def line(*_):
        text = sys.stdin.readline()
        if not text:
            loop.quit()
            return False
        q = json.loads(text)
        print(json.dumps({"n": q["n"], **hand.do(q)}), flush=True)
        return True
    GLib.unix_fd_add_full(0, 0, GLib.IOCondition.IN | GLib.IOCondition.HUP, line)
    print(json.dumps({"event": "ready"}), flush=True)
    loop.run()


main()
