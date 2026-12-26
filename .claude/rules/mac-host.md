---
paths:
  - "macos/**/*"
  - "labhand/macos/*.py"
---
# The macOS part

- Map, commands and tests: `macos/README.md`. A default search and a default test run skip these folders.
- Cua Driver, not labhand code, drives the Mac behind the `labhand-mac` MCP server (`mcp__labhand-mac__<tool>`).
  Load only the tool schemas the step needs. Skill: `macos/skills/mac-host/SKILL.md`.
- `labhand/macos/` is loaded only for a UTM VM, through the wrappers in `labhand/utm.py`; tests patch those.
