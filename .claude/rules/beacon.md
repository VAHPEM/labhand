---
paths:
  - "beacon/**/*"
  - "tests/beacon/**/*.py"
---
# beacon

- `beacon/README.md` is the guide. It is long: find the section with `rg -n "^## "` and read only that.
- `beacon/WORKER.md` is written into every worker's CLAUDE.md, and `beacon/WORKER_ALONE.md` after it unless the run is
  set up with `--supervised`. A rule every worker needs goes into the first. Both stay short: the long wording is in
  the README, "Worker rules in full". `tests/beacon/test_worker_rules.py` checks both.
- Real defaults make no model calls. `tests/beacon/test_no_model_calls.py`.
