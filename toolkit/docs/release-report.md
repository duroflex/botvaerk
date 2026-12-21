# Release report

A plain-words report for the person who approves a release PR (for example `next` to `main`) without reading code. It checks outcomes and QA, so the report puts the doubts first. Standard library only, read-only: it only sends GET requests.

```
PYTHONPATH=toolkit python3 -m botvaerk_release report --repo owner/name --prs 12,15,19 [--config .botvaerk/config.json]
```

Token: `GITHUB_TOKEN` or `GH_TOKEN`, else `gh auth token`. From Python: `facts = botvaerk_release.gather(api, numbers, cfg)`, `md = botvaerk_release.render(facts, cfg)`, `cfg = load_config(path)`. `api` is the `botvaerk_forge.HttpApi` client (or anything with `get`, `paged` and `repo`).

## What it reads

Per PR 4 GETs (+1 when it has a trusted QA report: the PR's commit list, which GitHub cuts off at 250 commits; a QA head beyond that is read as "older", the safe side): the PR, its comments, its files, the check runs of its head SHA. Per distinct closed issue 2 more (the issue, and `/issues/{n}/parent`, a 404 is fine). The PRs to list are the caller's job (for example the `Merge pull request #N` commits of `main...next`, keeping those whose base is `next`).

- **Kind:** `sync` only if the PR comes from this same repo and its head branch is the default branch (`sync_head_branches`, default `main`). A fork's `main` and a title such as "Sync main into next" do not make a sync: such a PR is judged like any other (a hand-made sync PR shows as missing QA). Otherwise the conventional-commit prefix, else the `claude/<type>-` branch type: `feature`, `fix` or `chore` (docs, CI, tests...). Only `feature_types` (default `feat`, `feature`) are features; `security_types` (default `sec`, `security`) are listed for users under "Security fixes"; an unknown or missing type is `other` and is listed for users under "Other changes", never silently as a feature.
- **Outcome:** the issue named by `Closes #N` in the body. Its parent issue title, else its milestone, else the issue title. No issue: "Other changes".
- **QA:** the newest `### QA report` comment by a trusted author (`author_association` in `qa_trusted_associations`, default OWNER, MEMBER, COLLABORATOR; others are ignored): `QA by: <thread> | <model>`, `Built by: <thread> | <model>`, `Reviewed head: <sha>`, and a verdict line `Verdict: PASS|FAIL` or `Overall: PASS|FAIL` (the canonical QA template uses `Overall:`, `Verdict:` is accepted as an alias, also by the merge gate; bold, bullets and quotes are fine). The verdict word comes first on the line, so `PASS (2 minor)` and `PASS with minors` are PASS. A comment with no usable verdict line, with `CONCERNS`, with the template placeholder, or with several verdict lines that disagree (the merge gate calls that INVALID) is "QA report has no verdict". The builder model is read from the PR body `Built by:` first, else from the QA comment. Models are compared by family (fable, opus, sonnet, haiku) and version, so `Opus 5.5` and `claude-opus-5-5` are the same; same family with equal or missing versions is the same model. A builder line may name several models (`Sonnet 5.5 / Opus 5.5`): QA is the same model if it matches any of them. An unknown family is "can't tell if independent".
- **Freshness (is the QA still about this code?).** With `Reviewed head:` the answer comes from the commit tree, never from dates. From the PR commit list (sha and parents) the report takes the commits reachable from the reviewed commit: those are what QA saw. Any one-parent commit in the list that is not among them is new, so QA is stale. A two-parent commit is a merge of the base branch, and ignored, only when at least one of its parents is outside the PR commit list (it came from the base); when both parents are in the list, the side it merges in is walked like any other commit, so a merge of another branch after QA is caught. A reviewed commit that is not in the list (for example beyond the 250 cap) cannot be confirmed: stale ("QA looked at an older version of the code"). Without `Reviewed head:` the report can only guess from dates: QA is flagged "done before the last change" when it is older than the newest one-parent commit date, or older than the earliest check run of the head SHA by more than 2 minutes (runners queue) while the head commit is itself a one-parent commit (a proxy for the push time). That guess can miss a commit made shortly before QA and pushed shortly after it, or one that is followed by a base merge. So a report without `Reviewed head:` shows "version not stated" in the QA cell of the Quality table (not in Needs your attention); the plugin QA template asks for the line.
- **Checks:** per check run name, only `success` passes. `skipped` and `stale` mean "did not run" (a skipped run does not replace an older real result while `ignore_skipped_runs` is true). `neutral`, `cancelled`, `timed_out`, `action_required` and `failure` are not passed.
- **Mutation score:** `mutation_regex` over the title and summary of the check runs.

## The report

0. **One line on top:** `N changes · F for users · QA: passed/needed passed · checks: all green / k not green` (not green: failed, did not run or still running). Undone changes (see Effort) are not counted as for users.
1. **Needs your attention.** A PR is listed for: no QA report, QA FAIL, a QA report by an untrusted account only, QA without `QA by:` or without a verdict, QA by the same model as the builder or an unclear model, QA on an older commit or done before the last change, a required check red, not run or still running, an explicit waiver, a reverted (and not undone in this release) or not merged PR. Syncs skip only the QA requirement and the checks in `sync_exempt_checks`: any other red or missing required check on a sync is listed. With none: "Nothing needs your attention: every change has a passing independent QA and green checks."
2. **What changes for users.** Features (not those undone in this release, nor their revert PR), then fixes, grouped by outcome; then "Security fixes" and "Other changes" (unknown prefixes). Chores, docs, CI and syncs fold into one count with a `<details>` list.
3. **Quality evidence.** One row per PR: QA verdict and model, then one column per entry of `checks` (✅ passed, ❌ failed, ⚠️ required but did not run or still running, – not required and not run). Syncs are not listed (the legend line under the table explains merge gate, mutation and waiver in plain words).
4. **Effort.** PR counts by kind, median and longest time from opened to merged, reverted count, one line for syncs, and one line "PR #N was tried and undone in this release (reverted by #M)" when a PR and its `Revert` PR are both in the list. Both leave the feature list and the PR kind counts.
5. **After deploy, watch.** One line per PR that touches `risky_paths` (files in a `<details>`), explicit waivers, reverted PRs. Never syncs. A revert PR pairs with N, even without the label, only by its title `Revert "<title of N>"`, its body `Reverts #N` / `This reverts #N` / `This reverts commit <merge sha of N>`, or a PR whose title or body says "revert" and writes 7 or more hex characters that start N's merge commit SHA ("Reverts the throwaway test (merge eef658f)"); any other mention of #N does not pair. A merged PR with "revert" in its title that pairs with nothing is listed in Needs your attention as "a revert that doesn't say what it undoes".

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
| `sync_head_branches` | `["main"]` | PRs from these head branches of the same repo are syncs (the only way to be a sync) |
| `risky_paths` | `["deploy/", ".github/", "security/"]` | path prefixes to watch after deploy |
| `feature_types` | `["feat", "feature"]` | prefixes that are features; any other unknown prefix is "Other changes" |
| `security_types` | `["sec", "security"]` | prefixes listed for users as "Security fixes" |
| `chore_types` | `chore, docs, ci, test, build, style, refactor` | prefixes that are not user-visible |
| `qa_exempt_kinds` | `["sync"]` | kinds that need no QA report |
| `sync_exempt_checks` | `["merge-gate"]` | checks (name or label) a sync need not pass |
| `qa_trusted_associations` | `["OWNER", "MEMBER", "COLLABORATOR"]` | whose QA comments count |
| `ignore_skipped_runs` | `true` | a skipped run does not replace an older real result |

PR titles, labels and comments are untrusted text: they are cleaned (no HTML, no `@mentions`, no table breaks) and never evaluated.
