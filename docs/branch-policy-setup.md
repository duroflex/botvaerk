# Branch policy: CI check and ruleset setup

Setup steps for the `branching` skill of the Botværk plugin. Kept outside the plugin folder so the plugin stays plugin-directory clean.

## Use the CI check
Add `.github/workflows/branch-policy.yml` to your project. Pin by commit SHA, not by tag or branch:
```yaml
name: branch policy
on:
  pull_request:
    types: [opened, edited, reopened, synchronize]
permissions: {}
jobs:
  branch-policy:
    permissions:
      contents: read
      pull-requests: read
      issues: read
    uses: duroflex/botvaerk/.github/workflows/pr-branch-policy.yml@<commit sha>
    # optional: with: { toolkit_ref: "<the same commit sha>", prefix: "claude/", types: "feat,fix,chore,docs,eval,sec", require_issue_types: "feat,fix", runs_on: "ubuntu-latest" }
```
`runs_on` is the runner label for the job (default `ubuntu-latest`, GitHub-hosted); set it to run on your own runner. The same optional `runs_on` input exists on `reusable-merge-bot.yml`, `reusable-wake-merge-bot.yml`, `reusable-toolkit-doctor.yml` and `reusable-refresh-open-prs.yml`.
The status check is named "branch policy" (the job name; some setups show it as "branch-policy / branch policy"; copy the exact name from a PR before you set the ruleset). Dependabot branches pass. The workflow checks out Botværk at `toolkit_ref` (default `main` for now; pass the same commit sha as the workflow pin, making it a required sha is a follow-up) and runs the engine checks `build.branch-name` and `build.pr-closes` (the one copy of the rules, tested in `toolkit/tests/`). `prefix`, `types` and `require_issue_types` become the params of `build.branch-name`; the check reads the PR through the API, so the job needs no checkout of your repository. Heads `main` and `next` of this same repository are not judged.

## Guard config keys (`.botvaerk/config.json`)
Read by the `botvaerk-guard` hook; all optional, defaults in `plugins/botvaerk-guard/hooks/git_guard.py`:
- `protected_branches` (default `["main","release"]`; entries may be globs such as `next-*`), `branch_prefix` (`"claude/"`), `allowed_types`, `require_issue_types` (`["feat","fix"]`): the branch rules.
- `toolkit_path`: the toolkit directory (the one containing `botvaerk_checks/`), relative to `CLAUDE_PROJECT_DIR`; env `BOTVAERK_TOOLKIT` is the fallback. When set and found, a `git push` or `gh pr create` the branch rules allow also runs `python3 -m botvaerk_checks run --event local --format md` and is blocked (exit 2, findings on stderr) if it exits 1. Fail-open: no toolkit, any other exit code or a 60 s timeout only prints a warning and allows.

## Repo root allowlist (`.botvaerk/root-files.json`)
Opt-in, for the case where a stray file at the root must never be published. Without the file nothing changes.

```json
{"allow": [".botvaerk", ".github", "README.md", "src"], "block_blanket_staging": true}
```

- `allow`: exact names of the files and directories that may be at the repo root. List what is there today.
- `block_blanket_staging` (default `false`): the guard also refuses `git add -A`, `git add .` and `git commit -a`.

The `botvaerk-guard` plugin installs a git `pre-push` hook in such a repo (at session start, and again before every command if it is missing or outdated), in the session folder, the project folder and the repos one level below them, and in a repo the command `cd`s into or runs git in, when the guard can read that. git runs it for every push, however the push was typed, so it sees the real refs and commits. It refuses:

- a push when any commit it sends adds an unlisted root entry, including one a later commit deletes. The list is read from the remote default branch once it is there, so an uncommitted edit does not widen it; before that from the working tree.
- any update or deletion of a protected branch, and a non-fast-forward update of anything but `<branch_prefix>...` branches.

It uses the hooks directory git uses (`core.hooksPath` included). An existing `pre-push` hook is renamed to `pre-push.local` and run afterwards, never overwritten. If the hook cannot be installed (both files already exist, or the hooks directory is inside the working tree, as with `.githooks` or husky) the plugin says so and refuses pushes. It also runs for pushes from your own terminal; to push to a protected branch yourself, use `git push --no-verify`.

In the session, the guard refuses commands and file edits that would switch the hook off (`--no-verify`, `core.hooksPath`, `.git/hooks`, `git send-pack`). This is a plain text match, so it also refuses a commit message that mentions one of these; put the message in a file. The engine check `build.root-files` applies the same list in CI.

Limits, so keep the CI check or a test as the second line (it runs after the content has already left the machine):

- The text match can be evaded by a command that hides what it does (a script, a variable, an encoded string, `include.path`) and then removes or skips the hook.
- A repo that is cloned or created and pushed within the same command has no hook yet. Nor has a repo deeper than one level, or elsewhere, that the guard cannot see the command going to (a variable, a script, quoting it cannot read).
- In a session above several repos, the text match, and the refusal of pushes when a hook cannot be installed, apply as soon as one of them has opted in, also to commands meant for the others.
- With a separate push address (`pushurl`, `pushInsteadOf`) or a bare URL, the hook asks the target what it already has (`git ls-remote`). If it cannot, the whole history is judged.
- git's own records are trusted: someone who edits the remote-tracking refs or `refs/remotes/<remote>/HEAD` changes what counts as already published and which list is read.
- Uploads that are not a `git push` (the API, another tool) are not seen.
- `block_blanket_staging` still reads the command line, so unusual quoting or line breaks get past it; the push check does not depend on it.

## One-time ruleset (owner)
For repos whose plan allows rulesets (public repos on Free do). Run once as a repo admin, after the check has run on one PR so the name exists. Replace `OWNER/REPO`:
```bash
gh api -X POST repos/OWNER/REPO/rulesets --input - <<'JSON'
{
  "name": "branch policy",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "pull_request", "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": false,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": false,
        "allowed_merge_methods": ["squash"] } },
    { "type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [ { "context": "branch policy" } ] } }
  ]
}
JSON
```
