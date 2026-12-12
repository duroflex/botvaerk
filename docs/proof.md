# Proof and status

Botværk asks agents for evidence, so it owes you the same. Everything on this page links to something you can open. Figures were read from this repository on 2026-12-12.

One limit, said up front: Botværk also runs a private product repository every day. Those runs cannot be linked, so this page counts only what happened here, in public.

## The numbers

| What | Figure | Check it |
|---|---|---|
| First commit | 2026-11-30 | [commit history](https://github.com/duroflex/botvaerk/commits/main) |
| Pull requests merged | 98, of which 94 into `main` | [merged PRs](https://github.com/duroflex/botvaerk/pulls?q=is%3Apr+is%3Amerged) |
| GitHub Actions runs | 2,990 | [Actions](https://github.com/duroflex/botvaerk/actions) |
| Checks in the engine | 47 | `python3 -m botvaerk_checks list` in `toolkit/` |
| Engine and flow tests, on every PR | 1,304 | `python3 -m unittest discover -s toolkit/tests -t toolkit` |
| Script tests, on every PR | 253 | `python3 -m unittest discover -s scripts` |
| Git guard tests | 37, run locally (not in CI yet) | run `python3 -m unittest` in `plugins/botvaerk-guard/hooks` |
| Toolkit release | 0.3.0 | [tag run](https://github.com/duroflex/botvaerk/actions/runs/48968127913) |
| Third-party dependencies in the toolkit | 0 | Python standard library only |

## Real runs

### Independent QA failed a change five times before it passed, by its own report

[PR 191](https://github.com/duroflex/botvaerk/pull/191) added the "every rule must be alive" checks. It was built by one model and tested by another, in a separate thread. The final [QA report](https://github.com/duroflex/botvaerk/pull/191#issuecomment-7650522119) records that rounds one to five returned FAIL, that every finding was fixed and that the sixth round passed. It names both models and lists what is still open. The five earlier rounds are not on GitHub themselves; the report is the record of them.

The same pattern on [PR 194](https://github.com/duroflex/botvaerk/pull/194): a [first QA report](https://github.com/duroflex/botvaerk/pull/194#issuecomment-7650021816) that fails criteria, then a [second one](https://github.com/duroflex/botvaerk/pull/194#issuecomment-7650097691) on the fixed head, which passes.

A builder that marks its own homework would have shipped round one.

### The stage bot reopened an issue that skipped its gate

Issue 190 was closed by a merge without a passing gate comment. The stage bot [reopened it and said why](https://github.com/duroflex/botvaerk/issues/190#issuecomment-7650581992), then opened the [gate stub for Validate](https://github.com/duroflex/botvaerk/issues/190#issuecomment-7650582214).

Why this bot exists: an audit of the private project, which had the stage rules only as prose, found 26 of 28 closed issues sitting at Build or Ready, and none had reached Deliver. That figure comes from a private repository, so you cannot check it. The rule is now a script. The story is in [stage-bot/README.md](stage-bot/README.md).

### The merge bot refused, then merged

[PR 150](https://github.com/duroflex/botvaerk/pull/150) was a throwaway PR to prove the bot. In order:

1. The checks were red, so the PR was [converted to draft](https://github.com/duroflex/botvaerk/pull/150#issuecomment-7603148569) with the failing runs named.
2. An [independent QA report](https://github.com/duroflex/botvaerk/pull/150#issuecomment-7603202045) said PASS.
3. The bot [refused to merge](https://github.com/duroflex/botvaerk/pull/150#issuecomment-7603241190) because the PR was still a draft.
4. Once it was ready and green, the bot merged it. The PR shows `github-actions[bot]` as the merger.

### The release candidate flow shipped these docs, once

This page first reached `main` through the batch and release candidate flow, on 2026-12-12:

1. The docs PR passed independent QA and the merge bot merged it into a batch branch ([PR 202](https://github.com/duroflex/botvaerk/pull/202)).
2. The [first cut](https://github.com/duroflex/botvaerk/actions/runs/48992393593) refused the batch: its sub-issue was open, because the stage bot had reopened it for closing without a passing gate.
3. With the gate posted by the QA role, the [second cut](https://github.com/duroflex/botvaerk/actions/runs/48992683056) opened [PR 206](https://github.com/duroflex/botvaerk/pull/206) into `rc/2026-12-12`, and the merge bot merged it.
4. The [rc build](https://github.com/duroflex/botvaerk/actions/runs/48992781970) ran the plugin checks and repo tests on the rc commit and published the [pre-release](https://github.com/duroflex/botvaerk/releases/tag/rc-2026-12-12).
5. The owner merged the one release PR, [PR 207](https://github.com/duroflex/botvaerk/pull/207).

It is one run, and it was not clean. On the release PR one check, `repo checks`, was [red](https://github.com/duroflex/botvaerk/actions/runs/48992855880): the PR description the rc flow writes has no "How it was verified" section, which that check requires. It did not block the merge, because only `branch policy` is required on `main`. The bug is filed as [issue 215](https://github.com/duroflex/botvaerk/issues/215). That was the flow's only run. The same day the owner chose the simpler next flow for this repository, with one integration branch in place of batch and rc branches, and the rc flow is being removed ([PR 222](https://github.com/duroflex/botvaerk/pull/222)).

### The next flow landed its first PR

[PR 223](https://github.com/duroflex/botvaerk/pull/223) was the first change to go through `next`. The bot converted it to draft while its merge gate was red, an independent QA report was posted, and `github-actions[bot]` then landed it on `next`. The bot also opened the release PR from `next` to `main` by itself ([PR 230](https://github.com/duroflex/botvaerk/pull/230)); merging that one stays with the owner. One landing is a start, not a track record.

### A rule with a receipt

This repository's first declared rule is "no stacked PRs". Its entry in `.botvaerk/rules.json` names the check that enforces it (`build.base-allowed`), the decision ([PR 103](https://github.com/duroflex/botvaerk/pull/103)) and a [real green run](https://github.com/duroflex/botvaerk/actions/runs/48960368786).

## What is live, and what is not

No rounding up. "Live here" means it runs in this repository and you can see the runs.

| Part | Status | Evidence or note |
|---|---|---|
| Six stages, 18 skills, `/botvaerk:setup` | Live | `plugins/botvaerk/` |
| Git guard hook | Shipped; used in the private project | Blocks protected branches, plain `--force`, bad names, agent merges; its 37 tests are run locally, not in CI yet |
| Check engine, 47 checks | Partly live here | [repo checks](https://github.com/duroflex/botvaerk/actions/workflows/repo-checks.yml) runs the engine's tests and one check, `build.base-allowed`, on every PR. The other 46 run in the private project, not here |
| Branch policy, changelog fragments, secret scan | Live here | Several hundred green runs each in [Actions](https://github.com/duroflex/botvaerk/actions) |
| Stage bot | Live here | [stage bot runs](https://github.com/duroflex/botvaerk/actions/workflows/stage-bot.yml) |
| Merge bot with batch branches | Live here | [merge bot runs](https://github.com/duroflex/botvaerk/actions/workflows/botvaerk-merge-bot.yml), PR 150 |
| Independent QA report | Live here | PR 191, PR 194. The [merge gate](https://github.com/duroflex/botvaerk/actions/workflows/botvaerk-merge-gate.yml) enforces it for `claude/*` PRs into batch branches. It compares the model named on the `Built by:` line with the one on the `QA by:` line; it cannot prove who wrote the report. The engine check `validate.qa-report` is shipped but not wired here |
| Role tags | Live as a convention | In the skills and the self-check. No engine check enforces it; the `factory` skill records that as considered and not done |
| Release candidate flow (`rc/*`) | Retired after one full run | It shipped these docs on 2026-12-12 (see above), with one red check on the release PR ([issue 215](https://github.com/duroflex/botvaerk/issues/215)). This repository then moved to the next flow, and the rc flow is being removed ([PR 222](https://github.com/duroflex/botvaerk/pull/222)) |
| Next flow (one integration branch, tested merges, auto-revert) | Live here since 2026-12-12 | The bot landed its first PR on `next` ([PR 223](https://github.com/duroflex/botvaerk/pull/223)) and opened the release PR to `main` itself ([PR 230](https://github.com/duroflex/botvaerk/pull/230)); [next bot runs](https://github.com/duroflex/botvaerk/actions/workflows/botvaerk-next-bot.yml). Not yet seen in public: a red `next` and the automatic revert |
| `any.rules-alive` | Shipped in toolkit 0.3.0, not yet wired here | One rule declared; wiring the check into this repository's own CI is open |
| `build.mutation` | Shipped in toolkit 0.3.0, off by default | It judges a mutation report; the tool that writes the report is the project's own |
| Weekly flow report, monthly cleanup, housekeeping | Shipped, no public run yet | Monthly cleanup and housekeeping are reusable workflows and the flow report is a workflow file to copy; none has run in this repository |
| Learning ledger and daily retro | Roadmap | Merged to a batch branch ([PR 194](https://github.com/duroflex/botvaerk/pull/194)); not on `main` yet |

## Known limits

- **It is young.** Twelve days of history. Interfaces still change; pin to a commit SHA.
- **It is built for Claude Code and GitHub.** The check engine is plain Python and would run anywhere, but the playbooks and bots assume both.
- **It is heavy on purpose.** A one-line fix still gets an issue, a PR and proof. That is the trade.
- **A check proves a step happened, not that it was done well.** A heading found means the artifact exists. Judging quality is still the reviewer's, QA's and the owner's job.
- **One maintainer.** Issues and PRs are welcome; see [contributing.md](contributing.md).
