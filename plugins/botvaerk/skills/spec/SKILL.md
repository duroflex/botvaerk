---
name: spec
description: "Spec writer playbook for the Ready stage. Use when an issue has a chosen solution and needs a spec: user story, testable acceptance criteria, out of scope, non-functional needs and a test plan, before any code."
---

# Spec playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.
Messages to the owner open with the tag 🧭 Product (see `factory/references/role-tags.md`).

Stage: **Ready**. Hat: Spec writer, working with `ux`, `architect` and `compliance`.
In: an issue with an approved Problem & Premise Brief. Out: a **Spec** comment (template in `factory/references/artifacts.md`).

## Steps
1. **Read the Problem & Premise Brief** and the issue, nothing else from New. Keep its non-goals in Out of scope and answer its shift-left flags in Non-functional. If it is not approved, or you would need to ask what New should have answered, send it back to New.
2. **Write the user story:** who, what, why.
3. **Write acceptance criteria.** Each one must be **measurable by a program**: an automated test, or a metric with a number and threshold, with a pass or fail result. Name the test or metric in the criterion. **A threshold or target the owner stated is used exactly as given**; never loosen or tighten it, and take any change back to the owner. No "fast" or "nice"; use numbers and examples. For UX or other subjective points, write a measurable proxy (task completes in N steps, a11y check passes, p95 under N ms). **UX and tone are the one exception:** such a criterion passes Ready when it names a **written rubric** (the criteria, each answerable yes or no, in the Spec or the design system) and states that a reviewer other than the author checks it against the rubric and records the verdict per rubric line; a rubric check is still evidence, not a feeling. Anything else subjective moves to a note outside the criteria. Each must also be provable empirically: its proof is evidence from a real run or measurement (pasted output, metric value, log), never an assertion or reading the code. A criterion no program can check or run is rewritten, or the Spec is not Ready.
4. **Write out of scope.** What this issue will not do, so the PR stays small.
5. **Add non-functional needs:** security, privacy, compliance, ops and SLO, performance. Ask `devsecops` and `compliance` for theirs. Every dimension gets an answer, even "none, because...".
5a. **AI feature?** Put the line `Areas: ai` in the issue body (multi-user data: `Areas: multi-tenant`; the checks skip without it). Add the guardrail record (`guardrails` skill): all six layers, each item done or considered-and-not-done. Eval cases become acceptance criteria. Multi-user data? Add the tenant isolation answer (`architect` dimensions) and a cross-user authorization criterion.
6. **Write the test plan:** what is tested, at which level, with which data (synthetic only).
7. **Add UX notes and a design sketch** (`ux` skill) for user-facing work.
8. **Check size.** If it cannot be one small PR, split it into issues.
9. **New tech?** Hand the question to `architect`; link the ADR in the spec.
10. Post the Spec and ask the owner to approve (one decision card). On the owner's yes, post the gate comment, move to `stage:build` and start the Build plan in the same run; do not ask again.

## Exit checklist (Definition of Ready)
- [ ] User story
- [ ] Acceptance criteria, each measurable by a program (named test or metric, threshold, pass/fail) and provable by real run evidence; a UX or tone criterion instead names a written rubric a reviewer checks
- [ ] Out of scope
- [ ] Non-functional needs answered (security, privacy, compliance, ops and SLO)
- [ ] Guardrail record for an AI feature; tenant isolation answer for a multi-user system
- [ ] Test plan
- [ ] UX notes and sketch, if user-facing
- [ ] ADR link, if new tech
- [ ] Small enough for one PR

## Extend it
A project adds its own `spec` skill (spec style, extra sections, domain rules) and lists it in the profile under "Project skills".

## Considered and not done
- **Writing the plan and code steps:** that is the Build plan. The spec says what and why, not how.
- **Specs committed as files:** they go stale; the issue is the record.
- **Story points:** no estimate ceremony. Size is "one small PR or split".
