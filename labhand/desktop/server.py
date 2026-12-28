"""The MCP server `labhand-desktop` (stdio): a hidden GNOME session on this machine, read, seen and driven.

Run: labhand-desktop-mcp, or python -m labhand.desktop. With --system it also has the tools of system.py, which act on
the user's own session; without it they do not exist. With --real or --real-only screen="real" is the desktop the user
is logged in to (real.py). Needs the `mcp` package, 1.x (>= 1.7) or 2.x. It needs none
of the lab's settings. Every tool answers with one JSON object, ui_screenshot with a picture after it;
docs/DESKTOP.md explains the fields.

Provenance keys as in labhand/mcp_server.py. io.mast/channel is "untrusted" everywhere: a reason, too, can carry what
a program printed. io.mast/consequential is true for what acts on the user's own machine: starting a program, running
an action, setting a text, every input and what is done to a window.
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
    from mcp.types import ImageContent, TextContent, ToolAnnotations
    _answer = lambda content: content      # noqa: E731
except ImportError as _e1:
    try:                                   # mcp 2.x
        from mcp.server.mcpserver import MCPServer as _Server
        from mcp_types import CallToolResult, ImageContent, TextContent, ToolAnnotations
        _answer = lambda content: CallToolResult(content=content)  # noqa: E731
    except ImportError as _e2:
        raise SystemExit("labhand-desktop needs the MCP SDK (mcp >= 1.7): pip install \"labhand[mcp]\"\n"
                         f"(mcp 1.x: {_e1}; mcp 2.x: {_e2})")

from . import real, workflow, workflow_run as replaying
from .answers import result
from .recording import CALL
from .session import Session

CHANNEL, CONSEQUENTIAL = "io.mast/channel", "io.mast/consequential"
LEAVE_S = 3
_TAKES = inspect.signature(_Server.tool).parameters
_META, _ARGUMENTS, _FUNCTIONS = {}, {}, {}
_LEFT_OUT = set()                          # tools that this server does not offer: --real-only
_MIME = "mimeType" if "mimeType" in ImageContent.model_fields else "mime_type"


def _text(answer):
    return json.dumps(answer, ensure_ascii=False)


def _content(answer):
    """The answer as JSON text; a picture in it becomes image content of its own, after the text."""
    image = answer.pop("image", None)
    if not image:
        return _text(answer)
    return _answer([TextContent(type="text", text=_text(answer)),
                    ImageContent(type="image", data=image, **{_MIME: "image/png"})])


class _DesktopServer(_Server):
    async def list_tools(self, *a, **kw):
        tools = [t for t in await super().list_tools(*a, **kw) if t.name not in _LEFT_OUT]
        if "meta" not in _TAKES:           # an old 1.x
            for t in tools:
                if "meta" in type(t).model_fields:
                    t.meta = _META[t.name]
                else:                      # its Tool model keeps extra fields, so they reach the wire
                    t.__pydantic_extra__["_meta"] = _META[t.name]
        return tools

    async def call_tool(self, name, arguments, *a, **kw):
        """Arguments that do not fit are an answer like every other, not a protocol error."""
        if name in _LEFT_OUT:
            return _answer([TextContent(type="text", text=_text(result(False, "refused", f"no tool {name!r} here")))])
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
recorder = workflow.Recorder(lambda: session)
replays = replaying.Replays(lambda: session, _FUNCTIONS, recorder)


def _tool(title, *, reads=False, repeatable=False, consequential=False, open_world=False):
    """Register a tool with its four hints and both provenance keys. It runs in a thread that is let go when the
    client leaves, so a waiting call does not keep the server alive."""
    def deco(fn):
        meta = {CHANNEL: "untrusted", CONSEQUENTIAL: consequential}
        _META[fn.__name__], _ARGUMENTS[fn.__name__] = meta, set(inspect.signature(fn).parameters)
        _FUNCTIONS[fn.__name__] = fn
        more = {k: v for k, v in (("meta", meta), ("structured_output", False)) if k in _TAKES}
        notes = ToolAnnotations(title=title, readOnlyHint=reads, destructiveHint=not reads,
                                idempotentHint=reads or repeatable, openWorldHint=open_world)

        @functools.wraps(fn)
        async def run(**kw):
            CALL.set(call := threading.Event())        # the thread gets a copy of the context
            if fn is desktop_stop:
                replays.halt("desktop_stop was called")
            work = functools.partial(recorder.call, fn.__name__, fn, kw)
            try:
                return _content(await anyio.to_thread.run_sync(work, abandon_on_cancel=True))
            except anyio.get_cancelled_exc_class():
                if fn is workflow_run:
                    replays.halt("the caller gave it up")
                threading.Thread(target=session.cancelled, args=(call,), daemon=True).start()
                raise
        run.__annotations__ = {**fn.__annotations__, "return": object}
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
    if not session.real:
        return session.status()
    hidden = result() if session.only_real else session.status()
    return {**hidden, "real": session.real.status()}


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


@_tool("Picture of the hidden screen", reads=True)
def ui_screenshot(ref: str = "", window: str = "", max_side: int = 1280, screen: str = "hidden"):
    """A picture of the screen, of one window (id from desktop_status) or of one node. A pixel (px, py) of it is the
    screen point origin + (px, py) / scale, for ui_click."""
    return session.screenshot(ref, window, max_side, screen=screen)


@_tool("Read text from the picture", reads=True)
def ui_read(ref: str = "", window: str = "", lang: str = "eng+vie", find: str = "", screen: str = "hidden"):
    """Read text from the picture (OCR) of the screen, a window or a node: for a canvas, an image, a game or a web view
    of which ui_tree says nothing. Returns `lines`: text, x, y (the point for ui_click), box, confidence. find: only
    matches, best first."""
    return session.read(ref, window, lang, find, screen=screen)


@_tool("Click", consequential=True, open_world=True)
def ui_click(ref: str = "", x: int = -1, y: int = -1, button: str = "left", count: int = 1, modifiers: str = "",
             screen: str = "hidden"):
    """Click a node by ref (its window is raised if needed) or a point of the screen. button: left, right, middle;
    count 2 is a double click; modifiers: `Ctrl+Shift`."""
    return session.click(ref, x, y, button, count, modifiers, screen=screen)


@_tool("Drag", consequential=True, open_world=True)
def ui_drag(x1: int, y1: int, x2: int, y2: int, screen: str = "hidden"):
    """Press the left button at (x1, y1) of the screen, move to (x2, y2) and let go."""
    return session.drag(x1, y1, x2, y2, screen=screen)


@_tool("Scroll", consequential=True, open_world=True)
def ui_scroll(ref: str = "", x: int = -1, y: int = -1, down: int = 0, right: int = 0, screen: str = "hidden"):
    """Turn the wheel over a node or a point: steps down and right, negative for up and left."""
    return session.scroll(ref, x, y, down, right, screen=screen)


@_tool("Press keys", consequential=True, open_world=True)
def ui_key(keys: str, screen: str = "hidden"):
    """Press a key or combination in the focused window: `Return`, `Ctrl+S`, `Alt+F4`; several in order with spaces:
    `Tab Tab space`. For text use ui_type."""
    return session.key(keys, screen=screen)


@_tool("Type text", consequential=True, open_world=True)
def ui_type(text: str, screen: str = "hidden"):
    """Put text (any language) into what has the focus, at its cursor, in place of a selection."""
    return session.type(text, screen=screen)


@_tool("Place or close a window", consequential=True, open_world=True)
def window_do(window: str, action: str, x: int = -1, y: int = -1, width: int = -1, height: int = -1,
              screen: str = "hidden"):
    """Do something to a window (id from desktop_status): focus, move (x, y), resize (width, height), maximize,
    unmaximize, minimize or close. The place and size are read back."""
    return session.window_do(window, action, x, y, width, height, screen=screen)


@_tool("Record the hidden screen", consequential=True)
def record_start(window: str = "", max_seconds: int = 120, fps: int = 10, save_to: str = "", screen: str = "hidden"):
    """Start a video (WebM, no sound) of the screen or of one window (id from desktop_status) and return at once; then
    work on and call record_stop. One at a time. The file is deleted with the session unless save_to gives a full path
    for it: a new .webm file, nothing is overwritten."""
    return session.record_start(window, max_seconds, fps, save_to, screen=screen)


@_tool("End the recording", consequential=True, repeatable=True)
def record_stop(screen: str = "hidden"):
    """End the recording, or fetch one that ended by itself (time or size limit, window closed). Returns `file`, seconds,
    frames, bytes, and what `ended` it."""
    return session.record_stop(screen=screen)


@_tool("Save the steps as a workflow", consequential=True)
def workflow_save(path: str, title: str, params: dict[str, str] = {}, overwrite: bool = False):
    """Write the steps of this session that worked into a new .json file, for workflow_run. params: name -> a value used
    in the steps, which can then be another one. Text of password fields is left out: `without_value`."""
    return recorder.save(path, title, params, overwrite)


@_tool("Replay a workflow", consequential=True, open_world=True)
def workflow_run(path: str, params: dict[str, str] = {}, from_step: int = 1, dry_run: bool = False):
    """Check a workflow file, then do its steps with these values. It stops at the first step that does not go as
    saved: `stopped_at`, the reason and the `tree` there. dry_run only checks and lists the steps."""
    return replays.run(path, params, from_step, dry_run)


def _leave():
    """The end: let go of the session (its watcher removes it) and of any call that still waits."""
    if session.real:
        session.real.close()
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
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--real", action="store_true", help="also allow screen=\"real\": the user's own session")
    which.add_argument("--real-only", action="store_true", help="only the real screen, and no tool that starts a "
                       "program or names a file; not with --system")
    parser.add_argument("--real-idle", type=real.seconds, default=real.real_target.IDLE_S, metavar="SECONDS",
                        help="act on the real screen only after so long without the user's input (default 5)")
    options = parser.parse_args()
    if options.real_only and options.system:
        parser.error("--real-only does not go with --system")
    if options.real or options.real_only:
        session.real, session.only_real = real.users(options.real_idle), options.real_only
    if options.real_only:
        _LEFT_OUT.update(set(_ARGUMENTS) - set(real.ONLY))
    if options.system:
        from .system import register
        register(_tool)
    threading.Thread(target=_end_with_input, daemon=True).start()
    try:
        mcp.run()
    finally:
        _leave()


if __name__ == "__main__":
    main()
