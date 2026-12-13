# Release report

A plain-words report for the person who approves a release PR (for example `next` to `main`) without reading code. It checks outcomes and QA, so the report puts the doubts first. Standard library only, read-only: it only sends GET requests.

```
PYTHONPATH=toolkit python3 -m botvaerk_release report --repo owner/name --prs 12,15,19 [--config .botvaerk/config.json]
```

Token: `GITHUB_TOKEN` or `GH_TOKEN`, else `gh auth token`. From Python: `facts = botvaerk_release.gather(api, numbers, cfg)`, `md = botvaerk_release.render(facts, cfg)`, `cfg = load_config(path)`. `api` is the `botvaerk_merge_bot.Api` client (or anything with `get`, `paged` and `repo`).

## What it reads

Per PR 4 GETs: the PR, its comments, its files, the check runs of its head SHA. Per distinct closed issue 2 more (the issue, and `/issues/{n}/parent`, a 404 is fine). The PRs to list are the caller's job (for example the `Merge pull request #N` commits of `main...next`, keeping those whose base is `next`).

- **Kind:** a sync title, else the conventional-commit prefix, else the `claude/<type>-` branch type. `feature`, `fix`, `chore` (docs, CI, tests...) or `sync`. An unknown type counts as a feature, so nothing is hidden.
- **Outcome:** the issue named by `Closes #N` in the body. Its parent issue title, else its milestone, else the issue title. No issue: "Other changes".
- **QA:** the newest comment with `### QA report`: `QA by: <thread> | <model>`, `Built by: <thread> | <model>` (also read from the PR body), `Reviewed head: <sha>`, `Verdict: PASS|FAIL`.
- **Checks:** per check run name, the newest run that was not skipped decides. A skipped-only check counts as "did not run".
- **Mutation score:** `mutation_regex` over the title and summary of the check runs.

## The report

0. **One line on top:** `N changes · F for users · QA: passed/needed passed · checks: all green / k red`.
1. **Needs your attention.** A PR is listed for: no QA report, QA FAIL, QA by the same model as the builder, builder model not stated, QA on an older commit, a required check red, not run or still running, an explicit waiver, a reverted (and not undone in this release) or not merged PR. Sync PRs from main (title or head branch) are never listed: they carry no changes of their own. With none: "Nothing needs your attention: every change has a passing independent QA and green checks."
2. **What changes for users.** Features, then fixes, grouped by outcome. Chores, docs, CI and syncs fold into one count with a `<details>` list.
3. **Quality evidence.** One row per PR: QA verdict and model, then one column per entry of `checks` (✅ passed, ❌ failed, ⚠️ required but did not run or still running, – not required and not run). Sync PRs are not listed.
4. **Effort.** PR counts by kind, median and longest time from opened to merged, reverted count, one line for syncs, and "PR #N was tried and undone in this release" when a PR and its `Revert` PR (title starts with Revert and mentions #N) are both in the list.
5. **After deploy, watch.** One line per PR that touches `risky_paths` (files in a `<details>`), explicit waivers, reverted PRs. Never syncs.

## Config

Key `release_report` in the caller's `.botvaerk/config.json`. Every key is optional; an unknown key or a wrong type is an error.

| Key | Default | Meaning |
|---|---|---|
| `checks` | `{"tests": "tests", "mutation": "mutation", "security": "security", "merge gate": "merge-gate"}` | column label to check run name |
| `required_checks` | `["tests", "security", "merge gate"]` | labels that must be green on the PR head |
| `mutation_regex` | `mutation score[: ]+(\d+)%` | first group is the score |
| `revert_labels` | `["next:reverted"]` | labels that mean reverted |
| `waiver_labels` | `["risk:accepted"]` | labels shown as waivers |
| `waiver_texts` | `[]` | texts in the PR body or comments that count as an explicit acceptance (a stated "nothing changed" reason is not one) |
| `accepted_risk_files` | `[]` | a PR that adds lines to one of these files counts as accepting a risk |
| `sync_head_branches` | `["main"]` | PRs from these head branches are syncs |
| `risky_paths` | `["deploy/", ".github/", "security/"]` | path prefixes to watch after deploy |
| `chore_types` | `chore, docs, ci, test, build, style, refactor` | prefixes that are not user-visible |
| `sync_title_regex` | `^(?:\w+(?:\([^)]*\))?:\s*)?(sync\|merge)\b` | titles of bot sync PRs |
| `qa_exempt_kinds` | `["sync"]` | kinds that need no QA report |

PR titles, labels and comments are untrusted text: they are cleaned (no HTML, no `@mentions`, no table breaks) and never evaluated.
