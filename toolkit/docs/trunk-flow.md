# Trunk flow: tested merges on `main`

The Botværk flow for a repo where many agents open small PRs (Release Flow, #370). Standard library Python plus GitHub Actions.
`claude/<type>-<issue>-<topic>` PRs target `main`; the merge bot test-merges each and fast-forwards `main`. The file, job and label names
keep "next" (`reusable-next-bot.yml`, `next:reverted`, `next-red`, the `Next-group:` trailer) because consumers depend on them.
`reusable-merge-bot.yml` (a plain label-driven merge bot for fixed target branches) is a separate reusable.

## Config

The caller passes `base: main` and `trunk: "true"` (`trunk` must be `true`; `base` is never `release`). `.botvaerk/config.json`:

```json
{"params": {"build.base-allowed": {"allowed_bases": [{"head": "claude/*", "bases": ["main"]}]}},
 "merge_gate": {"qa_bases": ["main"]}}
```

Keep `main` in `protected_branches` so the guard hook stops pushes to it. The merge gate requires the independent QA report only for
`claude/*` PRs into the bases in `merge_gate.qa_bases` (default `["main"]`, read from the BASE branch so a PR cannot change its own
rules; a bad value fails the gate). CLI: `--qa-base main`, repeatable.

A change on `low_risk_paths` only needs no report ([README](../README.md#low-risk-paths)). A caller may also skip its gate
job on draft PRs: see the header of `reusable-merge-gate.yml`.

A trunk caller needs a queue job and a watch job; Botværk's own `.github/workflows/merge-bot.yml` is a working example. `check_workflows`
and `tested_checks` point at the checks that run on `main`.

## Queue (`action: queue`)

1. Open PRs on `base` with the label `merge:ready`, oldest first (creation time, then number).
2. Each one goes through the same `evaluate` as `reusable-merge-bot.yml`, with the label treated as a request only: same repository,
   open, not a draft, mergeable, no protected path (`.github/workflows/**`, `.botvaerk/**`, `toolkit/`, `protected_paths` of `.botvaerk/config.json`),
   `pr_checks` green on the head by runs of this repository. A failure is a comment plus the label removed. In a run cancelled
   less than 180 minutes ago, unfinished, cancelled and skipped jobs are a wait, and completed failed jobs stay failures
   ([release priority](release-priority.md)).
3. The first `group_size` ready PRs (default 1) become one group. The bot reads the head of `base`, creates the branch
   `<base>-test/<numbers>` (`main-test/...`) there, and merges each PR head into it (merge commits through the merges API, no force push).
   The messages are GitHub's own (`Merge pull request #N from owner/branch`, so the watch can revert them) plus a
   `Next-group: 3,5` trailer. The group is read only from the line the bot itself wrote: the whole message must have the
   bot's shape, with the trailer last and the PR's own number in it. A conflict is red.
4. It dispatches `check_workflows` on the test branch and waits (polling, up to `timeout_minutes`) for `tested_checks`,
   counting only `workflow_dispatch` runs the bot itself dispatched.
5. Green: every PR is re-checked with `evaluate`; if one fails nothing lands. Then the bot advances `base` to the tested
   tip with `PATCH git/refs/heads/<base>` `{sha, force: false}`, so the landed commit is exactly the one the checks ran
   on. The update is atomic: if `base` moved it fails and nothing lands (the next run starts over, never forced). The
   PR merge API is not used (it would merge onto a possibly moved base). GitHub normally marks the PRs merged because
   their heads are now in `base`; that is not guaranteed for a REST ref update, so the bot reads each PR afterwards and,
   if it is not merged, comments the landing commit and closes it. Then it dispatches `check_workflows` on `base` (a
   token update starts no run by itself), unless the group test already proves the new head (below). Red: a group of several is split in halves, tested one after the other (the
   second half on the new `base`); a single red PR is refused with the failed check names. The test branch is always
   deleted, also stale ones of a crashed run.

Timeouts: `freeze_timeout_minutes` (default 90) is the age after which queued or running checks of `base` no longer
freeze it; `timeout_minutes` (default 45) limits the wait of one group; the job's `timeout-minutes` (180) must stay at
least three times that. A run cut by the job timeout leaves only a temp branch (removed by the next run) and lands
nothing half-way, because landing is one ref update.

## No second run for a proven commit

The landed commit is the one the group test ran on, so the checks are not dispatched on `base` again, and `base` counts as
green (queue, freeze and watch), when all of this holds for the head of `base`, by its full sha:

- it is a queue landing (`Merge pull request #N` with the `Next-group:` trailer) and the bot has no run of a check workflow
  on `base` for it (a run there is judged as before: red, re-run and revert are unchanged);
- the bot's own `workflow_dispatch` runs on that sha come from one `<base>-test/*` branch of exactly those PRs, one run per
  `check_workflows` file, none being re-run;
- every `tested_checks` job in them concluded `success`.

Anything else, including an API error, runs the checks as before. The watch also dispatches them when such a head has test
runs that no longer prove it. The run log says `not dispatching the checks again` or `not skipping the checks`, and why.
A workflow of `check_workflows` therefore must not rely on running on `base` itself (for example a job limited to
`github.ref_name == 'main'`, or a `workflow_run` on `base` that publishes or deploys): after a proven landing it does not run there.

## Releasing the runner while the checks run (`wait: release`, opt-in)

With the default `wait: hold` the queue run above polls the test branch until the checks end, so it holds a runner all
that time. With `wait: release` it builds the test branch, dispatches the checks and ends; a later run judges the branch.

**To switch back, set the queue job's input to `wait: hold`** (or remove it). The next run deletes a test branch left in flight and starts over.

- The test branch is `<base>-test/<numbers>.t<unix time it was built>`. The run that finds it: checks still going, do
  nothing; green, land exactly the tested commit; red, refuse a single PR or test the first half of a group (the group
  only shrinks until a PR lands or is refused; the rest waits in the queue); checks still open after `timeout_minutes`,
  same as red. A cancelled check job on the test branch counts as failed, as with `hold`.
- A run killed before it dispatched the checks costs no PR its place: a later run dispatches them, or, after
  `timeout_minutes`, builds the branch again (`.again` in the name). If no run shows up for that one either, it counts as
  red. A dispatch that fails with an error deletes the branch and fails the run; no PR is refused.
- Only one test is in flight. Other branches under `<base>-test/` are deleted.
- Before any verdict the branch must be exactly what the bot would build: from the current `base`, one merge per PR with
  that PR's current head as second parent and the bot's message, and each tree equal to a fresh rebuild of the same merges
  on `next-bot/scratch/<base>/<sha>` (deleted right after). Anything else (base moved, new push to a PR, pushed to or
  made-up branch) deletes the branch and rebuilds. Results count only from the runs the bot dispatched. All re-checks before
  the landing are those of `hold`, and `base` is never forced.
- A branch with a missing bot run is dispatched again after 5 minutes.
- While `base` is frozen the branch stays, and the queue-waiting marker makes the watch wake the queue.
- A queue run is safe to repeat (a second wake finds nothing left to do). Keep the workflow's concurrency group.

**Waking.** Every dispatched check workflow needs the `wake-next` job ("Waking the bot" below), after all its tested jobs,
and the queue job must run on that `workflow_dispatch`. A cancelled run skips a job with `!cancelled()`: use `always()`
instead. A lost wake, a timeout or a cancel is only seen by another queue run, so also run the queue on a `schedule` or
dispatch it from outside. A plain dispatch without inputs is enough. A stale test branch is cheap to spot from its name,
for example (older than 10 minutes):

```sh
gh api "repos/OWNER/REPO/git/matching-refs/heads/main-test/" \
  --jq '.[].ref | capture("\\.t(?<t>[0-9]+)$") | .t | tonumber | select(now - . > 600)' | grep -q . \
  && gh workflow run merge-bot.yml --repo OWNER/REPO
```

No new permission: the jobs already hold `contents: write` and `actions: write`. A ruleset must not stop `GITHUB_TOKEN`
from creating and deleting `<base>-test/*` and `next-bot/*` branches. A complete caller is `examples/next-bot/next-bot-caller.yml`.

## Releases go first (`release_workflows`, opt-in)

A release that takes a commit of `main` at its start and checks later that `main` is still there fails when the bot lands
something in between. Name the release workflow files and the bot waits for them:

```yaml
    with:
      release_workflows: release.yml       # comma or newline separated file names; the SAME value on queue and watch
      release_wait_max_minutes: "360"      # default
```

While any run of one of those files in this repository is requested, pending, waiting (for example for an environment
approval), queued or in progress, whatever event started it:

- the queue starts no group and lands none. It writes `{"decision": "wait", "reasons": ["release run <id> of <file> is in
  progress"]}` and exits 0; the PRs keep their label. With `wait: release` the test branch stays and lands after the
  release without a new test (unless `main` or a PR moved, then it is rebuilt). With `wait: hold` the group is tested
  again. The state is read again before each new group and right before each landing;
- the `next:unblock` repair is held too, and the watch does not revert: both move `main`, so both would fail the release
  like any landing. `main` can stay red for as long as the release runs; the log says so. Re-runs and check dispatches go
  on. To land a repair at once, cancel the release run.

A run older than `release_wait_max_minutes` (from the start of its latest attempt) no longer holds, with a `::warning::` in
the run log, so a stuck run cannot stop the queue for ever. A run whose state cannot be read holds: the run fails and
nothing lands. Another run can still start between the last read and the write; the window is one API call.

**Waking after a release.** The held queue leaves the marker branch `next-bot/release-waiting/<base>`, and the first watch
run that finds no release left dispatches the caller (so the watch needs `release_workflows` too, and a `schedule`). To go on
at once, also wake the caller when the release ends. The release runs on the default branch, so a queue job that skips
`workflow_run` events of `main` must let this one through:

```yaml
on:
  workflow_run:
    workflows: ["repo checks", "merge request", "release"]   # add the NAMES (not file names) of the release workflows
    types: [completed]
jobs:
  queue:
    if: (github.event.workflow_run.head_branch != 'main' || contains(github.event.workflow_run.path, 'release.yml')) && !startsWith(github.event.workflow_run.head_branch, 'main-test/')
```

Keep the other conditions your queue job has. A release started by another workflow with `GITHUB_TOKEN` may give no
`workflow_run` event; the watch wake above covers it.

## Watch (`action: watch`)

Run it when the checks on `base` finish (`workflow_run` with `head_branch == 'main'`):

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
  (author `github-actions[bot]`, or the bot's `Next-group:` message: queue landings, reverts) is skipped, because
  those paths dispatch their own checks and their commit date is not when they reached `base`. A person's hand merge
  into `main` gets its checks after 10 minutes, and until then (and while they run) the queue pauses on it. Red means
  a re-run and then a revert as usual, also of a `Merge pull request #N` commit a person made with the merge button.
  Without `check_workflows` on the watch job this never happens and the watch prints a warning.
- red after the re-run and every failed job is in the **known-flake file** (`flake_file`, read from the default branch,
  one exact job name per line, `#` comments): no revert, the run reports it.
- red after the re-run otherwise: revert. The bot only reverts when the head of `base` is a `Merge pull request #N`
  commit with two parents. It creates a normal commit with the tree before the merge and moves `base` to it with a
  non-forced ref update (it fails if `base` moved). If the head is the last merge of a group (`Next-group:` trailer)
  the whole group is reverted by one commit (tree before its first merge), so no culprit stays; the merges of the
  group must all be on top, else it is reported. Anything else on top is reported, never guessed. The bot then
  dispatches `check_workflows` (give them to the watch job too) on the new head. The revert commit names the PR merge
  that is reverted (`This reverts the merge of pull request abc1234 (#41)`).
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

A revert target must not be buried and a second PR must not land on a red `base`, so `queue` first reads the
bot-dispatched `tested_checks` on the head of `base` (as the watch does) and lands nothing unless:

| Head of `base` | Queue |
|---|---|
| green, or nothing dispatched on it yet | normal |
| checks running or pending | wait (a head that is the bot's revert commit is normal: the revert is the repair) |
| the bot has run something on it but none of the check workflows (a person merged or dispatched them) | wait: row `main has no bot verdict yet, waiting for the watch to start the checks`; the watch dispatches them once |
| red, the watch will act (first red: re-run; after it: a revert it can make) | wait: row `main is red, waiting for the watch`, exit 0 |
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

The queue skips `workflow_run` events whose branch is `main` or `main-test/*` (loop protection), and the checks it dispatches fire no
`workflow_run` for the caller. So **after a landing the queue stops until something wakes it**: a `wake-next` job at the end of each
check workflow dispatches the caller on the default branch (`workflow_dispatch`), through `reusable-wake-merge-bot.yml`; the caller
runs queue and watch on that dispatch. Without a wake, queued PRs wait for the next gate or label event.

**A queue that waited for `base` is woken by the watch (#418).** A queue run that holds a ready PR back because `base` is
still being checked or is red leaves the marker branch `next-bot/queue-waiting/<base>`. The first watch run that finds
`base` settled (green, or only known flakes), or its checks open for longer than
`freeze_timeout_minutes` (the freeze no longer applies), or whose head is the bot's revert commit with checks still open (never
frozen, so it wakes at once), except while the watch has a failed run to re-run, dispatches the caller workflow (from `GITHUB_WORKFLOW_REF`, no inputs, so
queue and watch run) on the default branch and then deletes the marker; no marker, no dispatch. A failed dispatch is a
warning in the run log and the marker stays for the next watch run. Needs: `workflow_dispatch` in the caller that runs the
queue without inputs, a watch that runs on a `schedule` or a wake, and no ruleset that forbids `GITHUB_TOKEN` to create
and delete `next-bot/*` branches. No extra permission.

The bot dispatches the checks on `main` and `main-test/*` with no inputs, but the reusable requires `pr` as 1 to 9 digits (otherwise it
only warns and wakes nothing), so pass `pr: '0'`:

```yaml
  wake-next:
    needs: [checks]   # the jobs whose end means "the checks on main are done"
    if: ${{ !cancelled() && github.event_name == 'workflow_dispatch' && (github.ref_name == 'main' || startsWith(github.ref_name, 'main-test/')) }}
    permissions:
      actions: write   # dispatch the caller; nothing else
    uses: duroflex/botvaerk/.github/workflows/reusable-wake-merge-bot.yml@<pinned-sha-or-tag>
    with:
      pr: '0'   # no PR here; the reusable requires 1 to 9 digits and only logs it
      bot_workflow: merge-bot.yml
```

It is not a required check and never fails the run.

## Security

- Bot code comes from `toolkit_ref`; the caller runs on `workflow_run` / `workflow_dispatch` / `schedule` on the default branch, never
  `pull_request` or `pull_request_target`.
- Rights: `contents`, `pull-requests`, `issues`, `actions` write on the per-run `GITHUB_TOKEN`, nothing else.
- The merged result runs the head's code in the dispatched checks, as a `pull_request` run would. Without `land_protected`
  protected-path PRs are never queued, so the workflow files that run are the ones already on `base`.
- Every write that moves a ref is non-forced; a lost race is an error, not an overwrite.

## Token and ruleset requirement

The bot advances `main` with a non-forced `PATCH git/refs/heads/main`. A ruleset that requires a PR blocks that for `GITHUB_TOKEN`,
so use a push App as a bypass actor (below). An HTTP 422 on that update counts as "base moved" only if `main` really changed since
the bot read it; otherwise the bot reports an `error` row and exits non-zero. After landing, the bot polls up to about 60 s for GitHub
to mark each PR merged and only then falls back to commenting; it closes a PR itself only if the PR head still equals the tested head.

## Landing protected-path PRs (`land_protected`, opt-in)

By default the bot refuses every PR that touches `.github/workflows/`, `.github/actions/`, CODEOWNERS, `.botvaerk/`,
`toolkit/` or the extra `protected_paths` (the top-level key of `.botvaerk/config.json`, see the toolkit README; the
workflow input of that name is deprecated but still added). A repo whose owner does not want to merge those by hand can set
`land_protected: "true"`. A protected-path PR is then landable only when ALL hold; otherwise it is refused with the reason:

- the latest QA report (same parser and trust rules as the merge gate: PASS, trusted author, independent model, and
  `Reviewed head:` a prefix of the PR's current head) is of the deep tier, the same rule as `validate.qa-tier` (shared code in
  `botvaerk_gate/qa_model.py`): an Opus-family QA, or a Sonnet-family QA when `Built by:` is Opus; Haiku never, Opus QA on an Opus build
  never. With several `Built by:` lines every one is read: the QA family must not be a builder family and must be the strongest of Opus, Sonnet, Haiku that did not build (Fable is accepted anywhere).
  Process rule: avoid mixed-model builds. If the orchestrating thread must edit, a builder subagent applies the change instead. Never rewrite or hide a `Built by:` line to pass a gate. If several models did build, list each as its own `Built by:` line: QA must differ from all of them in thread and model, and on a deep diff the QA model must be the strongest of Opus, Sonnet and Haiku that did not build (builders Opus and Sonnet: Haiku or Fable), with a finding that names the weaker-than-ideal trade-off.
  The family is the first word of the model name, so `haiku (not opus)` is Haiku. `Built by:` is read as the merge gate reads
  it (PR body, then trusted comments other than the report; the report's own claim is ignored). Every protected path counts as deep,
  and PR labels are not consulted (they add no trust); a push after the QA makes the report stale and needs a new QA;
- every check named in `protected_required_checks` (comma- or newline-separated job names) is green on the head, in addition
  to `pr_checks`.

Nothing else is relaxed: forks, drafts, conflicts and the normal checks apply as before, Caller:

```yaml
    with:
      base: main
      trunk: "true"
      land_protected: "true"
      protected_required_checks: merge-bot-env-only
```

Behaviour change: every `claude/*` landing into a QA base now needs the latest trusted QA report to name the PR's current head on a `Reviewed head: <sha>` line (7-40 hex, a prefix of the head). A push after QA, or a report without the line, needs a new QA; `lint-qa-report` flags a missing or malformed line before you post. One stale head is still accepted: when every commit after the reviewed one that is not already on the base branch is a merge whose second parent is on the base branch, and those merges added nothing to the PR's own files beyond the base's own changes (the `Reviewed head:` prefix is resolved only against the PR's own commits (`pulls/<n>/commits`, exactly one match, up to the API's 250) to a full sha that every later call uses, so a branch or tag named like the prefix cannot stand in for it; the base branch is resolved once to a commit sha through `git/ref/heads/<base>`; `base...reviewed` and `base...head` must touch the same paths with the same status. A path that the base left alone (same blob and mode at the old merge-base, of `base...reviewed`, and the new one, of `base...head`) must have the same blob sha and file mode at the reviewed commit and at the head, read from the git trees API. A path that both the base and the PR changed must be, byte for byte and in mode, the clean three-way merge of the old merge-base, the reviewed commit and the new merge-base: the gate reads the three versions from the git blobs API and merges them with `git merge-file`. So a hand edit, a conflict resolution or a merge that throws away a base change is refused, as is a file that conflicts, was added, removed or renamed by either side, is binary, a symlink, a submodule or over 1 MB, or a new merge-base that does not descend from the old one), the QA survives, so a base merge by `needs:base-merge` does not cost a new QA. The gate and the merge bot check this through the REST API (no clone) and fail closed on any API error or a truncated compare or tree (250 commits or 300 files). Any other commit, or a merge that changes a PR file in any other way, needs a new QA. A clean merge is a textual one: it does not show that the two sides' changes work together, which is what the required checks and the merge bot's test-merge before landing are for.

The report also needs the per-criterion rows of `validate.qa-report` (same code), in the merge gate and in `land_protected`: a row `| AC1 | PASS | <pasted real output> |` with real evidence for every criterion of the linked issue's test plan and of its acceptance criteria (a criterion the plan leaves out still needs its row); only an issue with neither gets by with at least one such row and no empty or FAIL row. `reusable-merge-gate.yml` reads the issue for this, so its caller job must grant `issues: read`; an issue that cannot be read fails the gate.

## Push with a GitHub App token (`push_environment`)

A push made with the workflow's `GITHUB_TOKEN` cannot, as far as we know, be given a ruleset bypass on a personal (user-owned)
repository: the GitHub Actions app is not available as a bypass actor there. So the bot can mint a 1-hour installation token of
a small GitHub App itself and use it for the writes to the base branch. Opt in with three optional additions; empty = every
call uses `GITHUB_TOKEN` exactly as before.

| Name | Kind | Meaning |
|---|---|---|
| `push_environment` | input | Name of the environment (e.g. `merge-bot`) that holds the App secrets. The job in `reusable-next-bot.yml` declares it. |
| `push_app_id`, `push_app_private_key` | secrets | App ID and PEM private key. The caller passes them **by name**. |
| `bot_login` | input | Login of the App's bot user (`<slug>[bot]`, default `github-actions[bot]`). |

A caller that leaves `push_environment` empty (the default) attaches no environment: the job's `environment:` is only the input's value, so there is no deployment record and no environment secret is read. (This relies on GitHub treating an empty environment name as none; `toolkit/tests/test_next_bot_environment.py` proves the wiring, not GitHub's behaviour.)

What uses the App token: the ref update that lands on the base branch (the fast-forward to the tested tip) and the watch's revert
commit and ref update. What does not: test branches (`<base>-test/<n>`), merges of PR heads onto them, dispatches of the check
workflows (they must stay actor `github-actions[bot]`, see `botvaerk_merge_bot.in_scope`), comments, labels, issues. If your
ruleset also covers the test branches, they would need the bypass too; they do not today.

Set up (owner, once):

1. Create a GitHub App, for example `my-merge`: repository permissions **Contents: write** and **Workflows: write**, nothing else
   (Metadata read is implicit). No webhook. Install it on this repository only. Note the App ID and generate a private key.
2. Add the App as a **bypass actor** of the branch ruleset on `main` (Settings, Rules, Rulesets, Bypass list). "For pull requests only" is not enough for a
   direct ref update, so choose "Always".
3. Create the environment, e.g. `merge-bot` (Settings, Environments). Under "Deployment branches and tags" choose "Selected branches and tags"
   and add only `main`. Add the secrets `PUSH_APP_ID` and `PUSH_APP_PRIVATE_KEY` to **the environment**, not to the repository: only a job running on `main` can read them. Keep no repository secrets with these names.
4. In the caller (jobs `queue` and `watch`) pass the secrets by name and set the inputs:

```yaml
    uses: duroflex/botvaerk/.github/workflows/reusable-next-bot.yml@<pinned-sha-or-tag>
    secrets:
      push_app_id: ${{ secrets.PUSH_APP_ID }}                    # the value comes from the environment secret
      push_app_private_key: ${{ secrets.PUSH_APP_PRIVATE_KEY }}
    with:
      push_environment: merge-bot
      bot_login: my-merge[bot]
```

How the secrets reach the job (GitHub docs, "Reuse workflows": [How to use secrets in reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)):
a calling job cannot use `environment:`, so the environment is declared on the job **inside** the reusable workflow; the caller must still pass the secret
by name, and passing a secret that exists only in the environment is allowed. A secret that is not passed resolves to an empty string without an error; the
bot then stops with exit 2 ("push_environment is set but ... empty") and never falls back to `GITHUB_TOKEN`. `secrets: inherit` is not needed and, per the docs,
is not described as adding environment secrets; do not rely on it. The deployment branch policy is checked against the ref of the run
(the caller's: `workflow_run` and `workflow_dispatch` of the bot run on the default branch), so a run on another branch gets no secrets.

How the token is minted (`toolkit/botvaerk_next/mint_app_token.py`, standard library and the `openssl` binary, no third-party action): an RS256
JWT (issued 60 s back, valid 9 minutes) is signed with `openssl dgst -sha256 -sign` from a 0600 temporary file, `GET /repos/{owner}/{repo}/installation`
finds the installation, `POST /app/installations/{id}/access_tokens` asks for a token narrowed to this one repository and to `contents: write` +
`workflows: write` (valid 1 hour, longer than the job's queue timeout). The token is masked with `::add-mask::` before use, lives only in the process
and is never printed; neither is the key. A failed mint stops the run (exit 2). The key is removed from the process environment right after it is read, so the `openssl` child does not inherit it.
The bot mints only when `push_environment` is set: secrets passed with an empty `push_environment` stop the run (exit 2), because a key in a repository secret is readable by any branch's workflow.

Loop guard. Pushes with an App token, unlike `GITHUB_TOKEN` pushes, start workflow runs (push triggers on `main`, and through them `workflow_run`
events for the caller). Note that App-token pushes also start the `on: push` workflows on the base (CI, deploy), which a `GITHUB_TOKEN` push never did, so CI may run twice per landing (the push-triggered run and the checks the bot dispatches); the push-triggered runs do not count for the bot (their actor is not `github-actions[bot]`). Three things stop an endless queue:

- When `push_environment` is set and `bot_login` is not `github-actions[bot]`, the job of `reusable-next-bot.yml` is skipped when the event is a `push` or `workflow_run` caused
  by `bot_login` (`github.actor`). The bot's own landing or revert on `main` never wakes it. The checks the bot dispatches run as `github-actions[bot]`,
  so the normal wake chain (checks finish, wake job dispatches the caller) is not cut.
- The landing is idempotent: after it the PRs are merged (or closed) and the label is gone, so a woken queue finds nothing to land. The revert is a single normal
  commit made once per red head (re-run once, then revert), and the revert commit gets its own checks.
- Keep the caller's existing `if:` that skips `workflow_run` events of `main-test/*`.

`made_by_bot` (the watch's test for "this head is the bot's own, its paths dispatch their own checks") accepts the author `github-actions[bot]`, the bot's
own `Next-group:` message, and `bot_login`. The revert commit is created with the App token, so its author is the App's bot user; landings are commits the
queue merged with `GITHUB_TOKEN` onto the test branch, so they stay `github-actions[bot]`. Set `bot_login` to the App's exact bot login, or the watch treats
the App's revert as a person's merge once it is older than ten minutes.

Verified by tests (offline only): JWT claims and signature against a throwaway key, request paths and the narrowed permissions, that only the base ref
update and the revert use the App client, fail-closed behaviour, `made_by_bot` for both identities, and the presence of the guard in the workflow text.

Not verified, needs one real run (issue #341, AC3 stays open): that a job with an empty `environment:` expression attaches no environment; that the environment secrets
reach the called job as described above; that a direct ref update with the App token passes the live `main` ruleset (bypass actor "Always");
the exact author login GitHub records for a commit made with the installation token (check `bot_login` on the first revert); and that the guard
leaves no real wake path cut. Try it on a scratch repo first.

## Not verified by tests

Real GitHub behaviour is covered only through a fake API: that pushes and merges by `GITHUB_TOKEN` start no checks (the
bot dispatches them, as before), that GitHub marks PRs merged after a REST ref update (the bot closes them itself if not), and the
self-hosted runner timing. See the PR description.

## Botværk uses it too

Botværk runs this flow on itself (`.github/workflows/merge-bot.yml`, the `wake-next` jobs of `pr-checks.yml`,
`pr-changelog-fragments.yml` and `security-secret-scan.yml`). It calls `./.github/workflows/reusable-next-bot.yml` by relative path with
`toolkit_ref: main`, so there is no pin. The queue requires QA and `branch policy`. Protected-path PRs land too (`land_protected`), after a
deep-tier QA PASS with the job `merge-bot-env-only` of `pr-checks.yml` green. The bot also runs `build.merge-bot-env-only` itself from its
own checkout of `main` before it lands such a PR, and refuses it when the check is not configured. So a project that sets `land_protected`
needs `params."build.merge-bot-env-only".allowed_files` in `.botvaerk/config.json` on its base branch BEFORE it re-pins to this version
(and `allowed_reusables` for the pinned reusables; see toolkit/README.md). A toolkit reusable listed by path, without `@<sha>`,
may be re-pinned to any commit on the toolkit's `main` in one PR. Versions before this one refuse path entries: add them once the
repo is pinned to this version. For a caller `.github/workflows/merge-bot.yml` with jobs `queue` and `watch`:
`"params": {"build.merge-bot-env-only": {"allowed_files": [{"file": ".github/workflows/merge-bot.yml", "jobs": ["queue", "watch"]}], "allowed_reusables": ["duroflex/botvaerk/.github/workflows/reusable-next-bot.yml"]}}`.
Changes the check refuses are merged by the owner. To switch the bot off, disable the workflow under Actions.
