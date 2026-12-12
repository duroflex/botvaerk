---
id: pinned-cli-versions
role: devsecops, qa
area: runner, ci
files: .github/workflows
failure_type: version-drift
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 1
---
Problem: A workflow used a gh flag newer than the gh in the runner image and failed only at run time.
Change: Pin CLI versions in the runner image and add a check that workflows use no flag newer than the pinned gh.
Expected effect: Fewer red checks on main from tool version drift.
