---
paths:
  - "skills/**/*"
  - ".claude/skills/**/*"
  - "tests/test_skills.py"
---
# Skills

- `skills/<name>/SKILL.md` is the single source (`binary-analysis`, `vuln-research`, `mac-host`).
- `python skills/sync.py` copies it to `.claude/skills/`. The copies are committed; never edit them.
  `tests/test_skills.py` fails when they differ.
