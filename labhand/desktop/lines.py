"""One child process that is spoken to in JSON lines, with a time limit on every exchange."""
import json
import os
import select
import subprocess
import time


class Gone(Exception):
    """The child has ended or closed its pipe."""


class Slow(Exception):
    """No answer in time."""


class Lines:
    def __init__(self, argv, env):
        self.p = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd="/", start_new_session=True)
        self.out, self.into = self.p.stdin.fileno(), self.p.stdout.fileno()
        os.set_blocking(self.out, False)
        os.set_blocking(self.into, False)
        self.buffer, self.n, self.event, self.state = b"", 0, None, None

    def send(self, message, end):
        data = json.dumps(message).encode() + b"\n"
        while data:
            left = end - time.monotonic()
            if left <= 0 or not select.select([], [self.out], [], left)[1]:
                raise Slow()
            try:
                data = data[os.write(self.out, data):]
            except BlockingIOError:
                pass
            except OSError as e:
                self.drain()
                raise Gone(str(e)) from None

    def read(self, end):
        """The next message. An `event` is also kept in self.event, the `state` it tells in self.state."""
        while b"\n" not in self.buffer:
            left = max(0, end - time.monotonic())
            if not select.select([self.into], [], [], left)[0]:
                raise Slow()
            data = os.read(self.into, 65536)
            if not data:
                raise Gone("it closed its output")
            self.buffer += data
        line, self.buffer = self.buffer.split(b"\n", 1)
        message = json.loads(line)
        if "event" in message:
            self.event = message
            self.state = message.get("state", self.state)
        return message

    def drain(self):
        """Read what is there already, without waiting: the last word of a child that ended."""
        try:
            while True:
                self.read(0)
        except (Gone, Slow, OSError, ValueError):
            pass

    def ask(self, message, seconds):
        """Send a request and return its answer; answers to requests given up earlier are skipped."""
        end = time.monotonic() + seconds
        self.n += 1
        self.send({**message, "n": self.n}, end)
        while True:
            answer = self.read(end)
            if answer.get("n") == self.n:
                return answer
            if answer.get("event") == "ended":
                raise Gone(answer.get("reason", ""))

    def wait_event(self, names, seconds):
        end = time.monotonic() + seconds
        while True:
            message = self.read(end)
            if message.get("event") in names:
                return message

    def close(self, seconds):
        """Close its input and wait for its end; True when it ended by itself in time."""
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(seconds)
            return True
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
            return False
        finally:
            self.drain()
            self.p.stdout.close()
