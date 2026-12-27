"""Records the hidden screen or one of its windows. A process of its own inside the session, run by the system's Python.

Started as a script with the session's state and the order (both JSON) as arguments and the session's environment, which
it checks before it connects. Lines on standard output: {"event": "refused", "reason"} | {"event": "recording", ...} and
later {"event": "done", ...}. A line `stop` on standard input finishes the video. The end of that input means that nobody
waits for it any more: the unfinished file is removed.

The shell tells a picture only when something changes. So the newest picture is written again at every tick of our own
clock, and the video is as long as the recording was.
"""
import contextlib
import json
import os
import re
import select
import sys
import time

import gi
import guard
import picture
import procs
import videos
from atspi import Bus, connect
from place import Screen

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

START_S, FINISH_S, COUNT_S = 8, 15, 60
WAITING = 4                                # pictures that may wait for the encoder; more are left out
# VP9 took less CPU than VP8 for the same pictures, and a sixth of the size where everything changes
ENCODER = ("vp9enc deadline=1 cpu-used=8 threads=2 row-mt=true end-usage=cq cq-level=28 target-bitrate=2500000 "
           "keyframe-max-dist={}")


class No(Exception):
    pass


def say(event, **fields):
    with contextlib.suppress(OSError):
        print(json.dumps({"event": event, **fields}), flush=True)


class Recorder:
    def __init__(self, state, order):
        guard.check(state, os.environ)
        self.state, self.order = state, order
        self.ended, self.asked, self.count, self.size = None, b"", 0, (0, 0)
        self.con = connect(state["bus"])
        end, daemon = time.monotonic() + 5, "org.freedesktop.DBus"
        self.bus = Bus(self.con)
        pid = self.bus.one(end, (daemon, "/org/freedesktop/DBus"), daemon, "GetConnectionUnixProcessID", "(s)",
                           "org.gnome.Shell")
        st = procs.stat_of(pid)
        if pid != state["shell_pid"] or not st or st[2] != state["shell_start"]:
            raise guard.Refused("the shell on this bus is not the one we started")
        self.folder = videos.folder(state["base"])
        with contextlib.suppress(FileExistsError):
            os.mkdir(self.folder, 0o700)
        guard.private_folder(self.folder)
        self.path = os.path.join(self.folder, videos.new_name(os.getpid()))
        self.part = self.path + videos.PART

    # --- what ends it

    def _window(self):
        """The cast id of the window that was asked for, None for the whole screen."""
        name = self.order["window"]
        if not name:
            return None
        window = Screen(self.bus, self.state["width"], self.state["height"]).window(name, time.monotonic() + 5)
        if not window or window["kind"] == "popup":
            raise No(f"no window {name!r}; desktop_status lists them")
        if window["minimized"]:
            raise No("the window is minimized, so it has no picture: window_do(window, 'focus') first")
        return window["cast"]

    def _listen(self, *_):
        """Standard input: a line `stop`, or its end."""
        data = os.read(0, 100)
        self.asked += data
        if not data:
            self.ended = "nobody waits"
        elif b"stop" in self.asked:
            self.ended = self.ended or "record_stop"
        return bool(data)

    def _left(self):
        """Whether the server let go. Looked at once more before anything is handed out."""
        while select.select([0], [], [], 0)[0]:
            if not os.read(0, 100):
                return True
        return False

    # --- the video

    def record(self):
        cast_id = self._window()
        os.close(os.open(self.part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        end = time.monotonic() + START_S
        with picture.cast(self.con, cast_id, end, pointer=True, closed=self._closed) as node:
            source = Gst.parse_launch(f"pipewiresrc path={node} always-copy=true ! video/x-raw ! "
                                      "appsink name=sink max-buffers=1 drop=true sync=false")
            try:
                source.set_state(Gst.State.PLAYING)
                sink, last = source.get_by_name("sink"), None
                while not last and not self.ended and time.monotonic() < end:
                    GLib.MainContext.default().iteration(False)
                    last = sink.emit("try-pull-sample", Gst.SECOND // 50)
                if not last:
                    raise No(f"the screen cast gave no picture{': ' + self.ended if self.ended else ''}")
                self._write(source, sink, last)
            finally:
                source.set_state(Gst.State.NULL)

    def _closed(self):
        self.ended = self.ended or ("the window was closed" if self.order["window"] else "the shell ended the cast")

    def _write(self, source, sink, last):
        fps, seconds = self.order["fps"], self.order["seconds"]
        have = last.get_caps().get_structure(0)
        self.size = have.get_value("width"), have.get_value("height")
        # A window's cast is as large as the screen, the window at its top left on black, so it may change its size.
        # Should the cast change its own, it is fitted in: a WebM file has one size.
        out = Gst.parse_launch(
            "appsrc name=src format=time ! videoconvert ! videoscale add-borders=true ! video/x-raw,format=I420,"
            f"width={self.size[0]},height={self.size[1]},pixel-aspect-ratio=1/1 ! {ENCODER.format(10 * fps)} ! "
            "webmmux writing-app=labhand ! filesink name=file")
        out.get_by_name("file").set_property("location", self.part)
        src, loop = out.get_by_name("src"), GLib.MainLoop()
        began, number, looked = time.monotonic(), -1, 0

        def tick():
            nonlocal last, number, looked
            now = time.monotonic()
            for pipe in (source, out):
                if m := pipe.get_bus().pop_filtered(Gst.MessageType.ERROR):
                    self.ended = self.ended or f"an error: {m.parse_error()[0].message}"
            if now - began >= seconds:
                self.ended = self.ended or "the time limit"
            if now - looked > 0.5:
                looked = now
                if os.path.getsize(self.part) > self.order["cap"]:
                    self.ended = self.ended or "the size limit"
            last = sink.emit("try-pull-sample", 0) or last
            at = int((now - began) * fps)
            if at > number and at < seconds * fps and src.get_property("current-level-buffers") < WAITING:
                number = at
                self._push(src, last, at, fps)
            if self.ended:
                loop.quit()
            return not self.ended
        try:
            if out.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise No("GStreamer did not start the encoder")
            tick()
            say("recording", width=self.size[0], height=self.size[1])
            GLib.timeout_add(max(5, 250 // fps), tick)
            GLib.unix_fd_add_full(0, 0, GLib.IOCondition.IN | GLib.IOCondition.HUP, self._listen)
            if not self.ended:
                loop.run()
            src.emit("end-of-stream")
            m = out.get_bus().timed_pop_filtered(FINISH_S * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            if not m or m.type != Gst.MessageType.EOS:
                why = m.parse_error()[0].message if m else "the encoder did not finish in time"
                raise No(f"the video could not be finished: {why}")
        finally:
            out.set_state(Gst.State.NULL)

    def _push(self, src, sample, at, fps):
        # The pixels are shared, only the times are new. Its copy() is the same buffer once more in Python, and a new time
        # would go to those that still wait for the encoder too.
        old = sample.get_buffer()
        buffer = old.copy_region(Gst.BufferCopyFlags.FLAGS | Gst.BufferCopyFlags.META | Gst.BufferCopyFlags.MEMORY, 0,
                                 old.get_size())
        buffer.pts, buffer.dts = at * Gst.SECOND // fps, Gst.CLOCK_TIME_NONE
        buffer.duration = Gst.SECOND // fps
        # PyGObject knows fractions only with a package that may be missing, so the rate goes in as text
        caps = re.sub(r"framerate=\(fraction\)\d+/\d+", f"framerate=(fraction){fps}/1", sample.get_caps().to_string())
        src.emit("push-sample", Gst.Sample.new(buffer, Gst.Caps.from_string(caps), None, None))
        self.count += 1

    def check(self):
        """(frames, seconds, whether that is all) of the finished file: it is opened and every frame is decoded, as far as
        the time allows. A large picture that changes everywhere takes long."""
        pipe = Gst.parse_launch("filesrc name=file ! matroskademux ! vp9dec ! fakesink name=sink sync=false")
        pipe.get_by_name("file").set_property("location", self.part)
        try:
            pipe.set_state(Gst.State.PLAYING)
            m = pipe.get_bus().timed_pop_filtered(COUNT_S * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            if m and m.type != Gst.MessageType.EOS:
                raise No(f"the file cannot be read back: {m.parse_error()[0].message}")
            known, length = pipe.query_duration(Gst.Format.TIME)
            return (pipe.get_by_name("sink").get_property("stats").get_value("rendered"),
                    round(length / Gst.SECOND, 2) if known else None, bool(m))
        finally:
            pipe.set_state(Gst.State.NULL)

    def finish(self):
        """Read the file back, and hand it out or give it its name in the session's folder."""
        frames, seconds, all_ = self.check()
        if self._left():
            raise No("nobody waits")
        size = os.path.getsize(self.part)
        out = {"file": self.path, "seconds": seconds, "frames": frames, "bytes": size, "width": self.size[0],
               "height": self.size[1], "ended": self.ended, "ok": True, "status": "confirmed", "reason": ""}
        if not all_:
            out.update(status="unverified", frames=self.count, reason=f"reading it back was ended after {COUNT_S} s and "
                       f"{frames} of the {self.count} frames that were written")
        elif frames != self.count or seconds is None:
            out.update(ok=False, status="unverified", reason=f"{self.count} pictures were written, and the file has "
                       f"{frames} frames and tells {seconds} seconds")
        elif self.ended.startswith("an error"):
            out.update(status="unverified", reason=f"it ended early by {self.ended}")
        if out["ok"] and (target := self.order["save_to"]):
            try:
                videos.hand_out(self.part, target)
                with contextlib.suppress(OSError):
                    os.unlink(self.part)
                return {**out, "file": target}         # it takes no room in the folder: the older videos stay
            except videos.NoPlace as e:
                out.update(ok=False, status="unverified", reason="; ".join(filter(None, [
                    out["reason"], f"{e}. The video is kept: `file` is in the session's folder and goes with it"])))
        if gone := videos.make_room(self.folder, size, self.order["cap"]):
            out["removed"] = gone
        os.rename(self.part, self.path)
        return out


def main():
    os.umask(0o077)
    os.nice(10)
    recorder, begun = None, False
    try:
        Gst.init(None)
        recorder = Recorder(json.loads(sys.argv[1]), json.loads(sys.argv[2]))
        recorder.record()
        begun = True
        if recorder.ended != "nobody waits":
            say("done", **recorder.finish())
    except Exception as e:  # noqa: BLE001 - whatever it is, the server is told and no half file stays
        why = str(e) if isinstance(e, (No, guard.Refused, picture.NoPicture)) else f"{type(e).__name__}: {e}"
        begun = begun or bool(recorder and recorder.count)
        say("done" if begun else "refused", ok=False, status="unverified" if begun else "refused",
            reason=why + ("; no video was kept" if begun else ""))
    finally:
        if recorder:
            with contextlib.suppress(OSError):
                os.unlink(recorder.part)


if __name__ == "__main__":
    main()
