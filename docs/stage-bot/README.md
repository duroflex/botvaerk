# Stage bot: a script moves the stage, not prose

Role audit 2026-12-10: 26 of 28 closed issues sat at `stage:build` or `stage:ready`, none reached deliver, and 17 of 66 issues had no Type. A rule that only lives in a playbook is not followed. The stage bot makes three of them a script.

Files (not part of the plugin): `scripts/stage_bot.py`, `scripts/botvaerk_gh.py` (tiny REST client), `scripts/test_stage_bot.py`, and `stage-bot.yml.example` here.

## What it does
1. **Merged PR → Validate.** When a PR merges into the default branch, every issue it closes (`Closes #N`) gets `stage:validate` (other `stage:` labels removed) and one gate stub comment (`Verdict: PENDING`, the QA checklist from the `qa` skill). A stub is never a gate. An issue already at deliver or operate is left alone.
2. **Closing below Deliver needs a gate.** When an issue closes below the minimum stage (default `deliver`), the bot reopens it and says why, unless the **latest** real gate comment (`### Gate: <From> → <To>`, `Verdict: PASS` or `CONCERNS`, or `WAIVED` by an owner; the whole value must be one verdict, so the unedited template line counts for nothing; only comments by the repository owner, members or collaborators count) leads into the minimum stage or later (a Ready → Build PASS does not, and a later FAIL cancels an earlier PASS), or the issue still carries an owner-set `gate:waived` label, or it was closed as not planned or duplicate. Gate text inside code fences and the bot's own stubs never count. An issue with no `stage:` label is treated as below the minimum. With the default minimum this also reopens an issue GitHub closed on merge: it stays open in Validate until QA passes.
   **A merged PR counts as the move to Validate.** The close event often has no `commit_id` (merge or by hand), so before reopening the bot reads the issue timeline for a PR of this repository, merged into the default branch, that said `Closes/Fixes/Resolves #N` when it merged. The PR body counts only if it has not been edited since the merge (GraphQL `lastEditedAt`); otherwise, or if that query fails, only the merge commit message counts, so adding `Closes #N` to an old PR does nothing. It then moves the issue to `stage:validate` with the gate stub; with the minimum at `validate` it stays closed, with `deliver` it is still reopened. If the latest real gate is a FAIL posted after that PR merged, it is reopened.
3. **Metadata.** An issue without a GitHub Type, an `area:` label or an assignee gets one comment listing what is missing (edited in place, never repeated).

## Add it to a project
1. Copy `stage-bot.yml.example` to `.github/workflows/stage-bot.yml`; pin both SHAs.
2. Set `STAGE_BOT_OWNERS` to the logins allowed to waive. Only they count; the label or WAIVED from anyone else is ignored.
3. Set `STAGE_BOT_CLOSE_MIN_STAGE` to the last stage your project really uses. Default `deliver`. A project with no Deliver yet sets `validate` and says so in its profile (considered and not done).
4. Manual run or back-fill of one issue: `GITHUB_REPOSITORY=<owner/repo> GITHUB_TOKEN=<token> python3 scripts/stage_bot.py --issue <N> [--dry-run]`.

## Safety
- Least privilege: `issues: write`, nothing else. No third-party action beyond checkout, no network except the GitHub API.
- It runs on `push` to the default branch (the merged PR is read from the commit through the API) and on issue events. It never checks out PR code. `pull_request_target` is not used: GitHub blocks it by default in public repos since 2026-12-02.
- The bot recognises its markers only in comments written by the Actions bot (`STAGE_BOT_LOGIN`, default `github-actions[bot]`).
- Input is untrusted: PR bodies are only parsed for issue numbers; comment text the bot writes contains no user content.

## Limits
- A merge fires two events (PR merged, issue closed). The issue job does the same Validate move first when a merge closed the issue, so the order does not matter; two near-simultaneous runs could in rare cases post the stub twice.
- `Closes #N` is read from the PR body and merge commit message, not from GitHub's own link list; text in quotes or code can match.
- Any body edit after the merge, even a typo fix, makes the body stop counting. A PR is found through its cross-reference on the issue, and for a rebase merge only the last commit's message is read.
- For an organisation repo set `STAGE_BOT_OWNERS` explicitly (the default is the repository owner's name, which is an org there).
- An old merged PR keeps counting: an issue reopened for more work and then closed by hand stays closed at `validate` unless a FAIL gate was posted after that PR merged.
- It cannot tell whether a PASS gate comment is honest; the `self-check` and the reviewer still do that.
- It acts after the event, so the reopen can lag a few seconds behind the close.
