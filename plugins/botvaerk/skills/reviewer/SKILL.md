---
name: reviewer
description: "Reviewer playbook for the Build stage. Use for the pre-merge review of a PR by a fresh agent that did not write it: check the diff against the spec for bugs, security, personal data and the dimensions checklist."
---

# Reviewer playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.
Messages to the owner open with the tag 🛠 Dev (see `factory/references/role-tags.md`).

Stage: **Build**. Hat: Reviewer. Run it as a **fresh sub-agent** with no memory of writing the code.
In: an open PR, its Spec and Build plan. Out: review comments on the PR. The author fixes or explains each.

## Steps
0. **Branch policy** (`branching` skill): the CI checks "branch policy" and "repo checks" cover name, `Closes #N` and the evidence block; read their result instead of redoing them. Check by eye only what they cannot: size under about 400 lines and that the pasted evidence is real.
1. **Read the Spec first,** then the diff. Judge the diff against the acceptance criteria, not against taste.
2. **Does it do what the Spec says?** Every criterion is machine-measurable and its test or metric exists (a UX or tone criterion instead has a written rubric and a per-line verdict from a reviewer other than the author); flag any that is not. Reject any claim of "works" or "done" with no pasted run evidence (output, metric, log); assertion or code reading is not proof. Every criterion has code and that test or run. Nothing extra (scope creep).
2a. **Smaller and clean** (`factory/references/clean-code.md`): could this be smaller? What does it replace or remove, and is the `Removes / replaces` line true? SOLID and repo conventions; no abstraction without a second use.
3. **Correctness:** edge cases, errors, concurrency, wrong assumptions. Run the tests yourself when you can.
4. **Tests:** would they fail if the code were wrong? A bug fix has a test that failed first.
5. **Security:** secrets, input handling, access, new dependencies (`devsecops` has the detail; its `references/security-review.md` has the checklist by area). Each security finding gives severity, evidence, fix and the proof that would close it; "confirmed" only with pasted output.
6. **Personal data and compliance:** new data, logs, retention, the Spec's compliance answers.
7. **Dimensions checklist:** new volume, namespace, secret, component? An accepted ADR must exist. See the `architect` skill.
7a. **AI and tenants:** for an AI feature, the diff matches the Spec's guardrail record (`guardrails` skill) and no item is missing; for multi-user data, user ID comes from the token only, every query is scoped, and cross-user tests exist.
8. **"Considered and not done":** is it written down for what was skipped?
9. **Proof:** is pasted output in the PR, not just a green build?
10. **New checks and gates:** if the PR adds a CI check, scan or gate, the description says so plainly and why it is there. Flag it if not; a gate nobody was told about reads as an unexplained change.
11. **Operator steps** listed, if the change needs any.
12. Post findings ranked high, medium, low, each with file and line and what to do. Say "no findings" if there are none.

## Rules
- Findings are advisory. The author answers each: fixed, or why not.
- The reviewer does not edit the code.
- Be specific and short. Praise nothing, explain every finding.

## Exit checklist items (Build)
- [ ] Review done by a fresh agent
- [ ] Every finding answered by the author
- [ ] User-facing change: the `a11y` automated check is present and green (`a11y` skill)

## Extend it
A project adds its own `reviewer` skill (house style, extra checks) and lists it in the profile under "Project skills".

## Considered and not done
- **The author reviewing their own work:** blind to own mistakes. A fresh agent is the check.
- **Blocking on style:** use linters; review is for meaning (design and size are meaning).
- **Reviewer fixes the code:** it breaks the separation of hats.
