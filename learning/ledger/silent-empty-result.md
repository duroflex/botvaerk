---
id: silent-empty-result
role: qa, any
area: qa, scripts
files: plugins/botvaerk/skills/qa/SKILL.md
failure_type: silent-failure, false-green
status: proposed
usefulness: 0
date: 2026-12-14
occurrences: 3
---
Problem: Three QA FAILs in one day were scripts that swallowed an error, or read state once before a loop, and then reported "nothing found" or "all green".
Change: QA step 5-silent makes the data source raise on purpose and checks the script says so.
Expected effect: Fewer QA FAIL rounds per PR (rework rounds on the scorecard).
