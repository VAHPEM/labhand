"""The MCP server `labhand-desktop` (stdio): a hidden GNOME session on this machine, read and driven as text.

Run: labhand-desktop-mcp, or python -m labhand.desktop. With --system it also has the tools of system.py, which act on
the user's own session; without it they do not exist. Needs the `mcp` package, 1.x (>= 1.7) or 2.x. It needs none
of the lab's settings. Every tool answers with one JSON object; docs/DESKTOP.md explains the fields.

Provenance keys as in labhand/mcp_server.py. io.mast/channel is "untrusted" everywhere: a reason, too, can carry what
a program printed. io.mast/consequential is true for what acts on the user's own machine: starting a program, running
an action, setting a text.
"""
import argparse
import functools
import inspect
import json
import os
import select
import threading
import time

import anyio
import anyio.to_thread

try:                                       # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
    from mcp.types import TextContent, ToolAnnotations
    _answer = lambda content: content      # noqa: E731
except ImportError as _e1:
    try:                                   # mcp 2.x
        from mcp.server.mcpserver import MCPServer as _Server
        from mcp_types import CallToolResult, TextContent, ToolAnnotations
        _answer = lambda content: CallToolResult(content=content)  # noqa: E731
    except ImportError as _e2:
        raise SystemExit("labhand-desktop needs the MCP SDK (mcp >= 1.7): pip install \"labhand[mcp]\"\n"
                         f"(mcp 1.x: {_e1}; mcp 2.x: {_e2})")

from .session import Session, result

CHANNEL, CONSEQUENTIAL = "io.mast/channel", "io.mast/consequential"
LEAVE_S = 3
_TAKES = inspect.signature(_Server.tool).parameters
_META, _ARGUMENTS = {}, {}


def _text(answer):
    return json.dumps(answer, ensure_ascii=False)


class _DesktopServer(_Server):
    async def list_tools(self, *a, **kw):
        tools = await super().list_tools(*a, **kw)
        if "meta" not in _TAKES:           # an old 1.x
            for t in tools:
                if "meta" in type(t).model_fields:
                    t.meta = _META[t.name]
                else:                      # its Tool model keeps extra fields, so they reach the wire
                    t.__pydantic_extra__["_meta"] = _META[t.name]
        return tools

    async def call_tool(self, name, arguments, *a, **kw):
        """Arguments that do not fit are an answer like every other, not a protocol error."""
        if name not in _ARGUMENTS:
            return await super().call_tool(name, arguments, *a, **kw)
        if unknown := sorted(set(arguments or {}) - _ARGUMENTS[name]):
            why = f"unknown arguments {', '.join(unknown)}; it takes {', '.join(sorted(_ARGUMENTS[name])) or 'none'}"
        else:
            try:
                return await super().call_tool(name, arguments, *a, **kw)
            except Exception as e:  # noqa: BLE001
                errors = getattr(e.__cause__, "errors", None)
                why = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in errors()) if errors else str(e)
        return _answer([TextContent(type="text", text=_text(result(False, "refused", f"bad arguments: {why}"[:1000])))])


mcp = _DesktopServer("labhand-desktop")
session = Session()


def _tool(title, *, reads=False, repeatable=False, consequential=False, open_world=False):
    """Register a tool with its four hints and both provenance keys. It runs in a thread that is let go when the
    client leaves, so a waiting call does not keep the server alive."""
    def deco(fn):
        meta = {CHANNEL: "untrusted", CONSEQUENTIAL: consequential}
        _META[fn.__name__], _ARGUMENTS[fn.__name__] = meta, set(inspect.signature(fn).parameters)
        more = {k: v for k, v in (("meta", meta), ("structured_output", False)) if k in _TAKES}
        notes = ToolAnnotations(title=title, readOnlyHint=reads, destructiveHint=not reads,
                                idempotentHint=reads or repeatable, openWorldHint=open_world)

        @functools.wraps(fn)
        async def run(*args, **kw):
            return _text(await anyio.to_thread.run_sync(functools.partial(fn, *args, **kw), abandon_on_cancel=True))
        run.__annotations__ = {**fn.__annotations__, "return": str}
        mcp.tool(annotations=notes, **more)(run)
        return fn
    return deco


@_tool("Start the hidden desktop", repeatable=True)
def desktop_start(screen: str = "hidden", width: int = 1280, height: int = 800):
    """Start a hidden GNOME session on this machine: its own screen, buses and home folder; the user sees nothing of it.
    One per server; it ends with desktop_stop, with this server, or when unused for 30 minutes."""
    return session.start(width, height, screen=screen)


@_tool("End the hidden desktop", repeatable=True)
def desktop_stop(screen: str = "hidden"):
    """End the hidden session with every program in it. Its home folder and files are deleted."""
    return session.stop(screen=screen)


@_tool("Hidden desktop status", reads=True)
def desktop_status():
    """Whether a hidden session runs (`running`), and its open windows."""
    return session.status()


@_tool("Open a program in the hidden desktop", consequential=True, open_world=True)
def app_open(argv: list[str], wait_s: int = 10, screen: str = "hidden"):
    """Start a program in the hidden session and wait up to wait_s seconds for its window. argv is the program and its
    arguments (no shell). It runs as the user, with an empty home folder: give full paths to files."""
    return session.open(argv, wait_s, screen=screen)


@_tool("Read the hidden windows", reads=True)
def ui_tree(app: str = "", max_nodes: int = 200, screen: str = "hidden"):
    """The open windows as text, one line per useful node: ref, role, "name", = value, [states]. app: part of a
    program's name or its process id. Parts out of view are left out and counted in `off_view`; ui_find sees them."""
    return session.tree(app, max_nodes, screen=screen)


@_tool("Find nodes in the hidden windows", reads=True)
def ui_find(role: str = "", name: str = "", app: str = "", screen: str = "hidden"):
    """Find nodes by exact role (`button`, `text box`) and part of the name, any case. Returns `nodes`: ref, role, name,
    app, states; exact names first, at most 50."""
    return session.find(role, name, app, screen=screen)


@_tool("Run an action of a node", consequential=True, open_world=True)
def ui_act(ref: str, action: str = "", screen: str = "hidden"):
    """Run an accessibility action of a node, by default its first one (a button's is its click). `confirmed` when the
    node itself changed; for a plain button read the window afterwards to see the effect."""
    return session.act(ref, action, screen=screen)


@_tool("Set the text of a field", consequential=True)
def ui_set_text(ref: str, text: str, mode: str = "replace", screen: str = "hidden"):
    """Put text (any language) into an editable field and read it back. mode: replace, or insert at the cursor."""
    return session.set_text(ref, text, mode, screen=screen)


def _leave():
    """The end: let go of the session (its watcher removes it) and of any call that still waits."""
    session.close()
    os._exit(0)


def _end_with_input():
    """An old SDK (seen with 1.7) goes on when the client is gone, and the session with it: watch the input itself."""
    poll = select.poll()
    poll.register(0, select.POLLRDHUP)     # the hang-up of a pipe is reported always
    if poll.poll()[0][1] & (select.POLLHUP | select.POLLRDHUP | select.POLLERR):
        time.sleep(LEAVE_S)                # the SDK's own way out first
        _leave()


def main():
    parser = argparse.ArgumentParser(prog="labhand-desktop-mcp", allow_abbrev=False,
                                     description="MCP server (stdio): a hidden GNOME session on this machine")
    parser.add_argument("--system", action="store_true", help="also offer the tools for the user's own machine: "
                        "notifications, sound, services, processes, journal, GNOME settings")
    if parser.parse_args().system:
        from .system import register
        register(_tool)
    threading.Thread(target=_end_with_input, daemon=True).start()
    try:
        mcp.run()
    finally:
        _leave()


if __name__ == "__main__":
    main()
