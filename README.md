# Botværk

[![PR: Checks](https://github.com/duroflex/botvaerk/actions/workflows/pr-checks.yml/badge.svg)](https://github.com/duroflex/botvaerk/actions/workflows/pr-checks.yml)
[![licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-blue.svg)](LICENSE)

**A software factory for building software with AI agents, from idea to operation.**

Every piece of work is an issue that moves through six stages. Each role has a playbook that tells the agent how to work. Every rule that a script can check has a script behind it. You make the few decisions that are expensive to undo. The agent does the rest and leaves proof.

It rests on one lesson:

> **A rule that only lives in a prompt is not followed.**

Stage rules were first written as text in a playbook. An audit later found 26 of 28 closed issues stuck halfway, and none had been delivered. A longer instruction file does not fix that, because the agent can still skip it. So Botværk turns rules into checks, runs them in CI (the server that tests every change) and checks that they really ran.

## See it catch a sloppy pull request in 60 seconds

No install, no token. Python 3 and its standard library are enough.

```bash
git clone https://github.com/duroflex/botvaerk
cd botvaerk/toolkit
python3 -m botvaerk_checks run --event local --stage build --fixture ../docs/demo/sloppy-pr.json
```

The made-up pull request is what an agent likes to open when nobody watches: no plan, no proof, the wrong issue closed. This is real output, shortened to six of the rows that fail:

| check | owner | status | findings |
|---|---|---|---|
| build.changelog-fragment | developer | FAIL | branch names issue #12 but the PR adds no fragment changelog.d/12-<topic>.md |
| build.plan | developer | FAIL | post a plan comment with a 'Built by:' line on the linked issue before building |
| build.pr-closes | developer | FAIL | branch names issue #12, so the PR description must contain 'Closes #12'; PR closes #15 but the branch names #12; one PR closes one issue |
| build.pr-evidence | developer | FAIL | PR description needs a 'How it was verified' section with real run output (pasted test or command output) |
| build.pr-replaces | developer | FAIL | PR description needs a 'Removes / replaces:' line saying what this change removes or replaces (or 'Nothing, because ...') |
| build.review-stamps | compliance | FAIL | post a '### Security check' comment with a PASS or FAIL line; post a '### Compliance check' comment with a PASS or FAIL line |

The run ends with `41 checks, 8 failed`. In CI that is a red pull request, and the agent fixes it before you look.

## How it works

```mermaid
flowchart LR
    N[New<br/>problem and premise] -->|you pick the solution| R[Ready<br/>spec and test plan]
    R -->|you approve the spec| B[Build<br/>code, proof, review]
    B -->|merge| V[Validate<br/>independent QA]
    V -->|PASS| D[Deliver<br/>release and rollback]
    D -->|you allow production| O[Operate<br/>targets and incidents]
    O -.->|every incident becomes a new issue| N
```

- **One agent, many roles.** Claude loads the playbook for the role it is playing, such as product owner, developer or security.
- **Independent checks.** A fresh agent reviews the code. QA (the tester) should be a different model from the one that built it.
- **Proof, not "looks fine".** Each acceptance criterion needs pasted output from a real run.
- **A change cannot loosen its own rules.** The checks read their rules from the branch you merge into, not from the pull request.
- **Four decisions stay yours:** which solution, which spec, what merges to `main` and what ships to production. An optional merge bot can merge tested pull requests for you.

More in [how it works](docs/how-it-works.md). What has really run in this repository is on the [proof page](docs/proof.md).

## What is in the box

| Part | What it does |
|---|---|
| `botvaerk` plugin | The playbooks, and `/botvaerk:setup`, which asks a few questions and writes your project profile |
| `botvaerk-guard` plugin | Blocks commits and pushes to protected branches, forced pushes, bad branch names and merges by agents |
| Check engine (`toolkit/`) | Read-only checks for every stage, plus `doctor`, which checks a project against what it says about itself |
| Stage bot | Moves issues between stages and reopens an issue that closes without passing its checklist |
| Merge bot | Merges `claude/*` pull requests into `main` after checks, independent QA and a test merge are green |
| Reusable workflows | Ready-made CI jobs that your repository calls |

## Quick start

In Claude Code:

```
/plugin marketplace add duroflex/botvaerk#release
/plugin install botvaerk@botvaerk
/botvaerk:setup
```

`#release` gives you the released version; without it you get `main`, which holds changes that are not released yet.

Then ask: *"Take issue #1 through the factory."* The [quick start](docs/quick-start.md) goes from an empty repository to a first merged pull request.

## Who it is for

**Yes, if** you want to ship serious software with Claude doing most of the work: specs before code, small pull requests, security and privacy looked at early, tested releases.

**No, if** you want a prototype by tonight. Botværk is thorough on purpose.

## What it runs on

The plugins are made for Claude Code. The core of the checks and bots is ready for other code platforms, but GitHub is the only plug-in, so GitHub is what works today.

Versions follow semantic versioning from 1.0: a breaking change gets a new first number. [`toolkit/surface.json`](toolkit/surface.json) lists what you can rely on. Pin your workflows to the commit of a release. To update from an older version, see [migrate](docs/migrate.md).

## Licence and contributions

The licence is [Apache 2.0](LICENSE): you may use, copy and change Botværk. Contributions are by invitation only. You may open an [issue](https://github.com/duroflex/botvaerk/issues), but there is no promise of an answer. Botværk collects no data ([privacy](PRIVACY.md)).

## The name

*Botværk* is northern Danish slang for "robot stuff". Here the robot stuff is AI agents.

## Docs

[Quick start](docs/quick-start.md), [how it works](docs/how-it-works.md), [why it works this way](docs/why.md), [proof](docs/proof.md), [all docs](docs/README.md). Botværk draws on others' work; the sources are listed in [why](docs/why.md).
