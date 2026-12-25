---
paths:
  - "labhand/windows*.py"
  - "labhand/_windows_common.py"
  - "labhand/jobs.py"
  - "tests/test_win*.py"
  - "tests/test_frida*.py"
  - "tests/test_jobs.py"
---
# Windows, Frida and background jobs

- **`labhand/windows.py` is a facade** over `windows_desktop.py`, `windows_ui.py`, `windows_frida.py` and
  `_windows_common.py`. A test patches `labhand._windows_common.<name>`, not the facade.
  `tests/test_windows_split.py`.
- **GUI work runs in session 1** through a scheduled task: SSH lands in session 0, which has no desktop.
- **Background jobs start through WMI** `Win32_Process.Create` with a per-job launcher. A `Start-Process` child dies
  about 1 s after SSH returns, and `& echo %errorlevel%` is expanded before the command runs. `job_poll(stop=True)`
  kills the tree. `tests/test_jobs.py`.
- `win_windows` reads the desktop as text and costs far less than `win_screenshot`.
- **Frida:** a native ARM64 target needs `win_frida(python="arm64")` and `<NAME>_PYTHON_ARM64`. Timeouts and stage
  lines: the `win_frida` row in `docs/TOOLS.md`.
