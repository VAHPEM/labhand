# -*- coding: utf-8 -*-
"""Provenance metadata for Mast: every MCP tool declares `_meta` with `io.mast/channel`
("trusted" | "untrusted") and `io.mast/consequential` (bool), next to the four MCP hints.

Rule (task A14 / Mast): a tool whose result can carry text or images produced on a VM, by a
sample or by an analysis tool run on a sample is untrusted; only labhand-computed status that
no VM text reaches may be trusted (today vm_status alone: utmctl on the Mac). consequential =
VM power / snapshot actions and moving files across the lab boundary.

Runs against whichever mcp SDK is installed (1.x FastMCP or 2.x MCPServer); the legacy path
for a 1.x without tool(meta=) is exercised by forcing it. No VM is contacted."""
import asyncio
import json
import re
import os
import subprocess
import sys
import threading

import pytest

pytest.importorskip("mcp")

from labhand import mcp_server  # noqa: E402

CHANNEL, CONSEQ = "io.mast/channel", "io.mast/consequential"
TRUSTED_TOOLS = {"vm_status"}
CONSEQUENTIAL_TOOLS = {"vm_start", "vm_stop", "vm_revert", "vm_snapshot",
                       "upload_file", "download_file"}


def _tools(server=None):
    return {t.name: t for t in asyncio.run((server or mcp_server.mcp).list_tools())}


def _meta(tool):
    """The tool's `_meta` as it goes on the wire (by alias), across SDK versions."""
    return tool.model_dump(by_alias=True, mode="json").get("_meta")


def _check(name, meta):
    """The problems of one tool's `_meta`, [] when valid."""
    if not isinstance(meta, dict):
        return [f"{name}: no _meta"]
    bad = []
    if CHANNEL not in meta:
        bad.append(f"{name}: _meta lacks {CHANNEL}")
    elif meta[CHANNEL] not in ("trusted", "untrusted"):
        bad.append(f"{name}: {CHANNEL}={meta[CHANNEL]!r}")
    if CONSEQ not in meta:
        bad.append(f"{name}: _meta lacks {CONSEQ}")
    elif not isinstance(meta[CONSEQ], bool):
        bad.append(f"{name}: {CONSEQ}={meta[CONSEQ]!r}")
    return bad


def test_mast_provenance_every_tool_declares_both_keys_with_valid_values():
    tools = _tools()
    assert len(tools) >= 33
    problems = [p for n, t in sorted(tools.items()) for p in _check(n, _meta(t))]
    assert problems == []


@pytest.mark.parametrize("meta, want", [
    (None, "no _meta"),
    ({}, "lacks io.mast/channel"),
    ({CHANNEL: "untrusted"}, "lacks io.mast/consequential"),
    ({CONSEQ: False}, "lacks io.mast/channel"),
    ({CHANNEL: "Untrusted", CONSEQ: False}, "io.mast/channel='Untrusted'"),
    ({CHANNEL: "untrusted", CONSEQ: "false"}, "io.mast/consequential='false'"),
    ({CHANNEL: "untrusted", CONSEQ: 0}, "io.mast/consequential=0"),
])
def test_mast_provenance_checker_rejects_missing_or_invalid(meta, want):
    # the enumerating check above must really fail on a broken tool, not pass vacuously
    assert any(want in p for p in _check("t", meta))


def test_mast_provenance_classification_follows_the_rule():
    tools = _tools()
    channel = {n: _meta(t)[CHANNEL] for n, t in tools.items()}
    conseq = {n: _meta(t)[CONSEQ] for n, t in tools.items()}
    assert {n for n, c in channel.items() if c == "trusted"} == TRUSTED_TOOLS
    assert {n for n, c in conseq.items() if c} == CONSEQUENTIAL_TOOLS


def test_mast_provenance_keys_sit_beside_the_four_hints():
    for name, tool in _tools().items():
        ann = tool.annotations
        assert ann is not None, name
        dumped = tool.model_dump(by_alias=True, mode="json")
        assert set(dumped["annotations"]) >= {"readOnlyHint", "destructiveHint",
                                              "idempotentHint", "openWorldHint"}, name
        assert set(dumped["_meta"]) >= {CHANNEL, CONSEQ}, name


def test_mast_provenance_tool_helper_requires_both_and_valid_values():
    ann = mcp_server._observe("x")
    with pytest.raises(TypeError):
        mcp_server._tool(ann, channel="untrusted")            # consequential missing
    with pytest.raises(TypeError):
        mcp_server._tool(ann, consequential=False)            # channel missing
    with pytest.raises(ValueError):
        mcp_server._tool(ann, channel="safe", consequential=False)
    with pytest.raises(ValueError):
        mcp_server._tool(ann, channel="trusted", consequential=1)


def test_mast_provenance_legacy_sdk_path_without_tool_meta(monkeypatch):
    """mcp 1.7 .. ~1.16 has no tool(meta=): the keys still reach list_tools."""
    monkeypatch.setattr(mcp_server, "_TOOL_TAKES_META", False)
    monkeypatch.setattr(mcp_server, "_LEGACY_META", {})
    srv = mcp_server._LabhandServer("legacy-test")

    def tool_kwargs_spy(**kw):
        assert "meta" not in kw, "legacy path must not pass meta="
        return orig(**kw)
    orig = srv.tool
    monkeypatch.setattr(srv, "tool", tool_kwargs_spy)

    @mcp_server._tool(mcp_server._act("probe"), channel="untrusted", consequential=True,
                      server=srv)
    def probe_tool(x: int = 1):
        return "x"

    tools = _tools(srv)
    assert _meta(tools["probe_tool"]) == {CHANNEL: "untrusted", CONSEQ: True}


def test_mast_provenance_legacy_set_meta_on_a_tool_model_without_the_field():
    from pydantic import BaseModel, ConfigDict

    class OldTool(BaseModel):          # an mcp.types.Tool from before `meta` existed
        model_config = ConfigDict(extra="allow")
        name: str

    t = OldTool(name="a")
    mcp_server._set_meta(t, {CHANNEL: "untrusted", CONSEQ: False})
    assert t.model_dump(by_alias=True)["_meta"] == {CHANNEL: "untrusted", CONSEQ: False}


def _rpc(proc, msg):
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


def _read_response(proc, want_id):
    while True:
        line = proc.stdout.readline()
        if not line:
            raise AssertionError("server closed stdout; stderr:\n" + proc.stderr.read())
        msg = json.loads(line)
        if msg.get("id") == want_id:
            return msg


def test_mast_provenance_on_the_stdio_wire():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, PYTHONPATH=root + os.pathsep + os.environ.get("PYTHONPATH", ""))
    proc = subprocess.Popen([sys.executable, "-m", "labhand.mcp_server"], cwd=root, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    watchdog = threading.Timer(60, proc.kill)
    watchdog.start()
    try:
        _rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "labhand-tests", "version": "0"}}})
        _read_response(proc, 1)
        _rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = _read_response(proc, 2)["result"]["tools"]
    finally:
        watchdog.cancel()
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()
    problems = [p for t in tools for p in _check(t["name"], t.get("_meta"))]
    assert problems == []
    assert {t["name"] for t in tools if t["_meta"][CHANNEL] == "trusted"} == TRUSTED_TOOLS


def test_mast_provenance_review_lh_f5_docstring_names_the_enforcing_test():
    """Review F5: mcp_server's docstring must name the test file that enforces the io.mast
    keys, and that file must check them."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "labhand", "mcp_server.py"), encoding="utf-8").read()
    m = re.search(r"(tests/test_\w+\.py) enforces them", src)
    assert m, "the docstring no longer names the enforcing test"
    test = open(os.path.join(root, m.group(1)), encoding="utf-8").read()
    assert "io.mast/channel" in test and "io.mast/consequential" in test
