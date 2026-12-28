"""An MCP client of a few lines, and an outside view of what belongs to a hidden session."""
import base64
import io
import json
import os
import pathlib
import select
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
INPUT_APP = pathlib.Path(__file__).with_name("input_app.py")
APP = pathlib.Path(__file__).with_name("form_app.py")
MARK = b"LABHAND_HIDDEN="
# what a server started from the user's desktop inherits; no value of it may be seen inside
DECOYS = {"DISPLAY": ":4242", "WAYLAND_DISPLAY": "decoy-wayland", "XAUTHORITY": "/decoy/xauthority",
          "SSH_AUTH_SOCK": "/decoy/ssh-agent", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/decoy/session-bus",
          "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/decoy/system-bus", "AT_SPI_BUS_ADDRESS": "unix:path=/decoy/a11y",
          "PIPEWIRE_REMOTE": "/decoy/pipewire", "PULSE_SERVER": "unix:/decoy/pulse",
          "GNOME_KEYRING_CONTROL": "/decoy/keyring", "GPG_AGENT_INFO": "/decoy/gpg", "SESSION_MANAGER": "decoy-manager",
          "XDG_SESSION_ID": "decoy-id", "MY_API_TOKEN": "decoy-token"}


def until(test, seconds=30, step=0.05):
    end = time.monotonic() + seconds
    while not (value := test()) and time.monotonic() < end:
        time.sleep(step)
    return value


def start_time(pid):
    """Start time of a living process, None for one that is gone or only waits to be collected."""
    try:
        fields = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return None if fields[0] in "ZX" else int(fields[19])
    except OSError:
        return None


def family(pid):
    """{pid: start time} of a process and all below it."""
    parents = {}
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            fields = pathlib.Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
            parents.setdefault(int(fields[1]), []).append(int(p))
        except OSError:
            pass
    out, todo = {}, [pid]
    while todo:
        p = todo.pop()
        out[p] = start_time(p)
        todo += parents.get(p, [])
    return {p: s for p, s in out.items() if s}


def marked(base):
    """Processes that carry the mark of any session below `base` (the runtime folder of a test)."""
    out = []
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            env = pathlib.Path(f"/proc/{p}/environ").read_bytes()
        except OSError:
            continue
        if MARK in env and os.fsencode(str(base)) in env:
            out.append(int(p))
    return out


class Server:
    """One labhand-desktop server as a client starts it; `root` is the tree whose code runs."""

    def __init__(self, runtime, *options, root=ROOT, **env):
        self.runtime = pathlib.Path(runtime)
        self.folder = self.runtime / "labhand-desktop"
        environ = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/"), "PYTHONDONTWRITEBYTECODE": "1",
                   "PYTHONPATH": os.environ.get("PYTHONPATH", ""), **DECOYS, "LABHAND_REAL_BLOCKED": "1",
                   "XDG_RUNTIME_DIR": str(runtime), **env}
        self.p = subprocess.Popen([sys.executable, "-m", "labhand.desktop", *options], cwd=root, env=environ,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.n, self.buffer = 0, b""
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "test", "version": "0"}})
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def write(self, message):
        self.p.stdin.write(json.dumps(message).encode() + b"\n")
        self.p.stdin.flush()

    def post(self, method, params):
        self.n += 1
        self.write({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        return self.n

    def request(self, method, params, seconds=120):
        return self.reply(self.post(method, params), f"{method} {params}", seconds)

    def reply(self, n, what, seconds=120):
        end = time.monotonic() + seconds
        while True:
            while b"\n" not in self.buffer:
                left = end - time.monotonic()
                assert left > 0 and select.select([self.p.stdout], [], [], left)[0], f"no answer to {what}"
                data = os.read(self.p.stdout.fileno(), 65536)
                assert data, "the server closed its output"
                self.buffer += data
            line, self.buffer = self.buffer.split(b"\n", 1)
            message = json.loads(line)
            if message.get("id") in (n if isinstance(n, tuple) else (n,)):
                assert "result" in message, message
                self.last = message["id"]  # which one it was, where any of several is waited for
                return message["result"]

    def call(self, tool, **arguments):
        return self.answer(self.post("tools/call", {"name": tool, "arguments": arguments}))

    def answer(self, n):
        """The answer to the tool call that was posted as `n`."""
        answer = json.loads(self.reply(n, f"tool call {n}")["content"][0]["text"])
        assert isinstance(answer["ok"], bool) and answer["status"] in ("confirmed", "unverified", "refused"), answer
        assert isinstance(answer["reason"], str) and (answer["ok"] or answer["reason"]), answer
        return answer

    def picture(self, **arguments):
        """(the JSON of ui_screenshot, its picture as the client gets it)."""
        from PIL import Image
        content = self.reply(self.post("tools/call", {"name": "ui_screenshot", "arguments": arguments}),
                             "ui_screenshot")["content"]
        answer = json.loads(content[0]["text"])
        assert answer["ok"] and [c["type"] for c in content] == ["text", "image"], answer
        assert content[1]["mimeType"] == "image/png" and "image" not in answer
        image = Image.open(io.BytesIO(base64.b64decode(content[1]["data"]))).convert("RGB")
        assert image.size == (answer["width"], answer["height"])
        return answer, image

    def open_input(self, state, title, windows=1):
        """Open the program that records every input; returns its process id and the id of its first window."""
        r = self.call("app_open", argv=["/usr/bin/python3", str(INPUT_APP), str(state), title, str(windows)], wait_s=60)
        assert r["status"] == "confirmed", r
        pid = r["pid"]
        assert until(lambda: len(self.windows(pid)) == windows, 20)
        return pid, self.windows(pid)[0]["id"]

    def windows(self, pid=None):
        return [w for w in self.call("desktop_status")["windows"] if pid in (None, w["pid"])]

    def window(self, name):
        return next((w for w in self.windows() if w["id"] == name), None)

    def open_form(self, state, title="form"):
        """Open the test program; `state` is the file in which it writes what it received."""
        r = self.call("app_open", argv=["/usr/bin/python3", str(APP), str(state), title], wait_s=60)
        assert r["status"] == "confirmed" and r["windows"][0]["title"] == title, r
        return r["windows"][0]["pid"]

    def ref(self, role, name, app=""):
        nodes = self.call("ui_find", role=role, name=name, app=str(app))["nodes"]
        assert nodes, f"no {role} {name!r}"
        return nodes[0]["ref"]

    def sessions(self):
        return sorted(os.listdir(self.folder)) if self.folder.exists() else []

    def close(self):
        self.p.stdin.close()
        self.p.wait(60)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        ours = family(self.p.pid)
        if self.p.poll() is None:
            self.close()
        self.p.stdout.close()
        until(lambda: not [p for p, start in ours.items() if start_time(p) == start], 40)


def received(state):
    try:
        return json.loads(pathlib.Path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
