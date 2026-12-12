# Performance standard

Only the owner edits this file. The learning loop never does (ADR 0165: the loop must not edit what judges it).

The fixed scorecard. Every lesson names the metric it should move; a lesson counts as proven only when one of these moves.

| Metric | Meaning | Better is |
|---|---|---|
| QA first-pass rate | Share of PRs whose first QA verdict is PASS | higher |
| Escaped bugs | Defects found after merge that a gate should have caught | lower |
| Rework rounds | Review or fix commits on a PR after it was opened | lower |
| Lead time | Median time from PR opened to merged | lower |
| Owner corrections per week | Times the owner had to correct agent behaviour | lower |
