"""A picture of the hidden screen or of one of its windows, over Mutter's ScreenCast interface. Runs in the helper.

One cast per picture: it is opened, gives its frame and is closed, so no picture is old and nothing keeps running.
Everything stays in memory. GStreamer connects to the PipeWire socket of the runtime folder, which the guard compared.
"""
import base64
import contextlib
import time

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

SC = "org.gnome.Mutter.ScreenCast"
STILL_S, MOVING_S, CALL_MS = 0.06, 1.0, 3000


class NoPicture(Exception):
    pass


def _pull(sink, seconds):
    return sink.emit("try-pull-sample", int(max(0, seconds) * Gst.SECOND))


def _run(pipe, end, work):
    try:
        if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise NoPicture("GStreamer did not start")
        return work(pipe.get_by_name("sink"), end)
    finally:
        pipe.set_state(Gst.State.NULL)


def _newest(sink, end):
    """The last frame once no newer one came for a moment, so that a window that is being drawn is complete."""
    frame = _pull(sink, min(5, end - time.monotonic()))
    if not frame:
        raise NoPicture("the screen cast gave no frame")
    until = min(end, time.monotonic() + MOVING_S)
    while time.monotonic() < until and (newer := _pull(sink, STILL_S)):
        frame = newer
    return frame


@contextlib.contextmanager
def cast(con, window, end, pointer=False, closed=None):
    """The PipeWire node of a cast of the screen or of a window (its cast id), open as long as the block runs.
    `closed` is called when the shell ends it: the window is gone."""
    def call(path, interface, method, signature=None, *values):
        body = GLib.Variant(signature, values) if signature else None
        out = con.call_sync(SC, path, interface, method, body, None, 0, CALL_MS, None)
        return out.unpack() if out else ()

    session = call("/org/gnome/Mutter/ScreenCast", SC, "CreateSession", "(a{sv})", {})[0]
    watches = []
    try:
        if closed:
            watches.append(con.signal_subscribe(None, SC + ".Session", "Closed", session, None, 0, lambda *a: closed()))
        how = {"cursor-mode": GLib.Variant("u", int(pointer))}     # in a picture it would cover what it points at
        if window:
            how["window-id"] = GLib.Variant("t", int(window))
            stream = call(session, SC + ".Session", "RecordWindow", "(a{sv})", how)[0]
        else:
            stream = call(session, SC + ".Session", "RecordMonitor", "(sa{sv})", "", how)[0]
        nodes, context = [], GLib.MainContext.default()
        watches.append(con.signal_subscribe(None, SC + ".Stream", "PipeWireStreamAdded", stream, None, 0,
                                            lambda *a: nodes.append(a[5].unpack()[0])))
        call(session, SC + ".Session", "Start")
        until = min(end, time.monotonic() + 5)
        while not nodes:
            if time.monotonic() > until:
                raise NoPicture("the screen cast did not start")
            if not context.iteration(False):
                time.sleep(0.002)
        yield nodes[0]
    finally:
        for watch in watches:
            con.signal_unsubscribe(watch)
        with contextlib.suppress(GLib.Error):
            call(session, SC + ".Session", "Stop")


def _frame(con, window, end):
    with cast(con, window, end) as node:
        pipe = Gst.parse_launch(f"pipewiresrc path={node} ! videoconvert ! video/x-raw,format=RGB ! "
                                "appsink name=sink max-buffers=1 drop=true sync=false")
        return _run(pipe, end, _newest)


def _made(frame, crop, size, how, end):
    """The part `crop` (x, y, width, height) of a frame in the wanted size, written by the element `how`."""
    have = frame.get_caps().get_structure(0)
    right = have.get_value("width") - crop[0] - crop[2]
    bottom = have.get_value("height") - crop[1] - crop[3]
    pipe = Gst.parse_launch(f"appsrc name=src format=time ! videocrop left={crop[0]} top={crop[1]} right={right} "
                            f"bottom={bottom} ! videoscale method=lanczos ! video/x-raw,width={size[0]},"
                            f"height={size[1]},pixel-aspect-ratio=1/1 ! {how} ! appsink name=sink "
                            "sync=false")
    pipe.get_by_name("src").set_property("caps", frame.get_caps())

    def work(sink, end):
        pipe.get_by_name("src").emit("push-buffer", frame.get_buffer())
        pipe.get_by_name("src").emit("end-of-stream")
        out = _pull(sink, min(5, end - time.monotonic()))
        if not out:
            raise NoPicture("the picture could not be made")
        buffer = out.get_buffer()
        return buffer.extract_dup(0, buffer.get_size())
    return _run(pipe, end, work)


def _part(frame, crop):
    """(the part `crop` as far as the frame has it, the frame's width and height)."""
    have = frame.get_caps().get_structure(0)
    width, height = have.get_value("width"), have.get_value("height")
    x, y = min(max(0, crop[0]), width - 1), min(max(0, crop[1]), height - 1)
    w, h = min(crop[2], width - x), min(crop[3], height - y)
    if w < 1 or h < 1:
        raise NoPicture("there is nothing of it on the screen")
    return (x, y, w, h), (width, height)


def take(con, crop, window, max_side, end):
    """{data, width, height, scale}: the screen's part `crop`, or of a whole window (its cast id) the part `crop`."""
    Gst.init(None)
    frame = _frame(con, window, end)
    (x, y, w, h), (width, height) = _part(frame, crop)
    scale = min(1.0, max_side / max(w, h))
    size = max(1, round(w * scale)), max(1, round(h * scale))
    data = _made(frame, (x, y, w, h), size, "pngenc snapshot=true", end)
    return {"image": base64.b64encode(data).decode(), "width": size[0], "height": size[1], "scale": round(scale, 5),
            "crop": [x, y, w, h], "cast": [width, height]}


def grey(con, crop, window, enlarge, pixels, end):
    """(the part `crop` in grey, one byte to a pixel; the same enlarged, unless that has more than `pixels`), each as
    (bytes, (width, height)); and the part itself."""
    Gst.init(None)
    frame, out = _frame(con, window, end), []
    crop, _ = _part(frame, crop)
    for factor in (1, enlarge if crop[2] * crop[3] * enlarge ** 2 <= pixels else 1):
        width, height = crop[2] * factor, crop[3] * factor
        data = _made(frame, crop, (width, height), "videoconvert ! video/x-raw,format=GRAY8", end)
        if (line := len(data) // height) != width:     # GStreamer fills each row up to four bytes
            data = b"".join(data[y * line:y * line + width] for y in range(height))
        out.append((data, (width, height)))
    return (*out, crop)


def screen(con, end):
    """(the bytes of a picture of the screen, three to a pixel; the bytes of a line)."""
    Gst.init(None)
    frame = _frame(con, None, end)
    buffer = frame.get_buffer()
    data = buffer.extract_dup(0, buffer.get_size())
    return data, len(data) // frame.get_caps().get_structure(0).get_value("height")


def differs(before, after, left, top, right, bottom):
    """Whether two pictures of the screen are different in this part."""
    (a, line), (b, _) = before, after
    left, top, right, bottom = max(0, left), max(0, top), min(line // 3, right), min(len(a) // line, bottom)
    parts = (slice(r * line + 3 * left, r * line + 3 * right) for r in range(top, bottom))
    return left < right and any(a[part] != b[part] for part in parts)


def lit(before, after, x, y, narrow=False):
    """The box (x, y, width, height) around a point that looks different in the second picture, grown until nothing
    differs beside it, so that a change elsewhere does not count; None when nothing changed at the point.
    `narrow`: first up and down at the point alone, then sideways in this height only."""
    box = [x - 3, y - 3, x + 4, y + 4]
    if not differs(before, after, *box):
        return None
    todo = [(1, 3), (0, 2)] if narrow else [range(4)]
    while todo:
        grown = False
        for side in todo[0]:
            strip = list(box)              # two pixels wide: one row that did not change is not the end
            strip[side ^ 2] = box[side]
            strip[side] += -2 if side < 2 else 2
            while differs(before, after, *strip):
                box[side] += -1 if side < 2 else 1
                strip[side] += -1 if side < 2 else 1
                strip[side ^ 2] += -1 if side < 2 else 1
                grown = True
        if not grown:
            todo = todo[1:]
    for side in range(4):                  # back over what did not change
        strip = list(box)
        strip[side ^ 2] = box[side] + (1 if side < 2 else -1)
        while box[side % 2] < box[side % 2 + 2] and not differs(before, after, *strip):
            box[side] += 1 if side < 2 else -1
            strip[side] += 1 if side < 2 else -1
            strip[side ^ 2] += 1 if side < 2 else -1
    return box[0], box[1], box[2] - box[0], box[3] - box[1]
