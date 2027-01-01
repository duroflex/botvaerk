# Flow report: a script says what each role skipped, and hourly what breached

Role audit 2026-12-10: flow reviews had run 0 times, because the review lived only in the `flow` skill. This is the script that does the collecting; the Flow manager (an agent) only reads it and files the one improvement.

Files (not part of the plugin): `scripts/flow_report.py` (self-contained, standard library only), `scripts/test_flow_report.py`, and `flow-report.yml.example` here.

## Cadence: hourly breaches, weekly full
Both runs print the report and append it to the step summary, so read it on the workflow run page (Actions tab). No report issue or report comment is written. Through the API, read the job log; or run the script locally (below).

- **Hourly, mode `changes`** (`FLOW_REPORT_MODE=changes`): computes only the flow metrics and breaches (no role-skip table) and writes the current breaches (WIP over the cap, aging, blocked or unlabelled items, items waiting on the owner), or "clear", every run. Cheap on runners: no issue-comment scan, one short job.
- **Owner notice (mode `changes` only):** each PR or issue that has waited on the owner for over `Owner wait hours` (default 2) gets one comment that mentions the `STAGE_BOT_OWNERS` logins, so it reaches them as a notification. A hidden marker with the start of the wait stops repeats; only a marker in a `github-actions[bot]` comment counts. A new wait is told again. For a green PR to `main`, the wait starts at its latest check completion, so a re-run of the checks starts a new one. A failed post is a warning and the next hour tries again.
- **Monday, mode `full`** (the default): the whole report below. Kept only because it carries the role-skip table, which the hourly run does not compute.
- **Triggers:** `workflow_dispatch` (input `mode`), the hourly `schedule` (`17 * * * *`) and the Monday one. The hourly cron is a backup only, because GitHub schedules are unreliable and can skip or delay runs. Any external scheduler (for example a CronJob that calls `workflow_dispatch` with `mode=changes`) can drive the hourly run instead; nothing in Botvaerk depends on one. `concurrency: flow-report` (no cancel) keeps two of these runs from overlapping; each PR report has its own group.

## Where a change waits
`python3 scripts/flow_report.py --pr <N>` prints the minutes of each phase of merged PR N: build (first commit to PR opened), review (opened to the last passing QA report), hand-over (that report to the label `merge:ready`), merge (label to merged). It also prints the number of QA reports and the minutes in which the checks `repo checks` or `gitleaks` were running on the final head (idle time before a re-run does not count). `n/a` means it cannot be measured. It only reads.

The workflow runs it on every PR merged into `main`; read it on the run page. A merge made with `GITHUB_TOKEN` starts no workflow, so no report then. The Monday report has the median and p85 of each phase over the PRs merged in the last 7 days, and names the largest.

## What the full report does
Every Monday a scheduled workflow reads all issues and issue comments, runs a fixed list of checks and writes the report to the run page. The table lists, per role, how many issues skipped the artifact and which ones:

| Role | Artifact checked | Due from |
|---|---|---|
| Discovery | Problem & Premise Brief | `stage:ready` |
| Spec | spec, acceptance criteria | `stage:build` |
| Test plan | test plan | `stage:build` |
| Gate owner | a gate into Build that passed (stubs, fenced text, the unedited template verdict line, comments by non-members and WAIVED not by an owner do not count; CONCERNS counts as passed per gate.md; a later FAIL cancels) | `stage:build` |
| Reviewer | a `Self-check:` line (the stamp format) | `stage:validate` |
| QA | a `QA by:` line; a gate into Validate that passed | `stage:validate` |
| Flow manager | closed below the minimum stage unless the latest gate passed (or an owner set `gate:waived`); missing `stage:` label | any |
| Metadata | GitHub Type, assignee | any |

It also shows the net lines (added minus removed, from the merged PRs of the last 7 days) so a week that only adds code is visible, issues per stage, and names the biggest gap. The checks look for headings or line starts the playbooks prescribe (a passing mention in prose does not count; fenced code is ignored) (see `plugins/botvaerk/skills/factory/references/gate.md` and the `qa`, `spec` skills); if a project uses other words, change the `CHECKS` list in the script (a project copy, or a Botværk PR if it is generic).

## Flow metrics and policy breaches
Below the role table the report adds a flow section (computed by `toolkit/botvaerk_checks/lib/flow.py`, policy: `plugins/botvaerk/skills/flow/references/flow-policies.md`). It reads open issues and issues closed in the last 90 days with their label events (one events call per issue, comments for open ones) and the number of queued Actions runs (needs `actions: read`, left out without it). It shows PR-based cycle time p50/p85/p95 and throughput per week (merged PRs, not issues), WIP against the cap (issues), blocked days per reason and the waiting-on-owner counter with its oldest age, then lists each breach: no class label, blocker without reason or owner, over target age and not parked, parked without reason, more than one expedite, WIP over the cap. Age counts from the first `stage:build` (else `stage:ready`) label event. Any open PR or issue that has waited on the owner (`STAGE_BOT_OWNERS`) for over 2 hours is a breach, one line per item without its age: a non-draft PR (bot authors such as Dependabot and PRs labelled `merge:ready`, which wait on the merge bot, excluded) with a review requested from an owner or that targets `main` (the owner's merge) with green checks, an issue labelled `blocked:waiting-on-owner`. Numbers: profile section `Flow policy` (defaults without it). The script imports the toolkit from `../toolkit` next to it, so the workflow's botvaerk checkout must contain it; without it the section is left out with a warning.

## Add it to a project
1. Copy `flow-report.yml.example` to `.github/workflows/flow-report.yml`; pin both SHAs.
2. Set `STAGE_BOT_OWNERS`, `FLOW_REPORT_CLOSE_MIN_STAGE` (last stage in real use) and optionally `FLOW_REPORT_SINCE` so old issues from before the rules do not drown the signal.
3. Run it once by hand (`workflow_dispatch`), or locally: `GITHUB_REPOSITORY=<owner/repo> GITHUB_TOKEN=<token> python3 scripts/flow_report.py` prints the report (in the default mode `full` it only reads from GitHub; mode `changes` also posts the owner notices).

## Safety
`issues: write` and `pull-requests: write` (only for the owner notice on an issue or a PR; no title or issue text goes into it), plus `checks: read` and `contents: read` (add `actions: read` for the runner queue). No third-party action beyond checkout; the only network is the GitHub API. Issue text is only searched for headings; none of it is copied into the report except issue numbers.

## Monthly cleanup (separate job)
`.github/workflows/reusable-monthly-cleanup.yml` (caller: `monthly-cleanup.yml.example` here) opens ONE issue "Monthly cleanup <YYYY-MM>" on the 1st with the dead paths and stale phrases from context-lint (doctor already runs per PR; waiver and duplicate-check detection is a follow-up). A tool that failed shows as "Not checked, see the workflow log". Permissions: `contents: read` and `issues: write` only. The check step has no token in its environment but shares the job with the token step and runs the caller's own default-branch code. It skips while an open or this month's issue exists.

## Limits
Issues closed as done count as due for every check up to Validate, whatever their label says. Pull requests are read for the net-lines figure, the flow metrics and the change waits only (the PR evidence checks belong to the stage-gates check). Report issues written by earlier versions (title "Flow report ...") are left out of the statistics; you can close them.

A heading found means the artifact exists, not that it is good; reviewers and the `self-check` judge quality. The stage bot (`docs/stage-bot/`) shares the gate rules but this script ships alone, so it carries a small copy of them.
