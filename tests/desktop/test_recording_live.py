"""record_start and record_stop in a real hidden session. The videos are decoded by a program of the test's own."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from client import Server, family, marked, received, start_time, until
from labhand.desktop import recording
from labhand.desktop import videos as files
from test_reading_live import Drawing

# prints {"frames", "seconds", "colours": [[r, g, b] of one point in each frame]}
DECODE = """import json, sys, gi
gi.require_version("Gst", "1.0")
from gi.repository import Gst
Gst.init(None)
path, x, y = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
p = Gst.parse_launch("filesrc name=f ! matroskademux ! vp9dec ! videoconvert ! video/x-raw,format=RGBx ! "
                     "appsink name=s sync=false")
p.get_by_name("f").set_property("location", path)
p.set_state(Gst.State.PLAYING)
out, last = [], 0
while s := p.get_by_name("s").emit("try-pull-sample", 20 * Gst.SECOND):
    b, w = s.get_buffer(), s.get_caps().get_structure(0).get_value("width")
    out.append(list(b.extract_dup((y * w + x) * 4, 3)))
    last = b.pts + b.duration
ok = p.get_by_name("s").get_property("eos")
p.set_state(Gst.State.NULL)
print(json.dumps({"frames": len(out), "seconds": last / Gst.SECOND, "colours": out, "whole": ok}))
"""


def decoded(path, x=0, y=0):
    r = subprocess.run(["/usr/bin/python3", "-c", DECODE, str(path), str(x), str(y)], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def videos(s):
    """What lies in the sessions' video folders."""
    return sorted(p.name for p in s.folder.glob("*/video/*"))


def recorders(s):
    out = []
    for p in family(s.p.pid):
        try:
            with open(f"/proc/{p}/cmdline", "rb") as f:
                out += [p] if b"recorder.py" in f.read() else []
        except OSError:
            pass
    return out


def casts(s):
    """How many streams of a screen cast the session's PipeWire has."""
    r = s.call("app_open", argv=["/bin/sh", "-c", "pw-dump | grep -c '\"media.class\": \"Stream/Output/Video\"'; exit 3"],
               wait_s=10)
    assert r["exit"] == 3, r
    return int(r["output"].split()[0])


HELPERS = 1                                # the helper keeps one from its first input on, for the pointer


def nothing_runs(s):
    assert until(lambda: not recorders(s), 10)
    assert not [n for n in videos(s) if n.endswith(".part")]
    assert until(lambda: casts(s) == HELPERS, 5)
    assert "recording" not in s.call("desktop_status")


@pytest.fixture(scope="module")
def blinking(shared, tmp_path_factory):
    d = Drawing(shared, tmp_path_factory.mktemp("blink"))
    d.draw([{"text": "Recorded", "x": 30, "y": 30, "size": 28}], blink=0.5)
    assert shared.call("window_do", window=d.id, action="move", x=200, y=100)["ok"]
    assert shared.call("ui_click", x=300, y=300)["ok"] and casts(shared) == HELPERS
    return d


CHECK = """import json, os, sys
sys.path.insert(0, sys.argv[1])
import recorder
from gi.repository import Gst
Gst.init(None)
r = object.__new__(recorder.Recorder)
r.folder, r.part, r.path = sys.argv[2], sys.argv[2] + "/a.webm.part", sys.argv[2] + "/a.webm"
r.order, r.size, r.count, r.ended = {"cap": 10**9, "save_to": sys.argv[3]}, (320, 240), int(sys.argv[4]), "record_stop"
p = Gst.parse_launch(f"videotestsrc num-buffers=30 ! vp9enc deadline=1 cpu-used=8 ! webmmux ! filesink location={r.part}")
p.set_state(Gst.State.PLAYING)
p.get_bus().timed_pop_filtered(60 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
p.set_state(Gst.State.NULL)
if sys.argv[5] == "cut":
    os.truncate(r.part, 60)
recorder.COUNT_S = 0 if sys.argv[5] == "slow" else 60
try:
    print(json.dumps(r.finish()))
except recorder.No as e:
    print(json.dumps({"ok": False, "reason": str(e)}))
"""


@pytest.mark.parametrize("written, how, status, says", [
    (30, "", "confirmed", ""), (30, "slow", "unverified", "was ended after"), (31, "", "unverified", "has 30 frames"),
    (30, "cut", None, "")])
def test_only_a_file_that_was_read_back_whole_is_confirmed(_gi, tmp_path, written, how, status, says):
    (tmp_path / "in").mkdir()
    target = tmp_path / "out.webm"
    here, there = os.pipe()                            # the input stays open: somebody waits
    r = subprocess.run(["/usr/bin/python3", "-B", "-c", CHECK, os.path.dirname(recording.__file__), str(tmp_path / "in"),
                        str(target), str(written), how], capture_output=True, text=True, timeout=120, stdin=here)
    os.close(here)
    os.close(there)
    assert r.returncode == 0, r.stderr
    r = json.loads(r.stdout)
    assert r.get("status") == status and says in r["reason"], r
    if status:                                         # one with another number of frames is not handed out
        assert r["ok"] == (written == 30) and os.path.exists(r["file"]) and target.exists() == r["ok"]
    else:
        assert not r["ok"] and not target.exists() and not (tmp_path / "in/a.webm").exists()


@pytest.mark.parametrize("save_to", [True, False])
def test_older_videos_make_room_only_for_one_that_stays(_gi, tmp_path, save_to):
    """The new video fits under the limit alone, with the older one it does not."""
    (tmp_path / "in").mkdir()
    old, target = tmp_path / "in/old.webm", tmp_path / "out.webm"
    check = CHECK.replace("\ntry:", """
size = os.path.getsize(r.part)
open(r.folder + "/old.webm", "wb").write(bytes(size))
os.utime(r.folder + "/old.webm", (1, 1))
r.order["cap"] = size * 3 // 2
try:""")
    here, there = os.pipe()
    r = subprocess.run(["/usr/bin/python3", "-B", "-c", check, os.path.dirname(recording.__file__), str(tmp_path / "in"),
                        str(target) if save_to else "", "30", ""], capture_output=True, text=True, timeout=120, stdin=here)
    os.close(here)
    os.close(there)
    assert r.returncode == 0, r.stderr
    r = json.loads(r.stdout)
    assert r["status"] == "confirmed" and os.path.getsize(r["file"]) == r["bytes"], r
    assert old.exists() == target.exists() == save_to and r.get("removed") == (None if save_to else ["old.webm"])
    assert os.listdir(tmp_path / "in") == (["old.webm"] if save_to else ["a.webm"])


def test_a_target_that_came_to_lead_into_the_videos_folder_is_not_used(tmp_path):
    """The start saw another folder there; a link was changed while the recording ran."""
    (tmp_path / "in").mkdir()
    (tmp_path / "in/a.webm.part").write_text("video")
    (tmp_path / "way").symlink_to(tmp_path / "in")
    with pytest.raises(files.NoPlace, match="folder of the hidden sessions"):
        files.hand_out(str(tmp_path / "in/a.webm.part"), str(tmp_path / "way/mine.webm"))
    assert os.listdir(tmp_path / "in") == ["a.webm.part"]


@pytest.mark.parametrize("how", ["dies", "hangs"])
def test_a_recorder_that_never_tells_of_its_file_leaves_none(tmp_path, monkeypatch, how):
    monkeypatch.setattr(recording, "START_S", 1.5)
    other = tmp_path / "20260101-000000-1.webm.part"
    other.write_text("of another recorder")
    made = tmp_path / "made"
    code = ("import os, sys, time; sys.path.insert(0, sys.argv[1]); import videos; "
            "open(os.path.join(sys.argv[2], videos.new_name(os.getpid()) + videos.PART), 'w').close(); "
            "open(sys.argv[2] + '/made', 'w').close(); time.sleep(60 if sys.argv[3] == 'hangs' else 0)")
    tape = recording.Recording([sys.executable, "-c", code, os.path.dirname(recording.__file__), str(tmp_path), how],
                               dict(os.environ), None, "", str(tmp_path))
    assert until(made.exists, 20)
    assert len(list(tmp_path.glob("*.part"))) == 2
    event = tape.begin()
    assert event["event"] == "refused" and ("Slow" if how == "hangs" else "Gone") in event["reason"], event
    assert tape.lines.p.poll() is not None and list(tmp_path.glob("*.part")) == [other]


def ended_by_itself(s):
    assert until(lambda: s.call("desktop_status").get("recording") == "ended", 40, 0.2)
    return s.call("record_stop")


def cpu(pid):
    with open(f"/proc/{pid}/stat") as f:
        return sum(map(int, f.read().rsplit(")", 1)[1].split()[11:13])) / os.sysconf("SC_CLK_TCK")


@pytest.mark.parametrize("whole_screen", [True, False])
def test_the_frames_of_the_file_show_what_changed(blinking, whole_screen):
    s, d = blinking.s, blinking
    x, y, w, h = d.frame()
    r = s.call("record_start", fps=10, window="" if whole_screen else d.id)
    assert r["status"] == "confirmed" and r["ends_after_seconds"] == 120, r
    began, [pid] = time.monotonic(), recorders(s)
    assert casts(s) == HELPERS + 1
    again = s.call("record_start")
    assert again["status"] == "refused" and "already" in again["reason"]
    drawn = received(d.state)["frames"]
    assert until(lambda: received(d.state)["frames"] >= drawn + 12, 20)
    used, lasted = cpu(pid), time.monotonic() - began
    r = s.call("record_stop")
    assert r["ok"] and r["status"] == "confirmed" and r["ended"] == "record_stop", r
    assert os.stat(r["file"]).st_size == r["bytes"] and os.stat(r["file"]).st_mode & 0o777 == 0o600
    assert os.stat(os.path.dirname(r["file"])).st_mode & 0o777 == 0o700
    px, py = (x + w - 60, y + h - 60) if whole_screen else (w - 60, h - 60)
    seen = decoded(r["file"], px, py)
    assert seen["whole"] and seen["frames"] == r["frames"] and abs(seen["seconds"] - r["seconds"]) < 0.25
    assert abs(r["seconds"] - lasted) < 2 and abs(r["frames"] - 10 * r["seconds"]) <= 0.3 * r["frames"]
    kinds = ["red" if c[0] > 150 and c[2] < 90 else "blue" if c[2] > 150 and c[0] < 90 else "?" for c in seen["colours"]]
    changes = sum(a != b for a, b in zip(kinds, kinds[1:]))
    assert set(kinds) == {"red", "blue"} and changes >= 8, kinds
    print(f"whole screen {whole_screen}: {r['seconds']} s, {r['frames']} frames, {used / lasted:.0%} of one CPU, "
          f"{r['bytes'] / r['seconds'] * 60 / 1e6:.2f} MB a minute")
    nothing_runs(s)


def test_an_encoder_that_falls_behind_loses_no_picture_that_was_written(blinking):
    """The recorder gets a small part of one processor, so that pictures wait: each keeps its own time."""
    s, one = blinking.s, min(os.sched_getaffinity(0))
    others = [subprocess.Popen(["/bin/sh", "-c", "while :; do :; done"], preexec_fn=lambda: os.sched_setaffinity(0, {one}))
              for _ in range(2)]
    try:
        assert s.call("record_start", fps=30, max_seconds=4)["ok"]
        [pid] = recorders(s)
        for thread in os.listdir(f"/proc/{pid}/task"):
            os.sched_setaffinity(int(thread), {one})
        assert until(lambda: s.call("window_do", window=blinking.id, action="move", x=int(time.time() * 50) % 300, y=90)
                     and s.call("desktop_status")["recording"] == "ended", 60)
    finally:
        for p in others:
            p.kill()
            p.wait()
    r = s.call("record_stop")
    assert r["status"] == "confirmed" and r["ended"] == "the time limit", r
    assert s.call("window_do", window=blinking.id, action="move", x=200, y=100)["ok"]
    assert r["frames"] < 110, "the encoder was not behind: this test showed nothing"


def test_the_time_limit_ends_it_and_the_result_waits(blinking):
    s = blinking.s
    assert s.call("record_start", max_seconds=2, fps=5)["ok"]
    r = ended_by_itself(s)
    assert r["status"] == "confirmed" and r["ended"] == "the time limit" and 1.5 <= r["seconds"] <= 2.2, r
    assert decoded(r["file"])["frames"] == r["frames"]
    assert s.call("record_stop")["file"] == r["file"]              # asked for once more
    nothing_runs(s)


def test_a_closed_window_ends_it_and_the_video_is_whole(blinking, tmp_path):
    s, other = blinking.s, Drawing(blinking.s, tmp_path, "closing")
    other.draw([{"text": "Soon gone", "x": 30, "y": 30, "size": 28}], blink=0.3)
    assert s.call("record_start", window=other.id)["ok"]
    drawn = received(other.state)["frames"]
    assert until(lambda: received(other.state)["frames"] > drawn + 3, 10)
    assert s.call("window_do", window=other.id, action="close")["ok"]
    r = ended_by_itself(s)
    assert r["status"] == "confirmed" and r["ended"] == "the window was closed", r
    assert decoded(r["file"])["frames"] == r["frames"] > 0
    nothing_runs(s)


@pytest.mark.parametrize("wait", [0, 0.2, None])
def test_a_cancelled_start_leaves_no_recording(blinking, wait):
    """Cancelled at once, while the recorder starts, and once it is recording."""
    s = blinking.s
    before = videos(s)
    n = s.post("tools/call", {"name": "record_start", "arguments": {}})
    if wait is None:
        assert until(lambda: [v for v in videos(s) if v.endswith(".part")], 20, 0.005)
    elif wait:
        assert until(lambda: recorders(s), 20, 0.005)
    s.write({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": n}})
    assert until(lambda: not recorders(s) and "recording" not in s.call("desktop_status"), 30)
    assert videos(s) == before
    nothing_runs(s)
    assert s.call("record_start", max_seconds=1)["ok"] and s.call("record_stop")["ok"]     # and a new one can start


def test_a_killed_recorder_leaves_no_file_and_says_so(blinking):
    s = blinking.s
    before = videos(s)
    assert s.call("record_start")["ok"]
    os.kill(recorders(s)[0], signal.SIGKILL)
    r = s.call("record_stop")
    assert not r["ok"] and r["status"] == "unverified" and "no video was kept" in r["reason"], r
    assert videos(s) == before
    nothing_runs(s)


def test_a_recorder_killed_while_it_starts_leaves_no_file(blinking):
    s, met = blinking.s, 0
    before = videos(s)
    for _ in range(6):
        n = s.post("tools/call", {"name": "record_start", "arguments": {}})
        assert until(lambda: [v for v in videos(s) if v.endswith(".part")], 30, 0.002)
        for pid in recorders(s):
            os.kill(pid, signal.SIGKILL)
        met += not s.answer(n)["ok"]
        s.call("record_stop")
        assert videos(s) == before
        if met:
            break
    assert met, "it was recording already each time: this test showed nothing"
    nothing_runs(s)


def test_a_window_without_a_picture_or_an_unknown_one_is_refused(blinking):
    s = blinking.s
    assert "no window" in s.call("record_start", window="w999")["reason"]
    assert s.call("window_do", window=blinking.id, action="minimize")["ok"]
    r = s.call("record_start", window=blinking.id)
    assert r["status"] == "refused" and "minimized" in r["reason"]
    assert s.call("window_do", window=blinking.id, action="focus")["ok"]
    nothing_runs(s)


def test_the_target_is_new_and_nothing_is_overwritten(blinking, tmp_path):
    s, old = blinking.s, tmp_path / "old.webm"
    old.write_text("mine")
    (tmp_path / "link.webm").symlink_to(tmp_path / "nowhere")
    for path, says in ((old, "exists already"), (tmp_path / "link.webm", "exists already"), ("a.webm", "full path"),
                       (tmp_path / "a.txt", "ends with .webm"), (tmp_path / "none/a.webm", "no file can be made")):
        r = s.call("record_start", save_to=str(path))
        assert r["status"] == "refused" and says in r["reason"], r
    before = videos(s)
    new = tmp_path / "new.webm"
    assert s.call("record_start", save_to=str(new))["ok"] and not new.exists()
    r = s.call("record_stop")
    assert r["status"] == "confirmed" and r["file"] == str(new) and decoded(new)["frames"] == r["frames"]
    assert videos(s) == before and sorted(os.listdir(tmp_path)) == ["link.webm", "new.webm", "old.webm"]
    [inside] = s.folder.glob("*/video")                # there it would get past the size limit, and go with the session
    (tmp_path / "way").symlink_to(inside)
    for path in (inside, inside.parent, inside.parent.parent, tmp_path / "way", inside / "../video"):
        r = s.call("record_start", save_to=f"{path}/mine.webm")
        assert r["status"] == "refused" and "folder of the hidden sessions" in r["reason"], r
    (tmp_path / "way").unlink()
    assert videos(s) == before
    late = tmp_path / "late.webm"
    assert s.call("record_start", save_to=str(late))["ok"]
    late.write_text("somebody else's")                 # it appears while the recording runs
    r = s.call("record_stop")
    assert not r["ok"] and "exists by now" in r["reason"] and decoded(r["file"])["frames"] == r["frames"]
    assert late.read_text() == "somebody else's" and old.read_text() == "mine"


def test_size_and_age_are_limited(_gnome, short, tmp_path):
    with Server(short, LABHAND_DESKTOP_VIDEO_MB="0.1", LABHAND_DESKTOP_VIDEO_MINUTES="0.2") as s:
        s.call("desktop_start")
        d = Drawing(s, tmp_path)
        d.draw([{"text": str(i), "x": 5 + 45 * (i % 14), "y": 5 + 40 * (i // 14), "size": 20} for i in range(150)],
               blink=0.1)
        s.call("record_start", fps=30, max_seconds=60)
        for i in range(400):                           # much changes, until the file is too large
            if s.call("desktop_status")["recording"] == "ended":
                break
            s.call("window_do", window=d.id, action="move", x=20 + 37 * i % 400, y=40 + 23 * i % 200)
        r = s.call("record_stop")
        assert r["ended"] == "the size limit" and r["status"] == "confirmed", r
        assert videos(s) == [os.path.basename(r["file"])]
        assert until(lambda: videos(s) == [], 60, 0.2)                     # older than twelve seconds
        assert "no recording" in s.call("record_stop")["reason"]
        for ask in ("record_stop", "record_start"):    # one that nobody asked for until it was too old
            assert s.call("record_start", max_seconds=1)["ok"]
            assert until(lambda: s.call("desktop_status").get("recording") == "ended", 40, 0.2)
            assert until(lambda: videos(s) == [], 60, 0.2)
            r = s.call(ask)
            r = r.get("previous", r)
            assert not r["ok"] and r["status"] == "unverified" and "is gone" in r["reason"] and "file" not in r, r
        assert s.call("record_stop")["ok"]
        kept = tmp_path / "kept.webm"
        assert s.call("record_start", max_seconds=1, save_to=str(kept))["ok"]
        assert until(lambda: s.call("desktop_status").get("recording") == "ended", 40, 0.2)
        kept.unlink()                                  # the caller took it away before the session ends
        r = s.call("desktop_stop")["recording"]
        assert not r["ok"] and "no longer at save_to" in r["reason"] and "file" not in r, r


@pytest.mark.parametrize("how", ["stop", "kill", "input"])
def test_the_end_of_the_session_or_the_server_ends_it(_gnome, short, tmp_path, how):
    with Server(short) as s:
        s.call("desktop_start")
        kept = tmp_path / "kept.webm"
        assert s.call("record_start", max_seconds=1)["ok"]
        inside = ended_by_itself(s)["file"]
        assert s.call("record_start", save_to=str(kept))["ok"]
        seen = family(s.p.pid)
        [recorder] = recorders(s)
        if how == "stop":
            del seen[s.p.pid]
            r = s.call("desktop_stop")
            assert r["ok"] and r["recording"]["status"] == "confirmed" and r["recording"]["file"] == str(kept), r
            assert decoded(kept)["frames"] == r["recording"]["frames"]
        elif how == "kill":
            s.p.kill()
            s.p.wait(20)
        else:
            s.close()
        assert until(lambda: not [p for p, start in seen.items() if start_time(p) == start], 40)
        assert start_time(recorder) is None and not marked(short) and not os.path.exists(inside) and not s.sessions()
        assert kept.exists() == (how == "stop") and len(os.listdir(tmp_path)) == (how == "stop")
