# -*- coding: utf-8 -*-
"""labhand.windows — Windows-host tools: desktop, GUI automation, Frida.

A facade: the code lives in one module per concern and every name is re-exported here
(the same objects), so `from labhand import windows; windows.win_frida(...)` and
`import labhand.windows as w` keep working.

  windows_desktop.py   read / see / run: win_windows, win_screenshot, win_gui_run
  windows_ui.py        GUI automation: win_ui_tree, win_ui_click, win_ui_type, win_key, win_ui_seq
  windows_frida.py     instrumentation: win_frida
  _windows_common.py   shared helpers (_session1, _sync_to_windows, screenshot snippet, ...)

Patching: the tool modules call the shared helpers as `_wc.<name>` at call time, so a
test replaces one with `monkeypatch.setattr(labhand._windows_common, "<name>", ...)`.
Patching a helper HERE only rebinds this facade's name and reaches no caller. Replacing
a public tool here (`windows.win_screenshot`) still reaches the MCP server, which looks
it up through this module.
"""
import os, re, json, shlex  # noqa: F401  (module attributes kept from before the split)
from . import remote, hosts  # noqa: F401
from .hosts import workdir as _wd, workdir_win as _wdw  # noqa: F401
from ._result import VMResult, _spill, _find_match, public_tool  # noqa: F401
from .safety import _security_block  # noqa: F401
from .images import _prepare_image  # noqa: F401

from ._windows_common import (  # noqa: F401
    _PS_LIST_WINDOWS, _PS_SCREENSHOT, _ps_screenshot, _session1, _win_shot_image,
    _win_exists, _sync_to_windows,
)
from .windows_desktop import (  # noqa: F401
    _PS_DEEP_TEXT, win_windows, win_screenshot, win_gui_run, _win_gui_run_rest,
)
from .windows_ui import (  # noqa: F401
    _PS_UI_PRELUDE, _PS_WIN32, win_ui_tree, win_ui_click, _SENDKEYS_SPECIAL, win_ui_type,
    win_key, _UI_DRIVE_TMPL, _ui_drive_ps, win_ui_seq,
)
from .windows_frida import (  # noqa: F401
    _FRIDA_DRIVER, _FRIDA_PRELUDE_TMPL, _FRIDA_ARCH_HINT, _PY_PATH_OK, _frida_python,
    _FRIDA_PRELUDE, _PRELUDE_LINES, _fix_js_lines, _frida_timeout_msg, win_frida,
    _frida_bounded, _frida_kill_target, _frida_staged, _win_frida_run,
)
