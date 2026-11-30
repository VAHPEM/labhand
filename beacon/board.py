# -*- coding: utf-8 -*-
"""beacon.board — the run's graph as data: <run>/graph.json (schema "beacon.graph/1").

    python3 -m beacon graph --run RUN          writes <run>/graph.json and prints its path

graph.json is read by the ccbridge run board; beacon writes no HTML page. Once graph.json exists
(or an old graph.html made by an older beacon: it is left untouched, never deleted), the hooks rewrite
graph.json after every change they see (each stop, each beacon tool call, each chat command).
Writes are atomic (mkstemp + os.replace) and serialised by an flock on <run>/graph.lock.
"""
import fcntl
import json
import os
import tempfile
import time

from .ledger import EXCERPT_HEAD, EXCERPT_TAIL

LEGACY_HTML = "graph.html"   # written by older beacon only; still counts as "the graph was opened"


def legacy_html_path(L):
    return os.path.join(L.dir, LEGACY_HTML)


def board_data(L):
    nodes = L.nodes()
    counts = {r[0]: (r[1], r[2]) for r in L.db.execute(
        "SELECT node_id, COUNT(*), SUM(duplicate_of IS NULL) FROM evidence GROUP BY node_id")}
    recent = {}
    for r in L.db.execute("SELECT e.id, e.node_id, e.summary, e.ref, e.duplicate_of, e.kind, ev.ts, e.excerpt"
                          " FROM evidence e LEFT JOIN events ev ON ev.seq = e.seq ORDER BY e.id DESC LIMIT 3000"):
        lst = recent.setdefault(r[1], [])
        if len(lst) < 6:
            content = r[7] or ""
            lst.append({"id": r[0], "summary": r[2][:300], "ref": r[3][:200], "dup": r[4], "kind": r[5],
                        "ts": float(r[6]) if r[6] is not None else None,
                        "content": content[:EVIDENCE_CONTENT_MAX], "truncated": _content_cut(content)})
    nxt = L.next_node()
    out_nodes = []
    for n in nodes:
        c = counts.get(n["id"], (0, 0))
        out_nodes.append({
            "id": n["id"], "kind": n["kind"], "parent": n["parent"], "title": n["title"],
            "status": n["status"], "source": n["source"], "priority": n["priority"],
            "rationale": n["rationale"][:1500], "reason": n["reason"][:1500], "assumption": n["assumption"][:1500],
            "candidate": (n["candidate"] or "")[:500], "remaining": json.loads(n["remaining"] or "[]")[:10],
            "near": n["near_done_claims"], "blocked_by": n["blocked_by_question"],
            "ev": c[0], "ev_unique": int(c[1] or 0), "evidence": list(reversed(recent.get(n["id"], []))),
        })
    stops = []
    try:
        from .logview import stop_rows
        for o, d in stop_rows(L.dir)[-8:]:
            stops.append({"ts": o.get("ts", 0), "said": (o.get("text") or "")[:400],
                          "verdict": f"{d.get('action')}:{d.get('why')}" if d else "?",
                          "reply": ((d or {}).get("reason") or (d or {}).get("report") or "")[:600]})
    except Exception:  # noqa: BLE001  -- the graph must render without the logs
        pass
    try:
        from .decider import recent
        decisions = [{"ts": d.get("ts"), "order": d.get("order") or [], "why": (d.get("why") or "")[:600],
                      "question": (d.get("question") or "")[:300], "model": d.get("model"),
                      "first_step": (d.get("first_step") or "")[:300]} for d in recent(L, 5)]
    except Exception:  # noqa: BLE001
        decisions = []
    ok, why = L.verify_integrity()
    g = L.gate_state()
    # Experiment mode only (beacon/EXPERIMENT.md): the run budget, additive; default runs have no such key.
    extra = {"experiment": L.budget_state()} if L.config().get("experiment_mode") else {}
    return {
        "schema": SCHEMA, "title": L.title(), "dir": L.dir, "generated": time.time(),
        "integrity": {"ok": ok, "why": why}, "paused": bool(L.human_flags().get("paused")),
        "next": nxt["id"] if nxt else None, "nodes": out_nodes,
        "questions": [{"id": q["id"], "kind": q["kind"], "node": q["node_id"], "question": q["question"][:800]}
                      for q in L.questions("open")],
        "gate": {k: g.get(k) for k in ("stops", "forced", "stall", "idle", "lighthouse_calls", "last_decision")},
        "hard": L.config().get("hard_forced"), "stops": stops, "decisions": decisions,
        "events": decision_events(L), **extra,
    }


EVIDENCE_CONTENT_MAX = 4000
EVENTS_MAX = 500
WHY_MAX = 2000
# The ledger event types that record a decision (who accepted, rejected, verified, reopened, answered, steered).
# Bookkeeping types (evidence, start, ask, delivered, waiting, gate, near_done, vm_baseline, ...) stay out.
DECISION_EVENTS = ("status", "propose_done", "verify", "verify_forced", "set_verify", "propose_problem",
                   "accept_problem", "reject_problem", "followup_problem", "reopen", "answer", "approved", "pick",
                   "decision", "flag", "config", "human_flag", "watch_end", "budget_settle")
_ACTOR = {"worker": "worker", "human": "human", "orchestrator": "orchestrator"}   # everything else: beacon


def _verdict_why(etype, p):
    """(node, verdict, why) of one decision event's payload; tolerant of payloads older code wrote."""
    node = p.get("id") if isinstance(p.get("id"), str) else p.get("node")
    verdict, why = "", ""
    if etype in ("status", "reopen"):
        verdict, why = p.get("to") or "", p.get("reason") or p.get("note") or ""
        if p.get("assumption"):
            why = (why + " | assumption: " + str(p["assumption"])).strip(" |")
    elif etype in ("verify", "verify_forced", "accept_problem", "reject_problem"):
        acc = p.get("accepted")
        verdict = "accepted" if acc else ("rejected" if acc is not None else "")
        why = p.get("note") or ""
    elif etype == "propose_done":
        verdict, why = "proposed", p.get("candidate") or ""
    elif etype in ("propose_problem", "followup_problem"):
        verdict, why = p.get("status") or "", p.get("title") or ""
    elif etype == "answer":
        verdict, why = "answered", p.get("answer") or ""
    elif etype == "approved":
        verdict, why = "approved", p.get("question") or ""
    elif etype == "pick":
        verdict = "picked"
    elif etype == "decision":
        order = p.get("order") or []
        node = order[0] if order else None
        verdict, why = "first of %d" % len(order) if order else "", p.get("why") or ""
    elif etype == "set_verify":
        verdict = "verify command set"
    elif etype in ("config", "human_flag"):
        key = p.get("key") or p.get("flag")
        verdict = f"{key}={json.dumps(p.get('value'), ensure_ascii=False, default=str)}"
    elif etype == "budget_settle":     # one row for the run; each problem's status shows on its node
        node = None
        verdict = "inconclusive (budget)"
        why = f"{p.get('why') or ''}: {p.get('detail') or ''}".strip(": ")
    elif etype == "add_node":
        verdict, why = "lead", p.get("title") or ""
    else:   # flag, watch_end
        verdict, why = p.get("kind") or "", p.get("why") or p.get("title") or ""
    return node, str(verdict)[:200], str(why)[:WHY_MAX]


def decision_events(L):
    """The ledger's decision events, newest last, at most EVENTS_MAX: {ts, actor, op, node, verdict, why}.
    op is the ledger's own event type; a node the human or orchestrator added (a lead) is op add_node."""
    marks = ",".join("?" * len(DECISION_EVENTS))
    rows = L.db.execute(
        f"SELECT seq, ts, actor, type, payload FROM events WHERE type IN ({marks})"
        " OR (type = 'add_node' AND actor IN ('human', 'orchestrator')) ORDER BY seq DESC LIMIT ?",
        (*DECISION_EVENTS, EVENTS_MAX)).fetchall()
    qnode = {r[0]: r[1] for r in L.db.execute("SELECT id, node_id FROM questions")}
    out = []
    for seq, ts, actor, etype, payload in reversed(rows):
        try:
            p = json.loads(payload)
        except ValueError:
            p = {}
        if not isinstance(p, dict):
            p = {}
        node, verdict, why = _verdict_why(etype, p)
        if node is None and p.get("qid") in qnode:
            node = qnode[p["qid"]]
        out.append({"ts": float(ts), "actor": _ACTOR.get(actor, "beacon"), "op": etype,
                    "node": node if isinstance(node, str) else None, "verdict": verdict, "why": why})
    return out


SCHEMA = "beacon.graph/1"
GRAPH_JSON = "graph.json"


def graph_json_path(L):
    return os.path.join(L.dir, GRAPH_JSON)


def _content_cut(content):
    """True when the stored evidence text is not the whole output: the ledger snipped it to head + tail
    (a stored excerpt longer than EXCERPT_HEAD + EXCERPT_TAIL exists only as a snip) or board's cap cut it."""
    return len(content) > EVIDENCE_CONTENT_MAX or len(content) > EXCERPT_HEAD + EXCERPT_TAIL


def _write_atomic(path, text):
    """Temp file in the same directory + os.replace: a reader never sees half a file.
    mkstemp: a random name opened O_CREAT|O_EXCL, so a planted file or symlink at the temp name is never
    followed. The temp file is removed if the write fails (disk full, unwritable dir)."""
    d, base = os.path.split(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{base}.", suffix=".tmp", dir=d or ".")
    try:
        os.fchmod(fd, 0o644)                    # mkstemp makes 0600; keep the old mode for readers
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd = -1
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


LOCK = "graph.lock"
LOCK_WAIT = 10.0


def _lock(L):
    """An exclusive flock on <run>/graph.lock, so two writers never interleave their graph.json snapshots.
    Waits up to LOCK_WAIT seconds (a holder that dies releases it), then raises TimeoutError."""
    fd = os.open(os.path.join(L.dir, LOCK), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise TimeoutError(f"{LOCK} held for over {LOCK_WAIT:.0f}s")
            time.sleep(0.02)
        except BaseException:
            os.close(fd)
            raise


def write_board(L):
    """Write <run>/graph.json (atomically, under graph.lock) and return its path. Writes no HTML: an old
    graph.html in the run dir is left as it is. Raises if graph.json cannot be written."""
    fd = _lock(L)              # held across the snapshot and the write: two writers never interleave
    try:
        path = graph_json_path(L)
        _write_atomic(path, json.dumps(board_data(L), ensure_ascii=False, indent=1))
        return path
    finally:
        os.close(fd)           # closing the descriptor releases the flock


def graph_opened(L):
    """True once the graph was asked for: graph.json exists, or an old graph.html from an older beacon."""
    return os.path.exists(graph_json_path(L)) or os.path.exists(legacy_html_path(L))


def refresh_if_open(L):
    """Rewrite graph.json if the graph was opened once (hooks call this; never raises)."""
    try:
        if graph_opened(L):
            write_board(L)
    except Exception:  # noqa: BLE001
        pass
