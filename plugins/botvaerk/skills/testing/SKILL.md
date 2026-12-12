---
name: testing
description: "Testing playbook. Use when writing a test plan, choosing the level of a test (unit, integration, end to end), writing tests first, reviewing tests, checking that CI runs each level, or deciding who tests what and in which agent."
---

# Testing playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (test commands, CI job names, models).

## Levels
| Level | What it proves | Runs | Owner |
|---|---|---|---|
| **Unit** | One function or class behaves, with its neighbours faked. Fast, no network. | every commit, in CI | Developer |
| **Integration** | Two or more real parts work together (code and database, service and queue, API and client). | every PR, in CI | Developer |
| **End to end (e2e)** | The whole system does what a user needs, in the test environment, against an acceptance criterion. | in Build as scripts, in Validate by QA | QA |

Every acceptance criterion must be measurable by a program: a test, or a metric with a threshold and a pass or fail. Each is proven by evidence from a real run (pasted output, metric value, log), never by assertion or reading the code. Express UX or subjective points as a measurable proxy (task completes in N steps, a11y check passes). **UX and tone are the one exception:** such a criterion passes Ready when it names a **written rubric** (the criteria, each answerable yes or no, in the Spec or the design system) and states that a reviewer other than the author checks it against the rubric and records the verdict per rubric line; a rubric check is still evidence, not a feeling. Anything else subjective is a note outside the criteria.

A threshold or target the owner set is used exactly as stated in tests and metrics. Changing it (even by a few points to make a run pass) goes back to the owner, who decides.

## Platform to e2e tool
No single default; the project profile picks the tool. Tools are named here only as options.
| Platform | Options | Note |
|---|---|---|
| Web, PWA | Playwright | Runs in CI browsers. |
| Native mobile (cross-platform) | Maestro, Appium | Needs emulators, simulators or a device farm. |
| Android | Espresso (Appium or Maestro also work) | Runs on emulators. |
| iOS | XCUITest (Appium or Maestro also work) | iOS needs macOS runners; plan the CI cost. |

Pick the lowest level that can fail for the reason you care about. Data is synthetic only, at every level.

## Who does what
1. **Spec writer** (Ready): the test plan names the **level per acceptance criterion** and the synthetic data it uses.
2. **Developer** (Build): writes unit and integration tests, **tests first**. A bug fix starts with a test that fails. Writes e2e scripts for the criteria and keeps them in the repo.
3. **Reviewer** (Build): the tests match the test plan, and each would fail if the code were wrong (check by breaking the code or reading the assertion). Also checks that the mutation and property results are present, that the threshold is the one from the profile or owner, and that every listed invariant is encoded and passes.
4. **DevSecOps** (Build, CI): a CI job exists and runs for each level. "CI green" means the named test jobs in the profile ("Test jobs in CI") passed, not just that the build finished.
5. **QA** (Validate): owns e2e against the acceptance criteria. **Reuses the Build e2e scripts** instead of retesting by hand; automates what repeats and keeps manual time for exploring.
6. **Operate:** every incident adds a regression test at the lowest level that reproduces it.

## Authorization tests (multi-user systems)
Integration level: for every endpoint, query and tool that takes an ID or returns a list, a test with two synthetic users proves user B cannot read, change or count user A's data, and that the user ID in the request body is ignored in favour of the token. Add a test that the database row-level security alone blocks an unscoped query. For AI features, guard evals live at the same levels (`guardrails` skill).

## Mutation and property tests (Build gate)
- **Mutation tests:** a tool changes the code in small ways; each change a test run fails to catch is a surviving mutant, which is a weak test. Run on the changed code. Fix the test, not the threshold.
- **Property tests:** a tool generates many inputs and checks a rule that must hold for all of them. Use where the input space is large (parsing, money, dates, permissions).
- The pass threshold comes from the profile or the owner; never invent one. If none is set, ask the owner and record the answer.
- Tool-agnostic: the profile names the tool for the language.

## Invariant hunt (Build)
1. List the implicit invariants of the changed code: what must always be true (totals add up, no negative balance, round trip returns the input, a user sees only their own data).
2. Encode each as a property test or an assertion.
3. A counterexample is a bug: file it, add a failing test, fix the code.
4. Formal proofs only for small, critical pieces (for example a permission check or a state machine); not as a general practice.

## QA is independent
QA runs in a **separate agent or thread** from the one that wrote the code, and on **a different model where the project has more than one**. Whoever wrote the code shares its blind spots. See the `qa` skill. The only exception is a diff the engine check `build.ready-means-ready` itself measures as trivial (at most 10 lines, 1 file, no protected path), which may carry `QA: self-check (trivial)`. The engine checks `ready.test-plan`, `build.pr-evidence` and `validate.qa-report` fail a PR without a test plan that names a level per criterion, without evidence, or without an independent QA report. The `test-report` script prints tests per level (the CI job to level map is the profile's "Test jobs in CI map": a fenced json block such as `{"unit": ["checks"], "integration": [], "e2e": []}`) and QA status per merged PR. When CI runs on `pull_request` only (the merge commit has no check runs) or the checks run inside the release workflow, pass `--run-id N` so the report reads that run's jobs (`checks / checks` matches a mapped `checks`); without it a head commit with no check runs is listed under Gaps.

## Exit checks
- [ ] Each acceptance criterion is program-measurable (test or metric with threshold), proven by pasted real run output; a UX or tone criterion is checked by a reviewer against its written rubric, verdict per line
- [ ] Test plan names a level and data per acceptance criterion
- [ ] Tests at each level named in the plan pass in CI
- [ ] Bug fix has a test that failed first
- [ ] Each level has a CI job listed in the profile, and in its "Test jobs in CI map"
- [ ] Mutation and property tests ran on the changed code and meet the threshold from the profile or owner
- [ ] Invariant hunt done: each invariant encoded as a property test or assertion, no open counterexample
- [ ] E2E tool chosen by the profile for the platform

## Extend it
A project adds its own `testing` skill (frameworks, fixtures, coverage floors, flaky-test policy) and lists it in the profile under "Project skills".

## Considered and not done
- **Coverage percentage as a gate:** it measures lines run, not behaviour proven. A project may set a floor; Botværk does not.
- **Developer also does e2e sign-off:** same blind spots; QA signs off.
- **E2E for everything:** slow and flaky; use it for acceptance criteria, lower levels for the rest.
- **Formal proofs everywhere:** costly; only for small critical pieces.
- **One default e2e tool:** platforms differ; the profile picks.
- **Real data in tests:** never; synthetic only.
