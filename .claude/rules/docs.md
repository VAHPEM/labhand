---
paths:
  - "docs/*.md"
  - "README.md"
  - "CLAUDE.md"
  - ".claude/rules/*.md"
  - "tests/test_claude_md.py"
  - "tests/test_docs_tools_exist.py"
---
# Docs and rules

- `CLAUDE.md` is sent with every turn of every session: at most 3,800 characters, only what every change needs. A rule
  for one area goes to `.claude/rules/<area>.md` with `paths:`, a long explanation to `docs/`. `tests/test_claude_md.py`.
- A doc may name only labhand tools that exist (`tests/test_docs_tools_exist.py`); every MCP tool has its row in
  `docs/TOOLS.md` or the page it points to.
