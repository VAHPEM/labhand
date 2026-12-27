"""Without GNOME: what the server publishes, and that bad arguments, a short machine and broken parts are answers."""
import asyncio
import json
import os
import subprocess
import sys
import time

import pytest

pytest.importorskip("mcp")

from client import ROOT, until  # noqa: E402
from labhand.desktop import guard, limits, server, session  # noqa: E402
from labhand.desktop.lines import Gone, Lines, Slow  # noqa: E402

TOOLS = {"desktop_start": {"screen", "width", "height"}, "desktop_stop": {"screen"}, "desktop_status": set(),
         "app_open": {"argv", "wait_s", "screen"}, "ui_tree": {"app", "max_nodes", "screen"},
         "ui_find": {"role", "name", "app", "screen"}, "ui_act": {"ref", "action", "screen"},
         "ui_set_text": {"ref", "text", "mode", "screen"}, "ui_screenshot": {"ref", "window", "max_side", "screen"},
         "ui_read": {"ref", "window", "lang", "find", "screen"},
         "record_start": {"window", "max_seconds", "fps", "save_to", "screen"}, "record_stop": {"screen"},
         "ui_click": {"ref", "x", "y", "button", "count", "modifiers", "screen"},
         "ui_drag": {"x1", "y1", "x2", "y2", "screen"}, "ui_scroll": {"ref", "x", "y", "down", "right", "screen"},
         "ui_key": {"keys", "screen"}, "ui_type": {"text", "screen"},
         "window_do": {"window", "action", "x", "y", "width", "height", "screen"},
         "workflow_save": {"path", "title", "params", "overwrite"},
         "workflow_run": {"path", "params", "from_step", "dry_run"}}
READS = ("desktop_status", "ui_tree", "ui_find", "ui_screenshot", "ui_read")
NEEDED = {"app_open": {"argv": ["true"]}, "ui_find": {"role": "button"}, "ui_act": {"ref": "a1"},
          "ui_set_text": {"ref": "a1", "text": "x"}, "ui_click": {"x": 1, "y": 1},
          "ui_drag": {"x1": 1, "y1": 1, "x2": 9, "y2": 9}, "ui_scroll": {"x": 1, "y": 1, "down": 1},
          "ui_key": {"keys": "a"}, "ui_type": {"text": "x"}, "window_do": {"window": "w1", "action": "focus"},
          "workflow_save": {"path": "/x.json", "title": "x"}, "workflow_run": {"path": "/x.json"}}


def call(tool, **arguments):
    out = asyncio.run(server.mcp.call_tool(tool, arguments))
    content = getattr(out, "content", out)
    content = content[0] if isinstance(content, tuple) else content
    return json.loads(content[0].text)


def refused(answer, word):
    assert answer["ok"] is False and answer["status"] == "refused" and word in answer["reason"], answer


@pytest.fixture(autouse=True)
def nothing_starts(monkeypatch):
    monkeypatch.setattr(server, "session", session.Session())

    def no(*_a, **_k):
        raise AssertionError("a process was started")
    monkeypatch.setattr(session, "Lines", no)


@pytest.mark.parametrize("takes_meta", [True, False])
def test_the_tools_their_hints_and_provenance(monkeypatch, takes_meta):
    if not takes_meta:                                 # an SDK before 1.17: list_tools adds the keys
        monkeypatch.setattr(server, "_TAKES", {})
    tools = {t.name: t.model_dump(by_alias=True, mode="json") for t in asyncio.run(server.mcp.list_tools())}
    assert server.mcp.name == "labhand-desktop"
    assert {n: set(t["inputSchema"].get("properties", {})) for n, t in tools.items()} == TOOLS
    for name, t in tools.items():
        reads = name in READS
        hints = t["annotations"]
        assert (hints["readOnlyHint"], hints["destructiveHint"]) == (reads, not reads), name
        assert isinstance(hints["idempotentHint"], bool) and isinstance(hints["openWorldHint"], bool)
        assert t["_meta"]["io.mast/channel"] == "untrusted"
        assert t["_meta"]["io.mast/consequential"] is (
            name not in READS and not name.startswith("desktop_")), name


@pytest.mark.parametrize("tool", [t for t, a in TOOLS.items() if "screen" in a])
def test_the_real_screen_is_refused(tool):
    refused(call(tool, screen="real", **NEEDED.get(tool, {})), "refused: the real screen is not built yet")
    refused(call(tool, screen="other", **NEEDED.get(tool, {})), "screen")


@pytest.mark.parametrize("tool", [t for t in TOOLS if not t.startswith(("desktop_", "workflow_"))])
def test_without_a_session_every_tool_says_so(tool):
    refused(call(tool, **NEEDED.get(tool, {})), "desktop_start")


def test_status_and_stop_without_a_session():
    assert call("desktop_status")["running"] is False and call("desktop_stop")["ok"]


@pytest.mark.parametrize("tool, arguments", [
    ("desktop_start", {"width": 10}), ("desktop_start", {"height": 10**9}), ("desktop_start", {"width": "wide"}),
    ("app_open", {}), ("app_open", {"argv": []}), ("app_open", {"argv": [""]}), ("app_open", {"argv": "ls -l"}),
    ("app_open", {"argv": ["a\0b"]}), ("app_open", {"argv": ["true"], "wait_s": -1}),
    ("app_open", {"argv": ["true"], "wait_s": 10**6}), ("ui_tree", {"max_nodes": 0}), ("ui_tree", {"depth": 3}),
    ("ui_tree", {"app": "x" * 2000}), ("ui_find", {}), ("ui_act", {}), ("ui_act", {"ref": "a1", "action": None}),
    ("ui_set_text", {"ref": "a1"}), ("ui_set_text", {"ref": "a1", "text": "x", "mode": "append"}),
    ("ui_read", {"ref": "a1", "window": "w1"}), ("ui_read", {"lang": "../eng"}), ("ui_read", {"lang": ""}),
    ("ui_read", {"lang": "eng -c x=y"}), ("ui_read", {"find": "  "}), ("record_start", {"fps": 0}),
    ("record_start", {"max_seconds": 901}), ("record_start", {"max_seconds": 900, "fps": 11}),
    ("record_start", {"save_to": "a\0b"}), ("ui_set_text", {"ref": "a1", "text": "\ud800"}), ("ui_set_text", {"ref": "a1", "text": "x" * 20001})])
def test_bad_arguments_are_answers(tool, arguments):
    r = call(tool, **arguments)
    refused(r, "")
    assert r["reason"] and "desktop_start" not in r["reason"], r


@pytest.mark.parametrize("name, value, word", [
    ("MIN_MEMORY_MB", "16000000", "memory is short"), ("MIN_PROCESSES", "4000000", "processes are short"),
    ("MIN_MEMORY_MB", "much", "LABHAND_DESKTOP_MIN_MEMORY_MB"), ("IDLE_MINUTES", "0", "LABHAND_DESKTOP_IDLE_MINUTES")])
def test_a_short_machine_or_a_bad_setting_refuses_the_start(monkeypatch, name, value, word):
    monkeypatch.setenv("LABHAND_DESKTOP_" + name, value)
    refused(call("desktop_start"), word)


def test_limits_of_control_groups_count(monkeypatch, tmp_path):
    for file, value in (("memory.max", 300 * 2**20), ("memory.current", 100 * 2**20), ("pids.max", 50),
                        ("pids.current", 20)):
        (tmp_path / file).write_text(f"{value}\n")
    monkeypatch.setattr(limits, "_groups", lambda: [str(tmp_path)])
    assert limits.free_memory_mb() == 200 and limits.free_processes() == 30
    (tmp_path / "memory.max").write_text("max\n")
    assert limits.free_memory_mb() != 200


def test_a_busy_session_answers(monkeypatch):
    monkeypatch.setattr(session, "BUSY_S", 0.1)
    s = session.Session()
    with s.lock:
        refused(s.tree(), "another call")


def child(code):
    return Lines([sys.executable, "-c", "import sys, time, json\n" + code], {})


def test_a_silent_a_dead_and_a_deaf_child_end_the_wait():
    silent = child("time.sleep(900)")
    began = time.monotonic()
    with pytest.raises(Slow):
        silent.ask({"op": "x"}, 0.3)
    with pytest.raises(Slow):                          # it does not read either: more than a pipe holds
        silent.ask({"op": "x" * 10**6}, 0.3)
    assert time.monotonic() - began < 5 and silent.close(0.1) is False
    dead = child("sys.exit(1)")
    dead.p.wait(10)
    with pytest.raises(Gone):
        dead.ask({"op": "x"}, 5)
    dead.close(1)


def test_a_late_answer_is_not_taken_for_the_next_one():
    slow = child("for line in sys.stdin:\n q = json.loads(line); time.sleep(q['s']); "
                 "print(json.dumps({'n': q['n'], 's': q['s']}), flush=True)")
    with pytest.raises(Slow):
        slow.ask({"s": 0.5}, 0.1)
    assert slow.ask({"s": 0}, 10)["s"] == 0 and slow.close(5)


@pytest.mark.parametrize("code, word", [("print(json.dumps({'event': 'ended', 'reason': 'no bus'}))", "no bus"),
                                        ("", "did not start")])
def test_a_start_that_fails_is_an_answer(monkeypatch, short, code, word):
    """The watcher says why, or dies without a word."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(short))
    monkeypatch.setattr(session.os, "access", lambda *_: True)
    monkeypatch.setattr(session, "Lines", lambda *_: child(code))
    s = session.Session()
    r = s.start()
    assert not r["ok"] and word in r["reason"] and s.watcher is None


def test_the_leaving_server_cleans_up_after_a_watcher_that_is_just_dying(short):
    """Its death does not show at once: here it is seen alive for a moment after the server let go."""
    root = guard.root_folder({"XDG_RUNTIME_DIR": str(short)})
    state = guard.new_state(root + "/s-abcd1234")
    s = session.Session()
    s.watcher = child(f"print(json.dumps({{'event': 'folder', 'state': {state!r}}}), flush=True)\n"
                      f"import os; os.mkdir({state['base']!r}, 0o700); sys.stdin.read(); time.sleep(0.5)")
    assert until(lambda: os.listdir(root), 10)
    s.close()
    assert os.listdir(root) == []


def test_the_server_needs_nothing_of_the_lab():
    """It imports none of the lab's modules, so it reads none of their settings."""
    code = ("import sys, labhand.desktop.server; print([m for m in sys.modules if m.startswith('labhand.') "
            "and not m.startswith(('labhand.desktop', 'labhand._result'))])")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "[]", out.stderr
