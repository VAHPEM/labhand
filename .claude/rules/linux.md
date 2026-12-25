---
paths:
  - "labhand/linux*.py"
  - "tests/test_linux*.py"
  - "tests/test_ghidra.py"
  - "tests/test_gdb*.py"
  - "tests/test_captriage.py"
  - "tests/test_vol_yarax.py"
---
# Linux tools, Ghidra and the Linux GUI

- `labhand/linux.py`: `linux_gui_run` (Xvfb), `linux_gdb`, `linux_ghidra`, `linux_capa`, `linux_yara`, `linux_vol`.
  Full table: `docs/TOOLS.md`.
- **Ghidra** runs headless through `linux_ghidra`; prefer it over driving Ghidra's GUI. `<NAME>_GHIDRA_HEADLESS` names
  `analyzeHeadless` when the lookup does not find it.
- `labhand/linux_ui.py` reads and drives a GUI as text through AT-SPI: `linux_ui_start`, `linux_ui_tree`,
  `linux_ui_click`, `linux_ui_type`, `linux_ui_screenshot`, `linux_ui_stop`. On an unknown app call
  `linux_ui_tree(summary=True)` first. `docs/LINUX-UI.md`.
