---
id: silent-empty-result
role: qa, any
area: qa, scripts
files: plugins/botvaerk/skills/qa/SKILL.md
failure_type: silent-failure, false-green
trigger: qa-fail
class: lesson
status: proposed
usefulness: 0
date: 2026-12-14
occurrences: 3
promoted: plugins/botvaerk/skills/qa/SKILL.md step 5-silent
---
What: Three QA FAILs in one day were scripts that swallowed an error, or read state once before a loop, and then reported "nothing found" or "all green".
Why: No step made the data source fail on purpose, so an empty result looked like a clean one.
Next time: Make the data source raise on purpose and check that the script says so (QA step 5-silent).
