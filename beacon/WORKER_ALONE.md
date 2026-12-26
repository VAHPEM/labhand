## Working without a supervisor's own rules

- Full wording of every rule: "Worker rules in full" in beacon's `beacon/README.md`.
- Tokens: read the map first, then files by line range (`rg -n`). Keep output small (`-q`, `| tail -n 20`, big output to a file). Never paste long output, diffs or files: summarise + path. Past about 150,000 tokens of context (Haiku: 90,000), finish the step, log evidence and end at a checkpoint: beacon continues fresh from the ledger.
- Tests: run only related tests (`-k`, the touched or task-named files), never the full suite. Whoever supervises runs it once before merging.
- Subagents: only for wide read-only fan-out. They return findings and raw output; you check and record them.
