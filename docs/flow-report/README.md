# Weekly flow report: a script says what each role skipped

Role audit 2026-12-10: flow reviews had run 0 times, because the review lived only in the `flow` skill. This is the script that does the collecting; the Flow manager (an agent) only reads it and files the one improvement.

Files (not part of the plugin): `scripts/flow_report.py` (self-contained, standard library only), `scripts/test_flow_report.py`, and `flow-report.yml.example` here.

## What it does
Every Monday a scheduled workflow reads all issues and issue comments, runs a fixed list of checks and posts one comment (per ISO week; a re-run edits it) on the pinned issue "Flow report" (created and pinned on first run; pinning is best effort). The table lists, per role, how many issues skipped the artifact and which ones:

| Role | Artifact checked | Due from |
|---|---|---|
| Discovery | Problem & Premise Brief | `stage:ready` |
| Spec | spec, acceptance criteria | `stage:build` |
| Test plan | test plan | `stage:build` |
| Gate owner | a gate into Build that passed (stubs, fenced text, the unedited template verdict line, comments by non-members and WAIVED not by an owner do not count; CONCERNS counts as passed per gate.md; a later FAIL cancels) | `stage:build` |
| Reviewer | a `Self-check:` line (the stamp format) | `stage:validate` |
| QA | a `QA by:` line; a gate into Validate that passed | `stage:validate` |
| Flow manager | closed below the minimum stage unless the latest gate passed (or an owner set `gate:waived`); missing `stage:` label | any |
| Metadata | GitHub Type, `area:` label, assignee | any |

It also shows the net lines (added minus removed, from the merged PRs of the last 7 days) so a week that only adds code is visible, issues per stage, and names the biggest gap. The checks look for headings or line starts the playbooks prescribe (a passing mention in prose does not count; fenced code is ignored) (see `plugins/botvaerk/skills/factory/references/gate.md` and the `qa`, `spec` skills); if a project uses other words, change the `CHECKS` list in the script (a project copy, or a Botværk PR if it is generic).

## Add it to a project
1. Copy `flow-report.yml.example` to `.github/workflows/flow-report.yml`; pin both SHAs.
2. Set `STAGE_BOT_OWNERS`, `FLOW_REPORT_CLOSE_MIN_STAGE` (last stage in real use) and optionally `FLOW_REPORT_SINCE` so old issues from before the rules do not drown the signal.
3. Run it once by hand (`workflow_dispatch`), or locally: `GITHUB_REPOSITORY=<owner/repo> GITHUB_TOKEN=<token> python3 scripts/flow_report.py --dry-run` prints the report and sends nothing.

## Safety
`issues: write`, `pull-requests: read` and `contents: read` only. No third-party action beyond checkout; the only network is the GitHub API. Issue text is only searched for headings; none of it is copied into the report except issue numbers.

## Monthly cleanup (separate job)
`.github/workflows/monthly-cleanup.yml` (caller: `monthly-cleanup.yml.example` here) opens ONE issue "Monthly cleanup <YYYY-MM>" on the 1st: context-lint findings, doctor failures, waivers that match no check or inventory step, scripts nothing names. A tool that failed shows as "Not checked, see the workflow log". Permissions: `contents: read` and `issues: write` only; the check step has no token in its environment, and the project check code it runs is the caller's own default-branch code (it shares the job with the token step). It skips while an open or this month's issue exists.

## Limits
Issues closed as done count as due for every check up to Validate, whatever their label says. Pull requests are read only for the net-lines figure (the PR evidence checks belong to the stage-gates check). The report comment is only edited when the bot wrote it.

A heading found means the artifact exists, not that it is good; reviewers and the `self-check` judge quality. The stage bot (`docs/stage-bot/`) shares the gate rules but this script ships alone, so it carries a small copy of them.
