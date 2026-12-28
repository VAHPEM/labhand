"""Stands in for a server that acts on the real screen, so that a test can kill it: one call of one tool.

  python3 real_server.py '[BUS, RUNTIME_DIR, HOME, SHELL, IDLE_S]' TOOL '[ARGUMENTS]'
"""
import json
import pathlib
import sys

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parents[2])]

from labhand.desktop.real import Real  # noqa: E402
from labhand.desktop.real_target import Target  # noqa: E402

place, tool, arguments = json.loads(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
print(json.dumps(getattr(Real(lambda: Target(*place)), tool)(*arguments)), flush=True)
