# -*- coding: utf-8 -*-
"""<run>/graph.json (read by the ccbridge run board; beacon writes no HTML page) and hostile ledger text in it.
Selectors: `-k graph_json` (part 1), `-k graph_xss` (part 2)."""
import json
import os
import subprocess
import sys

import pytest

from beacon import board

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOP_KEYS = {"schema", "title", "dir", "generated", "integrity", "paused", "next", "nodes", "questions", "gate",
            "hard", "stops", "decisions", "events"}
NODE_KEYS = {"id", "kind", "parent", "title", "status", "source", "priority", "rationale", "reason", "assumption",
             "candidate", "remaining", "near", "blocked_by", "ev", "ev_unique", "evidence"}


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _env(L):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BEACON_", "ANTHROPIC_"))}
    env.update(PYTHONPATH=ROOT, BEACON_RUN=L.dir)
    return env


# ---------------------------------------------------------------- part 1: graph.json

def test_graph_json_written_with_the_schema_keys(make_run):
    L = make_run()
    L.add_node("P1", "ключ — derived from the build timestamp ✓")
    jpath = board.write_board(L)
    assert board.graph_json_path(L) == jpath == os.path.join(L.dir, "graph.json") and os.path.isfile(jpath)
    raw = _read(jpath)
    g = json.loads(raw)
    assert g["schema"] == "beacon.graph/1"
    assert set(g) == TOP_KEYS
    assert all(set(n) == NODE_KEYS for n in g["nodes"])
    assert set(g["integrity"]) == {"ok", "why"}
    assert set(g["gate"]) == {"stops", "forced", "stall", "idle", "lighthouse_calls", "last_decision"}
    assert "ключ — derived from the build timestamp ✓" in raw     # UTF-8, not \\u-escaped
    assert not [f for f in os.listdir(L.dir) if f.endswith(".tmp")]
    assert not os.path.exists(os.path.join(L.dir, "graph.html"))


def test_graph_json_is_written_atomically_in_the_same_dir(make_run, monkeypatch):
    L = make_run()
    seen = []
    real = os.replace

    def spy(src, dst):
        seen.append((src, dst))
        assert os.path.dirname(src) == os.path.dirname(dst) and os.path.isfile(src)
        return real(src, dst)
    monkeypatch.setattr(board.os, "replace", spy)
    board.write_board(L)
    assert [os.path.basename(d) for _, d in seen] == ["graph.json"]


def test_graph_json_failed_write_leaves_no_temp_file(make_run):
    L = make_run()
    os.mkdir(board.graph_json_path(L))          # os.replace onto a directory fails
    with pytest.raises(OSError):
        board.write_board(L)
    assert os.path.isdir(board.graph_json_path(L))
    assert not [f for f in os.listdir(L.dir) if f.endswith(".tmp")]   # no temp file left behind
    board.refresh_if_open(L)                    # the hooks' path: never raises


def test_graph_json_unwritable_dir_does_not_raise_from_hooks_path(make_run):
    L = make_run()
    board.write_board(L)
    os.chmod(L.dir, 0o500)
    try:
        board.refresh_if_open(L)                # the write fails: still silent
    finally:
        os.chmod(L.dir, 0o700)


def test_graph_json_rewritten_by_the_hooks(make_run):
    L = make_run(k_stall=99, k_idle=99)
    board.write_board(L)
    L.add_node("P1", "added after the page was written")
    subprocess.run([sys.executable, "-m", "beacon.hooks", "post-tool-use"], env=_env(L), timeout=60,
                   input=json.dumps({"tool_name": "mcp__beacon__add_node", "tool_response": "ok"}), text=True)
    g = json.loads(_read(board.graph_json_path(L)))
    assert any(n["title"] == "added after the page was written" for n in g["nodes"])


def test_graph_json_written_by_the_graph_command(make_run):
    L = make_run()
    r = subprocess.run([sys.executable, "-m", "beacon", "graph", "--run", L.dir, "--no-open"], env=_env(L),
                       timeout=60, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    assert json.loads(_read(board.graph_json_path(L)))["schema"] == "beacon.graph/1"
    assert r.stdout.strip() == "graph: " + board.graph_json_path(L)


# ---------------------------------------------------------------- part 2: hostile text in graph.json

PAYLOADS = ["</script><img src=x onerror=alert(1)>", "<!--", '" onmouseover="x', " ", " ", "&amp;</SCRIPT>"]
HOSTILE = "pre " + " | ".join(PAYLOADS) + " post"


def _hostile_run(make_run):
    L = make_run(k_stall=99, k_idle=99)
    s = L.add_node("P1", "title " + HOSTILE, rationale="why " + HOSTILE)
    L.start(s)
    eid, _ = L.attach_evidence(s, "summary " + HOSTILE, ref="ref " + HOSTILE, content="c")
    L.propose_done("P1", "cand " + HOSTILE, [eid])
    L.ask("need_info", "question " + HOSTILE, node_id=s)
    with open(os.path.join(L.dir, "outputs.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": 1, "session": "s", "text": "said " + HOSTILE}) + "\n")
    with open(os.path.join(L.dir, "decisions.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": 2, "session": "s", "action": "block", "why": "w",
                             "reason": "reply " + HOSTILE}) + "\n")
    return L


def test_graph_xss_graph_json_carries_the_original_strings(make_run):
    """graph.json is plain JSON: hostile text round-trips exactly; escaping is the reader's (the run board's) job."""
    L = _hostile_run(make_run)
    d = json.loads(_read(board.write_board(L)))
    n = next(x for x in d["nodes"] if x["id"] == "P1.S1")
    p1 = next(x for x in d["nodes"] if x["id"] == "P1")
    assert n["title"] == "title " + HOSTILE and n["rationale"] == "why " + HOSTILE
    assert n["evidence"][0]["summary"] == "summary " + HOSTILE and n["evidence"][0]["ref"] == "ref " + HOSTILE
    assert p1["candidate"] == "cand " + HOSTILE
    assert d["questions"][0]["question"] == "question " + HOSTILE
    assert d["stops"][0]["said"] == "said " + HOSTILE and d["stops"][0]["reply"] == "reply " + HOSTILE


# ---------------------------------------------------------------- part 4: evidence content and decision events

HOSTILE = ('</script><img src=x onerror=alert(1)> <!-- " onmouseover="x     & \'q\' \\ '
           'ключ ✓ \x00 \n\t end')


def test_graph_json_evidence_entries_carry_kind_ts_content_truncated(make_run):
    L = make_run()
    a = L.add_node("P1", "try the key schedule")
    L.attach_evidence(a, "strings output", content="line one\nline two", kind="file")
    L.attach_evidence(a, "summary only, no content")
    board.write_board(L)
    g = json.loads(_read(board.graph_json_path(L)))
    ev = next(n for n in g["nodes"] if n["id"] == a)["evidence"]
    assert [e["summary"] for e in ev] == ["strings output", "summary only, no content"]   # oldest first
    first, second = ev
    assert set(first) >= {"id", "summary", "ref", "dup", "kind", "ts", "content", "truncated"}
    assert first["kind"] == "file" and first["content"] == "line one\nline two" and first["truncated"] is False
    assert isinstance(first["ts"], float) and abs(first["ts"] - L.events()[-2]["ts"]) < 1e-6
    assert second["kind"] == "output" and second["content"] == "" and second["truncated"] is False


def test_graph_json_evidence_content_capped_at_4000(make_run, monkeypatch):
    L = make_run()
    a = L.add_node("P1", "big output")
    big = "x" * 5000
    L.attach_evidence(a, "a big dump", content=big)
    # the ledger keeps an excerpt (head + tail); store the whole text to pin board's own cap
    L.db.execute("UPDATE evidence SET excerpt=? WHERE node_id=?", (big, a))
    L.db.commit()
    e = board.board_data(L)["nodes"][-1]["evidence"][0]
    assert len(e["content"]) == 4000 and e["truncated"] is True
    L.db.execute("UPDATE evidence SET excerpt=? WHERE node_id=?", ("y" * 2000, a))
    L.db.commit()
    e = board.board_data(L)["nodes"][-1]["evidence"][0]
    assert len(e["content"]) == 2000 and e["truncated"] is False     # the longest text the ledger keeps whole


def test_graph_json_evidence_hostile_content_round_trips(make_run):
    L = make_run()
    a = L.add_node("P1", "hostile sample")
    L.attach_evidence(a, "strings of the sample", content=HOSTILE)
    board.write_board(L)
    g = json.loads(_read(board.graph_json_path(L)))
    e = next(n for n in g["nodes"] if n["id"] == a)["evidence"][0]
    assert e["content"] == HOSTILE


def test_graph_json_evidence_events_list_the_decisions(make_run):
    L = make_run()
    a = L.add_node("P1", "approach one")
    L.start(a)
    eid, _ = L.attach_evidence(a, "it worked", content="out")
    L.set_status(a, "done", evidence_ids=[eid])
    L.propose_done("P1", "FLAG{x}", evidence_ids=[eid])
    L.verify("P1", False, "wrong flag " + HOSTILE, actor="orchestrator")
    L.add_node("P2", "look at the TLS callback", actor="human")
    q = L.ask("need_info", "which build?", node_id="P2")
    L.answer(q if isinstance(q, int) else q["qid"], "the arm64 one")
    L.reopen("P1", "check the second stage", actor="human")
    L.set_config("hard_forced", 50)
    board.write_board(L)
    g = json.loads(_read(board.graph_json_path(L)))
    ev = g["events"]
    assert all(set(e) == {"ts", "actor", "op", "node", "verdict", "why"} for e in ev)
    assert all(isinstance(e["ts"], float) for e in ev)
    assert [e["ts"] for e in ev] == sorted(e["ts"] for e in ev)            # newest last
    assert {e["actor"] for e in ev} <= {"worker", "orchestrator", "human", "beacon"}
    ops = [e["op"] for e in ev]
    for want in ("status", "propose_done", "verify", "add_node", "answer", "reopen", "config"):
        assert want in ops, want
    assert "evidence" not in ops and "start" not in ops and "ask" not in ops
    by = {e["op"]: e for e in ev}
    assert by["status"] == {**by["status"], "actor": "worker", "node": a, "verdict": "done"}
    assert by["propose_done"]["why"] == "FLAG{x}" and by["propose_done"]["node"] == "P1"
    v = by["verify"]
    assert (v["actor"], v["node"], v["verdict"]) == ("orchestrator", "P1", "rejected")
    assert v["why"] == "wrong flag " + HOSTILE                               # round-trips exactly
    assert by["add_node"]["actor"] == "human" and by["add_node"]["why"] == "look at the TLS callback"
    assert by["answer"]["node"] == "P2" and by["answer"]["why"] == "the arm64 one"
    assert by["reopen"]["node"] == "P1" and by["reopen"]["why"] == "check the second stage"
    assert by["config"]["verdict"] == "hard_forced=50" and by["config"]["node"] is None
    # a worker's own add_node is not a decision (only the human's / orchestrator's leads are)
    assert sum(1 for e in ev if e["op"] == "add_node") == 1


def test_graph_json_evidence_events_capped_newest_kept(make_run, monkeypatch):
    monkeypatch.setattr(board, "EVENTS_MAX", 5)
    L = make_run()
    for i in range(8):
        L.set_config("hard_forced", 41 + i)
    ev = board.board_data(L)["events"]
    assert [e["verdict"] for e in ev] == [f"hard_forced={41 + i}" for i in range(3, 8)]


def test_graph_json_evidence_events_tolerate_odd_payloads(make_run):
    L = make_run()
    for etype, payload in (("verify", "not json"), ("status", "[1, 2]"), ("decision", "{}"), ("flag", "null")):
        L._mutate("gate", etype, lambda cur, seq: {})
        L.db.execute("UPDATE events SET payload=? WHERE seq=(SELECT MAX(seq) FROM events)", (payload,))
    L.db.commit()
    ev = board.board_data(L)["events"][-4:]
    assert [e["op"] for e in ev] == ["verify", "status", "decision", "flag"]
    assert all(e["actor"] == "beacon" and e["node"] is None for e in ev)


# ---------------------------------------------------------------- round 2: review findings F1-F4

def test_graph_json_evidence_truncated_when_the_ledger_snipped_it(make_run):
    """F1: the ledger stores a head + tail excerpt (about 2010 chars) of long output; `truncated` must say so."""
    from beacon.ledger import EXCERPT_HEAD, EXCERPT_TAIL
    L = make_run()
    a = L.add_node("P1", "long output")
    whole = "w" * (EXCERPT_HEAD + EXCERPT_TAIL)
    L.attach_evidence(a, "fits whole", content=whole)
    L.attach_evidence(a, "five thousand chars", content="A" * 3000 + "B" * 2000)
    board.write_board(L)
    ev = next(n for n in json.loads(_read(board.graph_json_path(L)))["nodes"] if n["id"] == a)["evidence"]
    assert ev[0]["content"] == whole and ev[0]["truncated"] is False
    assert len(ev[1]["content"]) < 5000 and "[snip]" in ev[1]["content"] and ev[1]["truncated"] is True


def test_graph_json_atomic_write_never_follows_a_planted_symlink(make_run, tmp_path):
    """F2: the temp file is created O_EXCL with a random name; a symlink planted at the old guessable
    <file>.<pid>.tmp name (or anywhere) is never written through."""
    L = make_run()
    L.add_node("P1", "PWNED-MARKER")
    victim = tmp_path / "victim.txt"
    victim.write_text("original\n")
    os.symlink(victim, os.path.join(L.dir, f"graph.json.{os.getpid()}.tmp"))
    real = board.tempfile.mkstemp
    made = []

    def spy(*a, **k):
        fd, path = real(*a, **k)
        made.append(path)
        return fd, path
    import unittest.mock as um
    with um.patch.object(board.tempfile, "mkstemp", spy):
        board.write_board(L)
    assert victim.read_text() == "original\n"
    assert [os.path.dirname(p) for p in made] == [L.dir]
    assert "PWNED-MARKER" in _read(board.graph_json_path(L))
    assert oct(os.stat(board.graph_json_path(L)).st_mode & 0o777) == "0o644"


def test_graph_json_failed_write_removes_its_random_temp_file(make_run, monkeypatch):
    L = make_run()
    monkeypatch.setattr(board.os, "replace", lambda s, d: (_ for _ in ()).throw(OSError(28, "disk full")))
    with pytest.raises(OSError):
        board.write_board(L)
    assert not [f for f in os.listdir(L.dir) if f.endswith(".tmp")]


_RACE_CHILD = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from beacon.ledger import Ledger
from beacon import board
L = Ledger(sys.argv[2])
if sys.argv[3] == "A":
    orig = board._write_atomic
    def slow(*a, **k):
        time.sleep(1.0); return orig(*a, **k)
    board._write_atomic = slow
    print("go", flush=True)
else:
    L.add_node("P1", "sol B added by the later writer", actor="worker")
board.write_board(L)
"""


def test_graph_json_concurrent_writers_newest_snapshot_wins(make_run):
    """F4: writer A takes its snapshot, then is slow before writing; writer B adds a node and writes meanwhile.
    With the graph.lock flock B waits for A, so A's older snapshot never overwrites B's newer one."""
    L = make_run()
    L.add_node("P1", "sol A")
    board.write_board(L)
    env = _env(L)
    a = subprocess.Popen([sys.executable, "-c", _RACE_CHILD, ROOT, L.dir, "A"], env=env, stdout=subprocess.PIPE)
    try:
        import time
        time.sleep(0.4)        # A holds the lock and sleeps before its write
        b = subprocess.run([sys.executable, "-c", _RACE_CHILD, ROOT, L.dir, "B"], env=env, timeout=30)
    finally:
        a.wait(timeout=30)
    assert a.returncode == 0 and b.returncode == 0
    jd = json.loads(_read(board.graph_json_path(L)))
    assert any(n["title"].startswith("sol B") for n in jd["nodes"])


def test_graph_json_lock_wait_is_bounded(make_run, monkeypatch):
    """A writer that cannot get graph.lock gives up after LOCK_WAIT instead of hanging a hook."""
    import fcntl
    L = make_run()
    holder = os.open(os.path.join(L.dir, board.LOCK), os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX)
        monkeypatch.setattr(board, "LOCK_WAIT", 0.1)
        with pytest.raises(TimeoutError):
            board.write_board(L)
        board.refresh_if_open(L)          # the hooks' path swallows it
    finally:
        os.close(holder)
