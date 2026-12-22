# Botværk

[![PR: Checks](https://github.com/duroflex/botvaerk/actions/workflows/pr-checks.yml/badge.svg)](https://github.com/duroflex/botvaerk/actions/workflows/pr-checks.yml)
[![licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-blue.svg)](LICENSE)

**Your agents write code faster than you can review it. Botværk makes them prove it first.**

Botværk is a software factory for Claude Code: a plugin with a playbook per role, plus a Python check toolkit (standard library only) that runs in GitHub Actions. Every piece of work is a GitHub issue that moves through six stages, with a playbook per role, a gate between stages and a script behind every rule a script can check. You make the few decisions that are expensive to undo. Everything else runs without you, and leaves evidence.

It is built on one lesson, learned the hard way:

> **A rule that only lives in a prompt is not followed.**

In the private project Botværk grew out of, the stage rules were first prose in a playbook. An audit found 26 of 28 closed issues stuck at Build or Ready, and none had reached Deliver. A longer CLAUDE.md does not fix that: it costs tokens every session and the agent can still skip it. So Botværk turns rules into checks, wires the checks into CI, and then checks that the checks really ran.

## See it catch a sloppy PR in 60 seconds

No install, no token, no dependencies. Python 3 and the standard library only.

```bash
git clone https://github.com/duroflex/botvaerk
cd botvaerk/toolkit
python3 -m botvaerk_checks run --event local --stage build --fixture ../docs/demo/sloppy-pr.json
```

The fixture is a pull request the way an unsupervised agent likes to open one: no plan, no proof, the wrong issue closed. Real output, shortened to six of the seven rows that fail:

| check | owner | status | findings |
|---|---|---|---|
| build.changelog-fragment | developer | FAIL | branch names issue #12 but the PR adds no fragment `changelog.d/12-<topic>.md` |
| build.plan | developer | FAIL | post a plan comment with a 'Built by:' line on the linked issue before building |
| build.pr-closes | developer | FAIL | branch names issue #12, so the PR description must contain 'Closes #12'; PR closes #15 but the branch names #12; one PR closes one issue |
| build.pr-evidence | developer | FAIL | PR description needs a 'How it was verified' section with real run output (pasted test or command output) |
| build.pr-replaces | developer | FAIL | PR description needs a 'Removes / replaces:' line saying what this change removes or replaces (or 'Nothing, because ...') |
| build.review-stamps | compliance | FAIL | post a '### Security check' comment with a PASS or FAIL line; post a '### Compliance check' comment with a PASS or FAIL line |

`31 checks, 7 failed`, exit code 1. Wired into CI ([quick start](docs/quick-start.md), step 5) that is a red PR, and the agent fixes it before you ever look.

## How it works

```mermaid
flowchart LR
    N[New<br/>problem and premise] -->|you pick the solution| R[Ready<br/>spec and test plan]
    R -->|you approve the spec| B[Build<br/>code, proof, review]
    B -->|merge| V[Validate<br/>independent QA]
    V -->|PASS| D[Deliver<br/>release and rollback]
    D -->|you authorise prod| O[Operate<br/>SLOs and incidents]
    O -.->|every incident becomes a new issue| N
```

1. **One agent, many hats.** Claude loads the playbook for the role it is playing (product, UX, developer, architect, DevSecOps, compliance, QA, flow). No swarm to babysit, one line of accountability.
2. **Independence where it counts.** The reviewer is a fresh agent that did not write the code. QA runs in a separate thread on a different model, and for `claude/*` PRs into the bases in `merge_gate.qa_bases` the merge gate refuses one whose QA report does not name a different model than the build.
3. **Proof over green builds.** Every acceptance criterion needs pasted output from a real run. "Looks fine" is not evidence.
4. **The PR is data, never rules.** Config, waivers and project checks are read from the base commit, so a pull request cannot loosen the rules it is judged by.
5. **Every rule must be alive.** A decision is done only when its check exists, is wired into a workflow, has run for real, and the link to that run is posted where the decision was made.
6. **You hold four gates.** Which solution, which spec, what merges to `main`, what ships to prod. If you turn on the merge bot, it lands tested, QA-passed agent PRs on `main` and you still merge the protected paths. Between them the factory carries on by itself.

More in [docs/how-it-works.md](docs/how-it-works.md).

## Proof, not promises

Botværk is built with Botværk, in this repository, in public. Twelve days in (figures from 2026-12-12, each one checkable):

| What | Figure | Where to check |
|---|---|---|
| Pull requests merged | 98, of which 94 into `main` | [merged PRs](https://github.com/duroflex/botvaerk/pulls?q=is%3Apr+is%3Amerged) |
| GitHub Actions runs | 2,990 | [Actions](https://github.com/duroflex/botvaerk/actions) |
| Checks in the engine | 47, one file and one owner role each | `toolkit/botvaerk_checks/checks/` |
| Tests | 1,304 for the engine and 253 for the scripts, run on every PR | [PR: Checks](https://github.com/duroflex/botvaerk/actions/workflows/pr-checks.yml) |
| Git guard tests | 37, run locally (not in CI yet) | [docs/contributing.md](docs/contributing.md) |
| Engine checks this repository's own CI runs | 1 of 47 (`build.base-allowed`); the rest run in a private project | [docs/proof.md](docs/proof.md) |
| Third-party dependencies in the toolkit | 0 | `toolkit/README.md` |

Three real moments worth a click:

- **QA said FAIL five times.** The "every rule must be alive" change was built by one model and tested by another. The final QA report records five failed rounds, every finding fixed, and a pass on the sixth. [The QA report on PR 191](https://github.com/duroflex/botvaerk/pull/191#issuecomment-7650522119).
- **The stage bot reopened an issue** that was closed without a passing gate. [Its comment on issue 190](https://github.com/duroflex/botvaerk/issues/190#issuecomment-7650581992).
- **The merge bot refused a test PR, then merged it.** It refused while the checks were red and the PR was a draft, and merged after the checks went green and independent QA passed. [PR 150](https://github.com/duroflex/botvaerk/pull/150).

The full list, with what is live and what is not yet, is in [docs/proof.md](docs/proof.md).

## What is in the box

| Part | What it does |
|---|---|
| `botvaerk` plugin | 18 skills (one per role or job) and `/botvaerk:setup`, which interviews you and writes the project profile |
| `botvaerk-guard` plugin | A hook that blocks commits and pushes to protected branches, plain `--force`, bad branch names, merges by agents and, opt-in through a git `pre-push` hook, pushes of unlisted files at the repo root or of secrets, personal data and private issue titles |
| Check engine (`toolkit/`) | 47 deterministic, read-only checks for every stage, plus `doctor`, which checks a project against its own declaration |
| Stage bot | Moves issues between stages and reopens an issue that closes without a passing gate |
| Merge bot | Lands small agent PRs (`claude/*`) on `main` only when checks and independent QA are green and a test merge passed, so you do not have to merge forty small ones by hand |
| Reusable workflows | Branch policy, the check engine on PRs, `doctor`, housekeeping, branch cleanup and monthly cleanup. The stage bot and the weekly flow report ship as workflow files to copy |

## Quick start

In Claude Code:

```
/plugin marketplace add duroflex/botvaerk
/plugin install botvaerk@botvaerk
/botvaerk:setup
```

Then ask: *"Take issue #12 through the factory."*

Claude reads the issue, attacks the premise, and comes back with a brief and a recommendation. You pick. It writes the spec. You approve. It builds, proves, reviews and tests, and you get a PR that is green, conflict-free and QA-passed.

The step by step guide, including CI checks and the guard, is [docs/quick-start.md](docs/quick-start.md).

## Who it is for

**Yes, if** you want to ship something close to enterprise grade with Claude doing most of the work: specs before code, small PRs, ADRs, security and privacy checked early, tested releases, SLOs in operation.

**No, if** you want a prototype by tonight. Botværk is deliberately thorough, and the thoroughness is the product.

**You need** a GitHub repository and the `gh` CLI. Kubernetes and GitOps are needed only for the `deploy` playbook and the environment and sandbox references.

## Status

Young and moving fast: the first commit was on 2026-11-30. In this repository the branch, changelog and secret checks run on every PR, the stage bot runs on every push to `main` and when an issue is opened, reopened or closed, and the merge bot (trunk mode) runs when the checks complete, plus a poll every 10 minutes, and lands only PRs labelled `merge:ready`. The full check engine, the merge bot flows and the guard are in daily use in a private project, where the runs cannot be linked. Some newer parts are shipped but not wired here yet, and one is still on a branch. [docs/proof.md](docs/proof.md) says exactly which, with no rounding up.

## The name

*Botværk* is northern Danish slang for "robot stuff", in the spirit of *gratværk* and *skiværk*. Here the robot stuff is agentic AI.

## Docs

- [Quick start](docs/quick-start.md): install, set up, first issue, CI checks, the guard
- [How it works](docs/how-it-works.md): stages, gates, roles, the trust boundary, the merge bot
- [Why it works this way](docs/why.md): the design choices and what we chose not to do
- [Proof and status](docs/proof.md): real runs, live parts, roadmap
- [Contributing](docs/contributing.md): how to send a change and run the tests
- [All docs](docs/README.md)

## Standing on shoulders

Botværk draws on Anthropic's AI-native SDLC playbook, the BMAD method (gate verdicts), GitHub Spec Kit, the Kanban Guide, Google's SRE book, gstack and pstack. Links are in [docs/why.md](docs/why.md).

Licence: Apache 2.0, see [LICENSE](LICENSE). Privacy: no data collected, see [PRIVACY.md](PRIVACY.md). Questions and ideas: [issues](https://github.com/duroflex/botvaerk/issues).
