---
paths:
  - "labhand/mcp_server.py"
  - "tests/test_mcp_server.py"
  - "tests/test_mast_provenance.py"
---
# The MCP server

Full text: `docs/DESIGN.md`, "MCP server". Install with `pip install -e ".[mcp]"`; `labhand-mcp` speaks stdio, is the
same as `python -m labhand.mcp_server`, and registers as `labhand`.

- Register a tool only through the `_tool` decorator; its `channel` and `consequential` are required.
- **All four hints** (readOnly, destructive, idempotent, openWorld) on every tool. Read-only: `read_file`,
  `win_windows`, `win_screenshot`, `win_ui_tree`, `vm_status`, `linux_capa`, `linux_yara`, `linux_vol`,
  `linux_ui_tree`, `linux_ui_screenshot`. Everything else is destructive.
- **`_meta` `io.mast/channel`:** `trusted` only for `vm_status`; when unsure, `untrusted`.
- **`_meta` `io.mast/consequential`:** true for `vm_start`, `vm_stop`, `vm_revert`, `vm_snapshot`, `upload_file`,
  `download_file`.
- `tests/test_mcp_server.py` and `tests/test_mast_provenance.py` enforce this. A new tool also needs its row in
  `docs/TOOLS.md` (`tests/test_claude_md.py`).
