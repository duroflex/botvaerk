---
id: qa-before-local-mutation
role: developer
area: ci,qa-handoff
failure_type: qa-fail
trigger: qa-fail
class: lesson
status: proposed
usefulness: 0
date: 2026-12-21
occurrences: 1
---
What: Builder asked for QA before running the mutation step locally (a project PR needed 4 QA rounds).
Why: The mutation gate and its judge only ran in CI, so survivors surfaced one QA round at a time.
Next time: Run the mutation test and mutation-judge locally on the final head, fix survivors, then ask for QA.
