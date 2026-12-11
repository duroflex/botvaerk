# Next flow: one integration branch, tested merges

An alternative to the batch/rc flow in [rc-flow.md](rc-flow.md) for a repo where many agents open small PRs and the
owner wants to review one release PR. Standard library Python plus GitHub Actions, no pins of its own, no branch name
built in: the integration branch is the `base` input (`next` below). The batch flow keeps working unchanged; a project
chooses by which caller workflow it installs (`merge-bot.yml` for batches, `next-bot.yml` for this flow).

```
claude/<type>-<issue>-<topic> --bot--> next --owner--> main
```

| Step | PR | Who merges | Gate |
|---|---|---|---|
| 1 | `claude/*` -> `next` | merge bot (`next-bot.yml`, action `queue`) | the PR-level gate jobs (`pr_checks`, with the independent QA result) green on the head, label `merge:ready`, **and** `tested_checks` green on `next` + the PR merged |
| 2 | `next` -> `main` | **the owner only** | the project's release checks; squash merge is fine (see Sync) |
| after | `next` takes `main` back | bot, action `sync` | one normal merge commit of `main` into `next` |

## Config

`build.base-allowed` needs no code change, only the project's `.botvaerk/config.json`:

```json
{"params": {"build.base-allowed": {"allowed_bases": [
  {"head": "claude/*", "bases": ["next"],
   "base_paths": {"main": [".github/workflows/*", ".botvaerk/*", "toolkit/*"]}},
  {"head": "next", "bases": ["main"]}
]}}}
```

Keep `next` in `protected_branches` so the guard hook stops pushes to it. A `claude/*` rule that also lists `main` with
`base_paths` keeps protected-path PRs going straight to `main` for the owner, as in the batch flow.

## Queue (`action: queue`)

1. Open PRs on `base` with the label `merge:ready`, oldest first (creation time, then number).
2. Each one goes through the same `evaluate` as the batch bot, with the label treated as a request only: same repository,
   open, not a draft, mergeable, no protected path (`.github/workflows/**`, `.botvaerk/**`, `toolkit/`, `protected_paths`),
   `pr_checks` green on the head by runs of this repository. A failure is a comment plus the label removed.
3. The first `group_size` ready PRs (default 1) become one group. The bot reads the head of `base`, creates the branch
   `next-test/<numbers>` there, and merges each PR head into it (merge commits through the merges API, no force push). A
   conflict is red.
4. It dispatches `check_workflows` on the test branch and waits (polling, up to `timeout_minutes`) for `tested_checks`,
   counting only runs the bot itself dispatched.
5. Green: it checks that `base` did not move, then merges every PR with `merge_method: merge` and `sha` = the head it
   tested, re-running `evaluate` right before each merge, and dispatches `check_workflows` on `base` (a token merge
   starts no run by itself). Red: a group of several is split in halves, tested one after the other (the second half on
   the new `base`); a single red PR is refused with the failed check names. The test branch is always deleted, also
   stale ones of a crashed run.

If `base` moved while the group was tested nothing is merged and the next run starts over.

## Watch (`action: watch`)

Run it when the checks on `base` finish (`workflow_run` with `head_branch == 'next'`):

- green: nothing. Still running: nothing.
- red for the first time: re-run the failed jobs once.
- red after the re-run and every failed job is in the **known-flake file** (`flake_file`, read from the default branch,
  one exact job name per line, `#` comments): no revert, the run reports it.
- red after the re-run otherwise: revert. The bot only reverts when the head of `base` is a `Merge pull request #N`
  commit with two parents. It creates a normal commit with the tree of the first parent and moves `base` to it with a
  non-forced ref update (it fails if `base` moved). Anything else on top is reported (exit 1), never guessed.
- The PR cannot be reopened (GitHub does not reopen merged PRs). It gets a comment with the failure and the label
  `revert_label` (default `next:reverted`) so the owning agent is woken, and re-lands with a fix and `merge:ready`.

## Sync (`action: sync`)

The owner squash-merges `next` -> `main`, so `next` can never be fast-forwarded: the squash commit is not a descendant
of `next`'s commits. After that merge (caller trigger: push to `main`) the bot merges `main` into `next` with the merges
API, one normal merge commit, never forced.

- `next` already contains `main` (compare status identical or behind): nothing is done.
- Conflict: the bot stops, changes nothing, exits 1 and opens an issue ("next: syncing main into next needs a person")
  or comments on the one still open. A person merges `main` into `next` by hand.
- Pause: `queue` and `sync` share one concurrency group in `next-bot.yml`, so the queue does not run while a sync runs.

## Security

- Bot code comes from `toolkit_ref`; the caller runs on `workflow_run` / `workflow_dispatch` on the default branch, never
  `pull_request` or `pull_request_target`.
- Rights: `contents`, `pull-requests`, `issues`, `actions` write on the per-run `GITHUB_TOKEN`, nothing else.
- The merged result runs the head's code in the dispatched checks, as a `pull_request` run would. Protected-path PRs
  are never queued, so the workflow files that run are the ones already on `base`.
- Every write that moves a ref is non-forced; a lost race is an error, not an overwrite.

## Not verified by tests

Real GitHub behaviour is covered only through a fake API: that pushes and merges by `GITHUB_TOKEN` start no checks (the
bot dispatches them, as in the batch flow), that the merges API merge commit tree equals the later PR merge, and the
self-hosted runner timing. See the PR description.
