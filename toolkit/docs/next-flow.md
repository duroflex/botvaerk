# Next flow: one integration branch, tested merges

The Botværk flow for a repo where many agents open small PRs and the owner wants to review one release PR. Standard library Python plus GitHub Actions, no pins of its own, no branch name
built in: the integration branch is the `base` input (`next` below). `merge-bot.yml` (a plain label-driven merge bot for
fixed target branches) stays as a reusable for projects that call it; it is not part of this flow.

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
`base_paths` keeps protected-path PRs going straight to `main` for the owner, as before.

### Mergeable into `next` (`build.next-mergeable`)

The sync merges `main` into `next` through the merges API, which does not follow renames: a PR to `main` that renames or
deletes a file `next` changed since it last took `main` makes the next sync answer 409 and blocks the whole queue. Set
`{"params": {"build.next-mergeable": {"integration_branch": "next"}}}` and the check (a step of `merge-gate.yml`, read-only,
config from the base branch) fails such a PR before it merges: land the change on `next` through a normal PR first, or
leave that file out. It only warns when the PR edits a file `next` also changed. Without the param it does nothing.

## Queue (`action: queue`)

1. Open PRs on `base` with the label `merge:ready`, oldest first (creation time, then number).
2. Each one goes through the same `evaluate` as `merge-bot.yml`, with the label treated as a request only: same repository,
   open, not a draft, mergeable, no protected path (`.github/workflows/**`, `.botvaerk/**`, `toolkit/`, `protected_paths`),
   `pr_checks` green on the head by runs of this repository. A failure is a comment plus the label removed.
3. The first `group_size` ready PRs (default 1) become one group. The bot reads the head of `base`, creates the branch
   `next-test/<numbers>` there, and merges each PR head into it (merge commits through the merges API, no force push).
   The messages are GitHub's own (`Merge pull request #N from owner/branch`, so the watch can revert them) plus a
   `Next-group: 3,5` trailer. A conflict is red.
4. It dispatches `check_workflows` on the test branch and waits (polling, up to `timeout_minutes`) for `tested_checks`,
   counting only `workflow_dispatch` runs the bot itself dispatched.
5. Green: every PR is re-checked with `evaluate`; if one fails nothing lands. Then the bot advances `base` to the tested
   tip with `PATCH git/refs/heads/<base>` `{sha, force: false}`, so the landed commit is exactly the one the checks ran
   on. The update is atomic: if `base` moved it fails and nothing lands (the next run starts over, never forced). The
   PR merge API is not used (it would merge onto a possibly moved base). GitHub normally marks the PRs merged because
   their heads are now in `base`; that is not guaranteed for a REST ref update, so the bot reads each PR afterwards and,
   if it is not merged, comments the landing commit and closes it. Then it dispatches `check_workflows` on `base` (a
   token update starts no run by itself). Red: a group of several is split in halves, tested one after the other (the
   second half on the new `base`); a single red PR is refused with the failed check names. The test branch is always
   deleted, also stale ones of a crashed run.

Before step 1 every queue run first runs the sync (below). The queue stops without landing anything when that sync
conflicts or cannot read the branches (exit 1).

Timeouts: `freeze_timeout_minutes` (default 90) is the age after which queued or running checks of `base` no longer
freeze it; `timeout_minutes` (default 45) limits the wait of one group; the job's `timeout-minutes` (180) must stay at
least three times that. A run cut by the job timeout leaves only a temp branch (removed by the next run) and lands
nothing half-way, because landing is one ref update.

### Release freeze

While the release PR (`base` -> default branch, same repository) is open and not a draft, the queue lands nothing: it
reads that PR with one GET at the start of the run and answers row `frozen` (`release PR #N is ready for review: nothing
lands on next until it is merged or back to draft`), exit 0, no write. A landing would change the release PR, re-run its
checks, rebuild the release report and ask the owner to approve again. PRs with `merge:ready` simply wait; the next queue
run after the freeze lifts lands them. So the release PR is opened as a draft (the bot never marks it ready); marking it "Ready for review" is the signal "the owner is reviewing now", and starts the freeze. Input `freeze_while_release_pr_ready` (default `true`; `false` turns it off). The
watch (revert) and the sync of `main` into `base` are never paused: a revert keeps `base` green, and `main` must reach
`base` even if that changes the release PR. What wakes the queue afterwards: merging the release PR pushes `main`, the
sync merges it into `base` and dispatches the checks, and the wake job at the end of them dispatches the caller. Going
back to draft wakes nothing by itself: the next gate or label event does.

## Watch (`action: watch`)

Run it when the checks on `base` finish (`workflow_run` with `head_branch == 'next'`):

- green: nothing. Still running: nothing.
- red for the first time: re-run the failed jobs once. A red with no failed run (every bot run succeeded, a required job
  is missing from a workflow the bot did run) has nothing to re-run: it counts as re-run already, so the watch reverts or
  reports at once and never loops on "rerun".
- **No bot verdict.** A merge or dispatch by a person gives the bot no verdict; the watch starts the checks itself. When
  the required jobs are missing because the bot has dispatched none of the `check_workflows` that carry them on the head,
  the head is not red but unchecked: the watch dispatches exactly those workflows on `base` (row `dispatch`) and the head
  counts as "still being checked". It does so once: while a bot run of such a workflow exists (queued, running or
  finished) it does not dispatch again; a finished bot run without the job is a real red. The watch job needs
  `check_workflows` (as for the revert). The watch only does this for a head a person made: a head the bot made itself
  (author `github-actions[bot]`, or a `Next-group:` trailer: queue landings, sync merges, reverts) is skipped, because
  those paths dispatch their own checks and their commit date is not when they reached `base`. A person's hand merge
  into `next` gets its checks after 10 minutes, and until then (and while they run) the queue pauses on it. Red means
  a re-run and then a revert as usual, also of a `Merge pull request #N` commit a person made with the merge button.
  Without `check_workflows` on the watch job this never happens and the watch prints a warning.
- red after the re-run and every failed job is in the **known-flake file** (`flake_file`, read from the default branch,
  one exact job name per line, `#` comments): no revert, the run reports it.
- red after the re-run otherwise: revert. The bot only reverts when the head of `base` is a `Merge pull request #N`
  commit with two parents. It creates a normal commit with the tree before the merge and moves `base` to it with a
  non-forced ref update (it fails if `base` moved). If the head is the last merge of a group (`Next-group:` trailer)
  the whole group is reverted by one commit (tree before its first merge), so no culprit stays; the merges of the
  group must all be on top, else it is reported. If the head is a chain of sync merges (`Merge main into next`, parents:
  the previous head and a commit of main) on top of such a merge, the bot still reverts, with a normal commit on the
  **current head**: its tree is the head tree with every file the merge(s) changed put back to the version before them
  (git data API: `base_tree` = head tree, non-forced ref update). It does that only if the head versions of those files
  still equal the merge's; if a sync merge changed one of them again it reports (exit 1) and changes nothing.
  It also reports instead of writing when the merge changed a submodule entry or turned a file into a directory (or
  back) at one path, because GitHub may refuse such a tree (entries keep their type: `commit` for a submodule).
  Anything else on top is reported, never guessed. The bot then
  dispatches `check_workflows` (give them to the watch job too) on the new head. The revert commit names the PR merge
  that is reverted (`This reverts the merge of pull request abc1234 (#41)`), not the sync merges on top of it.
- **A report is an issue.** When the watch reports (red `base` it cannot revert, or a revert whose write failed) it opens
  ONE issue `next is red: <head sha, 7 characters>` (label `next-red`) or comments on the open one, and exits 0 while
  that issue is open: the issue is the signal. The bot never closes it; a person does once `base` is green. If the issue
  cannot be written the run exits 1.
- **A failed revert write must not deadlock `base`.** If the revert is plannable but a write fails (HTTP error other than
  "base moved"), the watch reports loudly (issue with a hidden marker for this head, no PR comments or labels) and from
  the next run on the head counts as red-and-not-revertible: the freeze lifts for a PR with the label `unblock_label`.
  The watch still retries the revert on its next run. Closing the issue removes the marker.
- The PRs cannot be reopened (GitHub does not reopen merged PRs). Each gets a comment with the failure and the label
  `revert_label` (default `next:reverted`) so the owning agent is woken, and re-lands with a fix and `merge:ready`.

## Freeze while red

A revert target must not be buried and a second PR must not land on a red `base`, so `queue` and `sync` first read the
bot-dispatched `tested_checks` on the head of `base` (as the watch does) and land and sync nothing unless:

| Head of `base` | Queue and sync |
|---|---|
| green, or nothing dispatched on it yet | normal |
| checks running or pending | wait (a head that is the bot's revert commit is normal: the revert is the repair) |
| the bot has run something on it but none of the check workflows (a person merged or dispatched them) | wait: row `next has no bot verdict yet, waiting for the watch to start the checks`; the watch dispatches them once |
| red, the watch will act (first red: re-run; after it: a revert it can make) | wait: row `next is red, waiting for the watch`, exit 0 |
| red, but no run failed (a required job is missing from the finished bot runs: skipped, renamed, typo in `tested_checks`, no `check_workflows`) | wait, except PRs with the label `unblock_label`; the watch only reports it (issue `next is red`, reason "required job(s) X missing from finished bot runs: check tested_checks/job names"), never re-runs or reverts |
| red, only known-flake jobs failed | normal (the watch never reverts those) |
| red and **not revertible** (the watch reported), or its revert write failed for this head | wait, except PRs with the label `unblock_label` (default `next:unblock`) |
| checks queued or running for more than `freeze_timeout_minutes` (default 90), counted from the oldest bot run of the check workflows | normal, and reported in the issue (a lost run cannot hold `base` forever) |
| no bot verdict and the watch has not dispatched the check workflows yet | wait, never times out on that basis (unrelated bot runs do not start the timer); the issue says the watch has not started the checks yet |

`next:unblock` is for the PR that repairs `base` and nothing else: the owner puts it on that PR (the PR still has to
pass `merge:ready` and every gate; the label only lifts the freeze). Without it a red `base` that the watch cannot
revert stays closed until a person fixes it by hand. Inside one queue run the head is read again after every landing,
and a head the bot has dispatched nothing on yet counts as running, so one landing never stacks on an unverified one.
A frozen run is not a failure: it exits 0 with a `wait` row, and the next run (after the checks finish) tries again.
A head that has been frozen for more than `timeout_minutes` (the queue's own timeout, default 45) is reported in the
issue `next is red: <sha>` as well, so a person looks at it.

## Waking the bot (required)

The queue skips `workflow_run` events whose branch is `next` or `next-test/*` (loop protection: its own tests and
landings must not start it again), and the checks it dispatches fire no `workflow_run` for the caller. So **after a
landing the queue stops until something wakes it**: when the checks on `next` finish, a `wake` job at the end of each
check workflow dispatches the caller on the default branch (`workflow_dispatch`), for example the reusable
`wake-merge-bot.yml` with `bot_workflow: next-bot.yml`. The example caller runs **queue and watch** on that dispatch
(`examples/merge-bot/next-bot-caller.yml`: both jobs accept `workflow_dispatch`), so the watch sees the finished checks
of `next` and the queue lands the next PR. Without a wake, queued PRs wait for the next gate or label event.

**The `wake-merge-bot.yml` call must be shaped for `next`.** The bot dispatches the checks on `next` (and `next-test/*`)
with no inputs, but the reusable requires `pr` as 1 to 9 digits (otherwise it only warns and wakes nothing), and a
plain `wake` job runs only when `inputs.pr != ''`. So use a second job that runs for exactly that dispatch and passes
`pr: '0'`. Copy-paste (also in `examples/merge-bot/next-wake-job.yml`, which a test checks; voresborn runs it as `wake-next`):

```yaml
  wake-next:
    needs: [checks]   # the jobs whose end means "the checks on next are done"
    if: ${{ !cancelled() && github.event_name == 'workflow_dispatch' && (github.ref_name == 'next' || startsWith(github.ref_name, 'next-test/')) }}
    permissions:
      actions: write   # dispatch next-bot.yml; nothing else
    uses: duroflex/botvaerk/.github/workflows/wake-merge-bot.yml@<pinned-sha-or-tag>
    with:
      pr: '0'   # no PR here; the reusable requires 1 to 9 digits and only logs it
      bot_workflow: next-bot.yml
```

It is not a required check and never fails the run. The bot is dispatched on the default branch, never on `next`.

## Sync (`action: sync`)

The owner squash-merges `next` -> `main`, so `next` can never be fast-forwarded: the squash commit is not a descendant
of `next`'s commits. After that merge (caller trigger: push to `main`) the bot merges `main` into `next` with the merges
API, one normal merge commit, never forced.

- `next` already contains `main` (compare status identical or behind): nothing is done.
- Frozen head (see above): nothing is done, the run reports `wait` (exit 0).
- Conflict: the bot stops, changes nothing, exits 1 and opens an issue ("next: syncing main into next needs a person")
  or comments on the one still open, only when `main` has moved since its last bot text (a hidden marker holds the sha
  of `main`), so a lasting conflict makes no comment per run. The sync retries on every watch run and every push.
  A person merges `main` into `next` by hand.
- Workflow files in `main`: GitHub refuses a merge made with `GITHUB_TOKEN` (HTTP 409 "refusing to allow a GitHub App to
  create or update workflow ... without `workflows` permission") whenever `main` carries changes under `.github/workflows/`.
  Pass the optional secret `sync_token` to the reusable workflow (see "Sync token" below). Without it, the bot reports that
  409 as a missing sync token (issue "next: syncing main into next needs a sync token (workflows permission)", nothing
  changed) instead of a conflict.
- Pause: `queue` and `sync` share one concurrency group in `next-bot.yml`, so the queue does not run while a sync runs.
  GitHub keeps one pending run per group and a newer pending run replaces it, so a waiting sync can be lost to a
  queue run. That is why every queue run syncs first, and why the watch (own concurrency group, scheduled) syncs too
  after its own work, so `main` reaches `next` without PR activity. The watch syncs only on a head verified green (a
  strict freeze: completed, successful bot runs on it, so not a landing the queue has not yet dispatched checks on; the
  watch dispatches checks itself on a head with no bot run once it is older than 10 minutes) and not in a run that wrote
  something (re-run, dispatch, revert): the next run syncs. In the watch a conflict whose issue is written exits 0, so the
  scheduled run and the `release-pr` job are not blocked while it lasts; it exits 1 only if the issue could not be
  written. Every sync during a long queue run makes the queue start over (a moved `base`). Watch and queue may run at
  once: the sync is a merges-API commit and the queue's ref update is never forced (a moved `base` makes it start over). Give the watch job `check_workflows` so the synced head is checked.

### Sync token (optional secret `sync_token`)

Create a fine-grained personal access token for the one repository with exactly these repository permissions and nothing
else: **Contents: Read and write** and **Workflows: Read and write** (Metadata read is added by GitHub). Store it as a
secret of the caller repository and pass it with `secrets: {sync_token: ${{ secrets.NEXT_SYNC_TOKEN }}}` in the `queue`,
`watch` and `sync` jobs of the caller (see `examples/merge-bot/next-bot-caller.yml`). The bot uses it for one call only,
`POST /merges` that brings `main` into `next`; compare, freeze checks, dispatches and issues keep `GITHUB_TOKEN`. It is
merged only when the compare status is ahead/diverged and the head is exactly the sha of `main` read in the same run, never
while frozen, never for release PRs. A refused or failed call changes nothing and is reported. The token is never printed;
the script comes from `toolkit_ref`, never from a PR. Rotate it on the usual schedule of a PAT. A merge made with a PAT
starts a `push` run on `next` (the bot still dispatches the checks as before).

## Security

- Bot code comes from `toolkit_ref`; the caller runs on `workflow_run` / `workflow_dispatch` on the default branch, never
  `pull_request` or `pull_request_target`.
- Rights: `contents`, `pull-requests`, `issues`, `actions` write on the per-run `GITHUB_TOKEN`, nothing else. The optional
  `sync_token` (Contents and Workflows write on this repository) is used only for the merges call of the sync.
- The merged result runs the head's code in the dispatched checks, as a `pull_request` run would. Protected-path PRs
  are never queued, so the workflow files that run are the ones already on `base`.
- Every write that moves a ref is non-forced; a lost race is an error, not an overwrite.

## Token and ruleset requirement

The bot advances `next` with a non-forced `PATCH git/refs/heads/next` by `GITHUB_TOKEN`. `next` therefore must have no
branch protection or ruleset that blocks direct ref updates (or requires PRs) for that token. An HTTP 422 on that update
counts as "base moved" only if `next` really changed since the bot read it; otherwise the bot reports an `error` row and
exits non-zero. After landing, the bot polls up to about 60 s for GitHub to mark each PR merged and only then falls back
to commenting; it closes a PR itself only if the PR head still equals the tested head.

## Trunk mode (Release Flow)

Input `trunk: true` (default `false`) switches a project from the `next` integration branch to trunk-based work: `base`
may then be the default branch (`main`); `release` is still refused, and without `trunk` so is `main`. What changes:

- Test branches are `<base>-test/<numbers>` (`main-test/...`) in trunk mode only; without `trunk` the prefix stays `next-test/`, whatever the base.
- The queue skips the sync of `main` into `base` (the sync action and the watch's sync do nothing) and the release PR freeze.
- `botvaerk_merge_bot.evaluate` accepts the trunk as a target only for the queue (cfg flag `allow_trunk`); the standalone
  merge bot never does. PRs that touch protected paths are still refused (the owner merges those).
- The red-base watch is unchanged: re-run once, then revert the last landing with a normal commit.

To switch: set `base: main` and `trunk: true` in the caller and point `tested_checks`/`check_workflows` at the checks that
run on `main`. In the caller, keep the loop-protection `if:` skipping `main-test/*`, and make the wake job also accept
`ref_name == 'main'` (not only `main-test/*`): without that, a revert or a landing on `main` does not wake the bot.

Owner step (what we know and do not know): the push to `main` is the non-forced ref update described above, and a branch
ruleset on `main` will refuse it unless the identity that pushes is a bypass actor. A push made with the workflow's
`GITHUB_TOKEN` cannot, as far as we know, be given a bypass on a personal (user-owned) repository: the GitHub Actions app is not
available as a bypass actor there. On a personal repo, pass a GitHub App installation token (for example the
`voresborn-bot` app) as the bot token and add that app as the ruleset's bypass actor. We have not tried this against a live
`main` ruleset; the tests only cover the fake API. Try it on a scratch repo first.

## Not verified by tests

Real GitHub behaviour is covered only through a fake API: that pushes and merges by `GITHUB_TOKEN` start no checks (the
bot dispatches them, as before), that GitHub marks PRs merged after a REST ref update (the bot closes them itself if not), and the
self-hosted runner timing. See the PR description.

## Botværk uses it too

Botværk runs this flow on itself (`.github/workflows/botvaerk-next-bot.yml`,
the `wake-next` jobs of `repo-checks.yml`, `changelog-fragments.yml` and `secret-scan.yml`). It calls `./.github/workflows/next-bot.yml`
by relative path with `toolkit_ref: main`, so there is no pin. Every job is skipped until the repo variable `NEXT_FLOW` is `on`. The release PR opens by itself (#225): after every queue/watch run the `release-pr` job dispatches `botvaerk-release-pr.yml`, which opens "Release: next to main" when `next` is ahead of `main` and no such PR is open, then dispatches `branch-policy.yml` on `next` with the PR number. A PR opened with `GITHUB_TOKEN` gets no `pull_request` runs, so that dispatch run (job `branch policy`, same engine checks, PR read through the REST API) is what satisfies the required check. The owner only merges.
