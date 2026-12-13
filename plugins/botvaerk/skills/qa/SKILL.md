---
name: qa
description: "QA playbook for the Validate stage. Use to check that a change works end to end in the test environment against the acceptance criteria, record a verdict per criterion with evidence, and turn every bug into a failing test and an issue."
---

# QA playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (test environment, simulated users).
Messages to the owner open with the tag 🔍 QA (see `factory/references/role-tags.md`).

Stage: **Validate**. Hat: QA. A different hat than the developer, and **a separate agent or thread** from the one that wrote the code, on **a different model where the project has more than one** (`testing` skill).
QA runs for **real changes**. A change the check measures as trivial (at most 10 changed lines, 1 file, no protected path; engine check `build.ready-means-ready`) may instead carry the comment `QA: self-check (trivial)`; the author's word that it is trivial does not count.

In: an open PR running in the test environment, or the merged PR on `main`, and its Spec.
Out: a **QA report** comment (template in `factory/references/artifacts.md`).

## Trigger
When the PR is ready and CI is green, the **Build thread must ask the coordinator for a separate QA thread on another model** and hand it the issue and PR. It does not run QA itself. The QA thread runs the steps below and **posts the report** as a comment on the issue. The `validate.qa-report` engine check (with `ready.test-plan` and `build.ci-green`) fails the PR until that report exists and is independent.

**QA never QA's its own work.** Same thread, or same model, as the one that built it is a FAIL of the gate, even if every criterion passes.

Required fields, parsed by the script (case-insensitive, thread and model separated by `|`):
- `Built by: <thread> | <model>` in the issue body or the Build plan comment.
- `QA by: <thread> | <model>` in the QA report. Thread and model must **both** differ from `Built by:`.

## Steps
0. **Check independence.** You are not the agent or thread that wrote this code. If you are, stop and ask for a fresh one; use another model if the project has several.
1. **Read the Spec.** The acceptance criteria and the test plan's levels are the test list. Reuse the Build e2e scripts rather than testing by hand. The e2e tool per platform is in the `testing` skill; the profile picks it, there is no default.
2. **Deploy** to the test environment from the profile. Note the version.
3. **Run each criterion** as an automated check, end to end, the way a user would. Use synthetic data only. The verdict comes only from observed output of a real run, not from feel, assertion or reading the code. A criterion with no test or metric is sent back to Ready, not judged by hand.
4. **Record a verdict per criterion:** PASS or FAIL, with the evidence pasted (real output, metric value, log line, screenshot); no evidence means no PASS.
5. **Try the edges:** empty, wrong input, slow, repeat, no access.
5a. **Cross-user authorization tests** (multi-user systems): with two synthetic users, user B asking for user A's data by ID, list or search gets "not found" or "forbidden" and no data, on every endpoint and tool that takes an ID. These are plain authorization tests with pasted results. For AI features, run the guardrail evals (`guardrails` skill).
6. **Run the regression checks** for the area. For a refactor or deletion (`factory/references/clean-code.md`): a test must exist that fails if the behaviour broke, and the removed code had no remaining callers (search output).
7. **Simulated users** (if the profile has them) may walk the flow to find confusing spots. Their findings are leads, not proof.
8. **Every bug** becomes a failing test and a new issue (type Bug).
9. **Judge borderline cases** carefully; when unsure, mark CONCERNS with an issue, or FAIL.
10. Post the QA report and the gate comment, using exactly this template. The first line starts the comment. One table row per acceptance criterion, with the id (`AC1`) as written in the test plan, a verdict `PASS` or `FAIL`, and pasted evidence that is not empty. `Overall: PASS` only when every row is PASS.

```
### QA report (#<issue>)
Environment and version:
| Acceptance criterion | Verdict (PASS / FAIL) | Evidence (pasted real output, metric, log) |
|---|---|---|
| AC1 | PASS | <pasted output> |
| AC2 | FAIL | <pasted output> |
Bugs filed: #...
Regression checks:
Overall: <PASS or FAIL, one word>
QA by: <thread> | <model>
Reviewed head: <full sha of the PR head you checked>
```

After posting the report, re-run the stage gates: the `qa-report` gate only turns green once the report exists, so a run made earlier (at PR open) stays red until it is run again. The CI workflow should also trigger on `issue_comment` (a new '### QA report' comment) so the gate re-runs by itself; until it does, re-run it by hand. `Overall: CONCERNS` does not pass: file the issues, then post PASS or FAIL.

## Exit checklist (Validate)
- [ ] Run by a separate agent or thread than the developer, on a different model; `QA by:` differs from `Built by:` in both thread and model
- [ ] Report matches the template, so `validate.qa-report` passes
- [ ] Verdict per acceptance criterion, from observed program output, pasted per criterion
- [ ] Bugs filed, each with a failing test
- [ ] Regression checks pass
- [ ] User-facing work: `a11y` scan of the running app and the manual checks pass (`a11y` skill)
- [ ] No open FAIL

A FAIL goes back to Build with the reason. PASS moves to Deliver on its own.

## Extend it
A project adds its own `qa` skill (test slot, end-to-end scripts, personas, baselines) and lists it in the profile under "Project skills".

## Considered and not done
- **QA fixing the bugs:** it files them; Build fixes them.
- **Testing against real data:** never; synthetic only.
- **Manual-only checks:** automate what repeats; manual is for exploring.
