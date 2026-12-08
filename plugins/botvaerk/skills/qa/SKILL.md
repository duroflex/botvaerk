---
name: qa
description: "QA playbook for the Validate stage. Use to check that a change works end to end in the test environment against the acceptance criteria, record a verdict per criterion with evidence, and turn every bug into a failing test and an issue."
---

# QA playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (test environment, simulated users).

Stage: **Validate**. Hat: QA. A different hat than the developer, and **a separate agent or thread** from the one that wrote the code, on **a different model where the project has more than one** (`testing` skill).
In: an open PR running in the test environment, or the merged PR on `main`, and its Spec.
Out: a **QA report** comment (template in `factory/references/artifacts.md`).

## Steps
0. **Check independence.** You are not the agent or thread that wrote this code. If you are, stop and ask for a fresh one; use another model if the project has several.
1. **Read the Spec.** The acceptance criteria and the test plan's levels are the test list. Reuse the Build e2e scripts rather than testing by hand. The e2e tool per platform is in the `testing` skill; the profile picks it, there is no default.
2. **Deploy** to the test environment from the profile. Note the version.
3. **Run each criterion** as an automated check, end to end, the way a user would. Use synthetic data only. The verdict comes only from observed output of a real run, not from feel, assertion or reading the code. A criterion with no test or metric is sent back to Ready, not judged by hand.
4. **Record a verdict per criterion:** PASS or FAIL, with the evidence pasted (real output, metric value, log line, screenshot); no evidence means no PASS.
5. **Try the edges:** empty, wrong input, slow, repeat, no access.
5a. **Cross-user authorization tests** (multi-user systems): with two synthetic users, user B asking for user A's data by ID, list or search gets "not found" or "forbidden" and no data, on every endpoint and tool that takes an ID. These are plain authorization tests with pasted results. For AI features, run the guardrail evals (`guardrails` skill).
6. **Run the regression checks** for the area.
7. **Simulated users** (if the profile has them) may walk the flow to find confusing spots. Their findings are leads, not proof.
8. **Every bug** becomes a failing test and a new issue (type Bug).
9. **Judge borderline cases** carefully; when unsure, mark CONCERNS with an issue, or FAIL.
10. Post the QA report and the gate comment.

## Exit checklist (Validate)
- [ ] Run by a separate agent or thread than the developer, on a different model where there is more than one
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
