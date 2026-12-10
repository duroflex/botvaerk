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
| Gate owner | a real gate comment (stage bot stubs do not count; WAIVED only counts from an owner) | `stage:build` |
| Reviewer | self-check stamp | `stage:validate` |
| QA | QA report with `QA by:`; Validate gate verdict PASS or WAIVED | `stage:validate` |
| Flow manager | closed below the minimum stage without PASS/WAIVED gate; missing `stage:` label | any |
| Metadata | GitHub Type, `area:` label, assignee | any |

It also shows issues per stage and names the biggest gap. The checks look for the headings the playbooks prescribe (see `factory/references/gate.md` and the `qa`, `spec` skills); if a project uses other words, change the `CHECKS` list in the script (a project copy, or a Botværk PR if it is generic).

## Add it to a project
1. Copy `flow-report.yml.example` to `.github/workflows/flow-report.yml`; pin both SHAs.
2. Set `STAGE_BOT_OWNERS`, `FLOW_REPORT_CLOSE_MIN_STAGE` (last stage in real use) and optionally `FLOW_REPORT_SINCE` so old issues from before the rules do not drown the signal.
3. Run it once by hand (`workflow_dispatch`), or locally: `GITHUB_REPOSITORY=<owner/repo> GITHUB_TOKEN=<token> python3 scripts/flow_report.py --dry-run` prints the report and sends nothing.

## Safety
`issues: write` and `contents: read` only. No third-party action beyond checkout; the only network is the GitHub API. Issue text is only searched for headings; none of it is copied into the report except issue numbers.

## Limits
A heading found means the artifact exists, not that it is good; reviewers and the `self-check` judge quality. The stage bot (`docs/stage-bot/`) shares the gate rules but this script ships alone, so it carries a small copy of them.
