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

Every acceptance criterion must be measurable by a program: a test, or a metric with a threshold and a pass or fail. Each is proven by evidence from a real run (pasted output, metric value, log), never by assertion or reading the code. Express UX or subjective points as a measurable proxy (task completes in N steps, a11y check passes), or keep the human-judgment part as a note outside the criteria.

A threshold or target the owner set is used exactly as stated in tests and metrics. Changing it (even by a few points to make a run pass) goes back to the owner, who decides.

Pick the lowest level that can fail for the reason you care about. Data is synthetic only, at every level.

## Who does what
1. **Spec writer** (Ready): the test plan names the **level per acceptance criterion** and the synthetic data it uses.
2. **Developer** (Build): writes unit and integration tests, **tests first**. A bug fix starts with a test that fails. Writes e2e scripts for the criteria and keeps them in the repo.
3. **Reviewer** (Build): the tests match the test plan, and each would fail if the code were wrong (check by breaking the code or reading the assertion).
4. **DevSecOps** (Build, CI): a CI job exists and runs for each level. "CI green" means the named test jobs in the profile ("Test jobs in CI") passed, not just that the build finished.
5. **QA** (Validate): owns e2e against the acceptance criteria. **Reuses the Build e2e scripts** instead of retesting by hand; automates what repeats and keeps manual time for exploring.
6. **Operate:** every incident adds a regression test at the lowest level that reproduces it.

## Authorization tests (multi-user systems)
Integration level: for every endpoint, query and tool that takes an ID or returns a list, a test with two synthetic users proves user B cannot read, change or count user A's data, and that the user ID in the request body is ignored in favour of the token. Add a test that the database row-level security alone blocks an unscoped query. For AI features, guard evals live at the same levels (`guardrails` skill).

## QA is independent
QA runs in a **separate agent or thread** from the one that wrote the code, and on **a different model where the project has more than one**. Whoever wrote the code shares its blind spots. See the `qa` skill.

## Exit checks
- [ ] Each acceptance criterion is program-measurable (test or metric with threshold), proven by pasted real run output
- [ ] Test plan names a level and data per acceptance criterion
- [ ] Tests at each level named in the plan pass in CI
- [ ] Bug fix has a test that failed first
- [ ] Each level has a CI job listed in the profile

## Extend it
A project adds its own `testing` skill (frameworks, fixtures, coverage floors, flaky-test policy) and lists it in the profile under "Project skills".

## Considered and not done
- **Coverage percentage as a gate:** it measures lines run, not behaviour proven. A project may set a floor; Botværk does not.
- **Developer also does e2e sign-off:** same blind spots; QA signs off.
- **E2E for everything:** slow and flaky; use it for acceptance criteria, lower levels for the rest.
- **Real data in tests:** never; synthetic only.
