---
name: qa
description: "QA playbook for the Validate stage. Use to check that a change works end to end in the test environment against the acceptance criteria, record a verdict per criterion with evidence, and turn every bug into a failing test and an issue."
---

# QA playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (test environment, simulated users).
Messages to the owner open with the tag 🔍 QA (see `factory/references/role-tags.md`).

Stage: **Validate**. Hat: QA. A different hat than the developer, and **a separate agent or thread** from the one that wrote the code, on **a different model where the project has more than one** (`testing` skill). Start a QA sub-agent with the [reviewer brief](../flow/references/briefs.md).
QA runs for **real changes**, sized by tier (next section). The author's word that a change is trivial does not count; the check measures it.

In: an open PR running in the test environment, or the merged PR on `main`, and its Spec.
Out: a **QA report** comment on the PR (template in `factory/references/artifacts.md`).

## QA tier and model
The tier is derived by script (engine check `validate.qa-tier`, function `lib/qa_tier.py`), never by the author. The one table:

| Tier | Change | QA |
|---|---|---|
| low | every changed file is on the project's `low_risk_paths` (`.botvaerk/config.json`, base branch), none risky or protected | none; a report that says FAIL still blocks |
| trivial | at most 10 changed lines, 1 file, no protected path (`build.ready-means-ready`) | the author's comment `QA: self-check (trivial)` |
| light | docs, small, low risk | separate thread on Haiku or Sonnet |
| deep | workflows, tokens or secrets, security, gate and check scripts, ADRs, protected paths, over 400 changed lines | separate thread on Opus |

Independence still holds: `QA by:` differs from `Built by:` in thread and model. So: Sonnet builds a light change, QA on Haiku. A deep change needs Opus QA; if it was built on Opus, a separate Sonnet QA passes `validate.qa-tier` instead (Haiku and Opus QA fail there). Never QA a deep change on a lower model to save cost.

Process rule: avoid mixed-model builds. If the orchestrating thread must edit, a builder subagent applies the change instead. Never rewrite or hide a `Built by:` line to pass a gate. When several models did build, list every one as its own `Built by:` line: QA must differ from all of them in thread and model, and on a deep diff `validate.qa-tier` then accepts the strongest family that did not build (builders Opus and Sonnet: Haiku or Fable), with a finding that names the weaker-than-ideal trade-off.

## Trigger
The Build thread only makes the PR ready (CI green); it does not ask a coordinator for QA and does not run it. A workflow (`.github/workflows/merge-qa-queue.yml`) labels a ready, non-trivial, non-low PR with no passing independent QA report `qa:needed` plus `qa:tier-light` or `qa:tier-deep`, and `qa:done` once it has one. The `validate.qa-report` engine check (with `ready.test-plan` and `build.ci-green`) fails the PR until the report exists and is independent (a low change needs none).

### Pickup by label
The labels and tier are deterministic CI. The QA itself needs a Claude session (no paid API in Actions). Cheapest: one scheduled QA session (or any idle QA thread) whose exact first step is the search `gh api -X GET search/issues -f q='repo:OWNER/REPO is:pr is:open label:qa:needed'` (REST). Empty: stop at once, spending nothing more. Otherwise pick the model by the tier label, run the Steps, post the report as a comment on the PR (the workflow only runs for PR comments; the engine reads PR and issue comments); the workflow flips the label. Resolve the thread when the report is posted.

**QA never QA's its own work.** Same thread, or same model, as the one that built it is a FAIL of the gate, even if every criterion passes.

Required fields, parsed by the script (case-insensitive, thread and model separated by `|`):
- `Built by: <thread> | <model>` in the issue body, the PR body or the Build plan comment.
- `QA by: <thread> | <model>` in the QA report. Thread and model must **both** differ from `Built by:`.

## Steps
0. **Check independence.** You are not the agent or thread that wrote this code. If you are, stop and ask for a fresh one; use another model if the project has several.
1. **Read the Spec.** The acceptance criteria and the test plan's levels are the test list. Reuse the Build e2e scripts rather than testing by hand. The e2e tool per platform is in the `testing` skill; the profile picks it, there is no default.
2. **Deploy** to the test environment from the profile. Note the version.
3. **Run each criterion** as an automated check, end to end, the way a user would. Use synthetic data only. The verdict comes only from observed output of a real run, not from feel, assertion or reading the code. A criterion with no test or metric is sent back to Ready, not judged by hand.
4. **Record a verdict per criterion:** PASS or FAIL, with the evidence pasted (real output, metric value, log line, screenshot); no evidence means no PASS.
5. **Try the edges:** empty, wrong input, slow, repeat, no access.
5-silent. **Probe silent empties.** For any script that reports "nothing found" or "all green": make its data source raise (rate limit, 5xx, timeout, malformed reply) and check it says so instead of returning an empty result. Also check state read once before a loop that can change it mid-run. Paste the failing fake-error run.
5a. **Cross-user authorization tests** (multi-user systems): with two synthetic users, user B asking for user A's data by ID, list or search gets "not found" or "forbidden" and no data, on every endpoint and tool that takes an ID. These are plain authorization tests with pasted results. For AI features, run the guardrail evals (`guardrails` skill).
6. **Run the regression checks** for the area. For a refactor or deletion (`factory/references/clean-code.md`): a test must exist that fails if the behaviour broke, and the removed code had no remaining callers (search output).
7. **Simulated users** (if the profile has them) may walk the flow to find confusing spots. Their findings are leads, not proof.
8. **Every bug** becomes a failing test and a new issue (type Bug).
9. **Judge borderline cases** carefully; when unsure, mark CONCERNS with an issue, or FAIL.
10. Post the QA report and the gate comment, using exactly this template. The first line starts the comment. One table row per acceptance criterion, with the id (`AC1`) as written in the test plan, a verdict that is exactly `PASS` or `FAIL` (not `PASS (partly)` or `PASS / FAIL`), and pasted evidence that is not empty. Exactly one row per criterion, anywhere in the report (a row quoted from an older report, also in a code block, counts), and no row for a criterion the issue does not have. An issue with acceptance criteria but no test plan needs a row for each of them. `Overall: PASS` only when every row is PASS.

```
### QA report (#<issue>)
Environment and version:
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence (pasted real output, metric, log) |
|---|---|---|
| AC1 | PASS | <pasted output> |
| AC2 | FAIL | <pasted output> |
Bugs found: <#N for each bug filed, or none>
Regression checks:
Overall: <PASS or FAIL, one word>
QA by: <thread> | <model>
Reviewed head: <full sha of the PR head you checked>
```

The merge gate applies the same row rules as `validate.qa-report`: a report with `Overall: PASS` but no rows, or a row that breaks the rules in step 10, fails the merge. So does a PR that names an issue (branch number or `Closes #N`) the gate cannot read, a 404 included. This one template is accepted by `validate.qa-report`, the merge gate (`Verdict:` works there as an alias for `Overall:`) and the release report. `python3 -m botvaerk_checks lint-qa-report <comment-file>` checks all of them, so lint before posting; add `--issue-file` and `--pr-body-file` (the `Built by:` line) to check independence too. Recurring first-pass failures, each now an engine check:
- [ ] bare `@mentions` wrapped in backticks (`build.no-bare-mentions`)
- [ ] actions pinned to commits that are on the other repo's main (`build.pin-on-main`)
- [ ] `Built by:` line present (`build.built-by`)
- [ ] QA report template exact (`validate.qa-report`)
- [ ] branch name rule (`build.branch-name`)
- [ ] caller job grants the permissions the reusable workflow needs (`build.workflow-permissions`)
- [ ] tier matches the QA model (`validate.qa-tier`)

After posting the report, re-run the stage gates: the `qa-report` gate only turns green once the report exists, so a run made earlier (at PR open) stays red until it is run again. The CI workflow should also trigger on `issue_comment` (a new '### QA report' comment) so the gate re-runs by itself; until it does, re-run it by hand. `Overall: CONCERNS` does not pass: file the issues, then post PASS or FAIL.

## Exit checklist (Validate)
- [ ] Run by a separate agent or thread than the developer, on a different model; `QA by:` differs from `Built by:` in both thread and model
- [ ] Report matches the template, so `validate.qa-report` passes
- [ ] Verdict per acceptance criterion, from observed program output, pasted per criterion
- [ ] Bugs filed, each with a failing test
- [ ] Regression checks pass
- [ ] User-facing work: `a11y` scan of the running app and the manual checks pass (`a11y` skill)
- [ ] No open FAIL

A FAIL goes back to Build with the reason, and QA runs `scripts/learning_ledger.py record --trigger qa-fail ...` for it (factory skill, "Learning at the point of failure"). The Build thread runs `select` before the retry. PASS moves to Deliver on its own.

## Extend it
A project adds its own `qa` skill (test slot, end-to-end scripts, personas, baselines) and lists it in the profile under "Project skills".

## Considered and not done
- **Testing against real data:** never; synthetic only.
- **Manual-only checks:** automate what repeats; manual is for exploring.
