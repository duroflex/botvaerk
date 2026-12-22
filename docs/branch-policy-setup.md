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
The status check is named "branch policy" (the job name; some setups show it as "branch-policy / branch policy"; copy the exact name from a PR before you set the ruleset). Dependabot branches pass. The workflow checks out Botværk at `toolkit_ref` (default `main` for now; pass the same commit sha as the workflow pin, making it a required sha is a follow-up) and runs the engine checks `build.branch-name` and `build.pr-closes` (the one copy of the rules, tested in `toolkit/tests/`). `prefix`, `types` and `require_issue_types` become the params of `build.branch-name`; the check reads the PR through the API, so the job needs no checkout of your repository. Head `main` of this same repository is not judged.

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
- a push that would publish secrets or personal data: see [Content check](#content-check).

It uses the hooks directory git uses (`core.hooksPath` included). An existing `pre-push` hook is renamed to `pre-push.local` and run afterwards, never overwritten. If the hook cannot be installed (both files already exist, or the hooks directory is inside the working tree, as with `.githooks` or husky) the plugin says so and refuses pushes. It also runs for pushes from your own terminal; to push to a protected branch yourself, use `git push --no-verify`.

In the session, the guard refuses commands and file edits that would switch the hook off (`--no-verify`, `core.hooksPath`, `.git/hooks`, `git send-pack`). This is a plain text match, so it also refuses a commit message that mentions one of these; put the message in a file. The engine check `build.root-files` applies the same list in CI.

Limits, so keep the CI check or a test as the second line (it runs after the content has already left the machine):

- The text match can be evaded by a command that hides what it does (a script, a variable, an encoded string, `include.path`) and then removes or skips the hook.
- A repo that is cloned or created and pushed within the same command has no hook yet. Nor has a repo deeper than one level, or elsewhere, that the guard cannot see the command going to (a variable, a script, quoting it cannot read).
- In a session above several repos, the text match, and the refusal of pushes when a hook cannot be installed, apply as soon as one of them has opted in, also to commands meant for the others.
- With a separate push address (`pushurl`, `pushInsteadOf`) or a bare URL, the hook asks the target what it already has (`git ls-remote`), as it does when the target holds none of the pushed branches. If it cannot, the whole history is judged. If the target's default branch or a branch the clone tracks is at a commit the clone lacks, the push is refused with only "run git fetch and push again".
- git's own records are trusted: someone who edits the remote-tracking refs or `refs/remotes/<remote>/HEAD` changes what counts as already published and which list is read.
- Uploads that are not a `git push` (the API, another tool, PR and issue text) are not seen.
- `block_blanket_staging` still reads the command line, so unusual quoting or line breaks get past it; the push check does not depend on it.

## Content check

In the same repos, the `pre-push` hook also reads what a push would publish (`content_guard.py`) and refuses it on a finding. It reads every commit the target lacks: the lines each commit adds (not only the net diff), merge resolutions, file paths, commit and tag messages, author lines and the names of new refs. It judges them with its own rules and, when gitleaks is installed, with [gitleaks](#gitleaks) as well.

| Rule | Finds | Where |
|---|---|---|
| `private-key`, `token`, `assigned-secret`, `url-password` | private key blocks (also base64, as in a kubeconfig), common token prefixes (also Tailscale, age and Slack app), DigitalOcean, Shopify, Twilio and Telegram bot tokens, Slack and Discord webhook URLs (these unless the random part says it is made up), AWS secret keys, a literal credential in an `Authorization: Bearer` or `Basic` header, a password in a URL, and a literal of 8 or more characters with letters and digits given to a password, secret, token or key (also a signing key; a GPG key id or a key file path there passes): `name = "value"` (also `env["name"]` and `name: str`), `name: value` or `name=value` on its own line (also after `#`, `//`, `>`, `-`, `*` or `1.`), `NAME_TOKEN=value` inside a line, `--password value`, a bold `**Password:**` label | every destination |
| `cpr` | Danish CPR numbers with a valid date, with a dash or a space of any kind between the two parts, or with nothing | every destination |
| `email`, `phone` | e-mail addresses (not `example.*`, `.test`, `.invalid` or noreply ones); Danish phone numbers: with +45 or (+45), in pairs (four groups of two digits), or eight digits after a word such as `tlf`, `mobilnr.` or `phone` | public |
| `private-title`, `private-term` | titles of issues and PRs of private repos; your own extra terms | public |
| `binary` | any file with a NUL byte, and Git LFS pointers | public |
| `gitleaks:<rule>` | whatever [gitleaks](#gitleaks) finds in the lines the pushed commits add | every destination, when gitleaks is installed |
| `too-large` | a file over 20 MB, which is not read | every destination |

**Destination.** `gh api repos/<owner>/<repo>` decides. Public is assumed when the lookup fails, for `internal` repos and for any address that is not github.com (a local path, another host, an SSH host alias).

**Normalising.** Every rule and title is matched on the text as a reader sees it, made by one function and used on added lines, paths, ref names, messages, private titles and extra terms: `\uXXXX`, `\xXX`, octal and other backslash escapes, HTML entities and `%XX` resolved (also one inside another, 16 deep); bytes that are not UTF-8 read as Windows-1252 or Latin-1; Unicode compatibility forms folded (NFKC); invisible and control characters removed (which also reads UTF-16); every dash a `-` and every space a space. The secret and personal data rules also read the text as written. A value counts as a placeholder only as a whole (`${NAME}`, `<name>`, `{name}`) or when it says it is made up (`example`, `dummy`, `changeme` and the like).

### gitleaks

The hook looks for `gitleaks` on `PATH`, then in `~/.local/bin` and `/usr/local/bin` (tested with 8.30.1), and runs `gitleaks git` on exactly the commits the content check reads. The guard's own rules always apply too.

| Situation | What happens |
|---|---|
| not installed | the push is judged by the guard's own rules alone, with a multi-line warning on stderr that says so |
| crashes, takes over 10 minutes for 500 commits, logs an error (also one from its git, where it exits 0) or gives no readable report | the push is refused |
| finds something | refused; rule, commit, file and line are named, the text is not (`--redact`, and its log and report are never printed) |

- **Config and ignores** come from `.gitleaks.toml` and `.gitleaksignore` on the remote default branch (without a config: gitleaks' default rules). The copies in the working tree and the pushed commits are ignored, as are `gitleaks:allow` comments and `.gitattributes` that call a file binary. A config that extends a file by a relative path refuses the push.
- **False positives:** add `<full commit id>:<file>:<rule>:<line>` (without the `gitleaks:` prefix) to `.gitleaksignore` and merge it before the push. An entry in `content-allow.json` does not silence gitleaks, nor the other way round.
- **Your git settings** (`format.pretty`, `log.*` and the like) do not change what gitleaks reads: the options it hands to `git log` override them.
- **Files its default rules skip:** among others `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `npm-shrinkwrap.json`, `deno.lock`, `poetry.lock`, `Pipfile.lock`, `gradle.lockfile`, `go.mod`, `go.sum`, images and fonts (also `.svg`), `.pdf`, office documents, `.bin`, `.exe`, `node_modules/`, some vendored folders and Python environments, well-known libraries such as jQuery or Bootstrap (`.js`, `.min.js`) and files named like `gitleaks.toml` (also `.gitleaks.toml`). Other `.min.js` files are read, and so are lock files such as `Cargo.lock`, `Gemfile.lock` and `composer.lock`. The guard's own rules read the skipped files too (as they stand, so not text compressed inside a PDF or an image), but a secret only gitleaks knows passes there. A `.gitleaks.toml` on the default branch decides this for itself.
- **Merges** are compared with each parent, and only lines that no parent had count.
- **Only file contents:** gitleaks does not read commit or tag messages, author lines or ref names; the guard's rules do.

**Not found.** Anything inside base64 (except private keys) or a compressed file, text split or joined by code, look-alike letters of another alphabet, `ae`/`oe`/`aa` written for æ, ø and å, and an address written as `name (at) host`.

**A new destination.** When the target holds none of the pushed branches, only what it lists itself counts as published, not the remote-tracking refs, so `git remote set-url` to a new repo has the whole history judged.

**Binary files** are scanned byte for byte as text (which catches UTF-16). Nothing is decompressed, so a public destination refuses them until the exact file version is allowed.

**Private sources.** The private repos among the clones beside the pushed repo (also beside the main checkout of a worktree) and in `CLAUDE_PROJECT_DIR`, plus those listed in `~/.config/botvaerk-guard/private.json` (or under `$XDG_CONFIG_HOME`; `BOTVAERK_PRIVATE_SOURCES=<file>` overrides). Keep that file outside every repo:

```json
{"private_repos": ["OWNER/REPO"], "extra_terms": ["a project code name"]}
```

Titles are fetched at push time, kept in memory and never written or printed. Titles and terms match word for word, ignoring case, spacing, line breaks and punctuation (so also in `a-branch-name` or `a_file_name`). A title counts only with at least 3 words, 15 letters and digits, and a word that is not generic (`update`, `fix`, `docs` and the like). A title that the public destination itself already has as an issue or PR title passes.

**Output** names rule, commit, file and line, never the matched text. A file name with a finding is withheld too, also by the root allowlist rule, which names an unlisted entry only when the content check passed.

**It fails closed.** An invalid sources or allow file, a failed or cut-off title lookup, a nearby clone whose visibility cannot be looked up, a git error or a bug refuses the push.

**False positives** go in `.botvaerk/content-allow.json`. Only the version on the remote default branch counts, so an entry needs its own reviewed and merged change before the push; the working tree and the pushed commits are ignored. An entry names one rule and either one version of one file or one commit or tag (for its message and author lines). There are no wildcards, private titles and terms cannot be allowed, and a finding in a ref name means renaming the ref.

```json
{"allow": [
  {"rule": "binary", "path": "docs/logo.png", "blob": "<full id: git rev-parse HEAD:docs/logo.png>", "reason": "logo"},
  {"rule": "phone", "commit": "<full commit id>", "reason": "a public switchboard number"}
]}
```

**What it cannot catch.** It is a net for mistakes, not proof that a push is clean.

- Anything published without `git push`: PR, issue, comment and release text, gists, the API, the web UI.
- Repos without `.botvaerk/root-files.json`; `git push --no-verify` and the other ways around the hook listed above.
- Names, addresses, health or family details and any other personal data without one of the shapes above.
- Secrets without a known prefix or an assignment: a bare random string, a split, compressed or otherwise encoded one, a passphrase with spaces or without digits, a value under 8 characters. An unquoted value with dots, slashes, quotes or `(`, `[`, or starting like a reference (`$`, `<`, `{`, `*`, `&`, `|`, `>`, `%`); a password in a table cell, in plain prose, in a function argument or list (`setdefault("API_TOKEN", "...")`, `["--password", "..."]`), or after a short flag such as `-p`.
- A real secret whose value says it is made up, such as one that contains `example` or `fake`.
- A CPR number written without the hyphen right after a letter, `#`, `.` or `/`, and no "cpr" beside it, or with a dot or a slash between the two parts. Foreign phone numbers, and eight digits with no label. Obfuscated addresses.
- Other encodings: base64 (except private keys), quoted-printable, UTF-16 text outside ASCII and Western European letters, look-alike letters from other alphabets, ROT13 and the like.
- Author and committer e-mail addresses (your git identity is published as it is).
- Private content other than a title said word for word: a paraphrase, translation, part of a title, its body, comments, code or file names, repo names (add them to `extra_terms`), short or generic titles, discussions and milestones.
- Private repos that are neither listed nor cloned where it looks (deeper folders, non-GitHub remotes).
- Text inside images, PDFs, archives, LFS objects and submodules, also once a binary is allowed.
- A repo that is private today and made public later: its history was never checked for the public-only rules.
- Someone working against it: a different `gh` on `PATH`, `XDG_CONFIG_HOME` pointed elsewhere or the sources file edited, forged remote-tracking refs, or first creating an issue with the same title in the destination.
- When the target holds one of the pushed branches, commits a remote-tracking ref says it has are not read again, also if they were since removed there or the address now points at another repo. The other way round, a branch the clone does not track may have moved, and then old commits can be judged again.

A push takes one lookup per nearby clone and one call per 100 issues and PRs of each private repo. A repo with more than GitHub lets you page through refuses public pushes.

## Cloud environments

Claude Code cloud project threads load neither a repository's hooks nor its plugins, so the plugin above installs nothing there. `plugins/botvaerk-guard/cloud-setup.sh` installs the same push check as plain git hooks for the whole machine (`git config --system core.hooksPath /usr/local/lib/botvaerk-guard/hooks`), from the checkout it is in. The environment's setup script downloads one pinned commit of this repo and runs it as root before a session starts.

- It covers every repo on the machine that has opted in with `.botvaerk/root-files.json`, also one cloned or created later. Other repos are pushed as before.
- A repo's own hooks in `.git/hooks` still run: `core.hooksPath` hides them from git, so each hook there is a pass-through. For `pre-push` the guard runs first, then the repo's `pre-push`, or `pre-push.local` when `pre-push` is one the plugin installed. A repo with LFS files and no own `pre-push` gets `git lfs pre-push`. The plugin's `install.py` sees the machine-wide folder and leaves it alone.
- If the guard files or `python3` are missing, the installer stopped halfway or anything errors, a push from an opted-in repo is refused.
- Running it again writes the files anew, from the commit then checked out.

### Setup script

In the environment's **Setup script** box, with `pin=` set as under [The pin](#the-pin). The line that is there today (`install_gitleaks.sh`) stays, after the refusing hook, and its exit code stays the script's:

<!-- cloud-setup-lines -->
```bash
pin='<40-hex commit sha>' # the Botvaerk commit that is installed

# first: until the guard is installed, refuse pushes from opted-in repos
d=/usr/local/lib/botvaerk-guard/hooks
if [ ! -x "$d/pre-push" ]; then
  mkdir -p "$d" && printf '%s\n' '#!/bin/sh' \
    '[ -e .botvaerk/root-files.json ] || git cat-file -e origin/main:.botvaerk/root-files.json 2>/dev/null || exit 0' \
    'echo "Blocked by botvaerk-guard: not installed, see the environment setup log" >&2' 'exit 1' >"$d/pre-push" &&
    chmod 755 "$d/pre-push"
fi
git config --system core.hooksPath "$d"

bash scripts/install_gitleaks.sh
gitleaks_rc=$?

bv=/opt/botvaerk
printf '%s\n' "$pin" | grep -qxE '[0-9a-f]{40}' &&
  { git init -q "$bv" &&
      timeout -k 5 60 git -C "$bv" fetch -q --depth 1 https://github.com/duroflex/botvaerk "$pin" &&
      git -C "$bv" reset -q --hard FETCH_HEAD
    [ "$(git -C "$bv" rev-parse -q --verify HEAD)" = "$pin" ]; } &&
  bash "$bv/plugins/botvaerk-guard/cloud-setup.sh" ||
  echo "botvaerk-guard: NOT installed (see above, and check pin=); pushes from opted-in repos are refused" >&2

# fail the setup if there is no hook at all
[ -x "$d/pre-push" ] && [ "$(cd / && git config --path core.hooksPath)" = "$d" ] || exit 1
exit "$gitleaks_rc"
```

### The pin

The lines run one commit of this repo as root each time the environment's cache is rebuilt: the one in `pin=`, never whatever `main` is by then. Nothing is run when `pin` is not 40 hex characters or the checkout is at another commit; a failed download still installs a copy of the pinned commit that is already there.

Use the merge commit on `main` that brought in the version you want, the first time the one that added `cloud-setup.sh` (`merged commit ...` on its PR, in full: `git log -1 --format=%H <short sha>`). Take it from `main` only: GitHub also serves commits of pull requests and forks by their SHA.

**When the pin is old.** After installing, `cloud-setup.sh` compares `plugins/botvaerk-guard` of `main` with the installed one. If they differ, the setup log says so, and so does every push from an opted-in repo, with both SHAs. It is a warning only: the push is judged by the installed guard. The comparison is made when the setup script runs, so a later change on `main` shows after the next rebuild; if `main` cannot be reached, only the setup log says that nothing was compared.

**To update the pin**, read what changed, `https://github.com/duroflex/botvaerk/compare/<installed>...<main>` (both SHAs are in the warning), then put the new SHA in `pin=` and save the setup script. Saving rebuilds the cache; sessions started after that have the new guard.

**To undo it all**, remove these lines from the **Setup script** box, leaving `bash scripts/install_gitleaks.sh`, and save. A session that is already running keeps the guard until you run this in it, as root:

```bash
git config --system --unset core.hooksPath
rm -rf /usr/local/lib/botvaerk-guard /opt/botvaerk # optional: the files
```

**A failed install blocks pushes, not the session.** The refusing hook is written before anything that waits for the network, so stopping the setup after it leaves opted-in pushes refused. With it in place nothing can be published, and the session can still do its other work and show what went wrong. The setup fails (`exit 1`) only when no hook can be set at all. A failed setup script is not a reliable stop: the session may start anyway, without what the script failed to install ([Script requirements](https://code.claude.com/docs/en/cloud-environments#script-requirements)).

### Limits

In addition to those of the push check above:

- `git push --no-verify` skips it, and whoever can run commands in the session can remove it (the session runs as root).
- A repo-local `core.hooksPath` (husky, `.githooks`) or a global one (`~/.gitconfig`) overrides the system setting, and so do `git -c core.hooksPath=...`, `GIT_CONFIG_NOSYSTEM` and `GIT_CONFIG_SYSTEM`: the guard does not run there. The installer only detects an override that exists when it runs. A git other than the one that read `/etc/gitconfig` (another build, a library such as libgit2 or JGit) does not see it either.
- `git lfs install --force` overwrites the machine-wide hooks. Without `--force` it reports that a hook exists.
- A repo's own `push-to-checkout` hook no longer runs.
- A bare clone (`git clone --bare`) has no working tree and no remote-tracking branches, so the list is not found and nothing is checked.
- `git send-pack` runs no `pre-push` hook.
- Nothing is checked for a push by URL when the remote is not called `origin`, or when the default branch is not `main` or `master` and `origin/HEAD` is unset, if the pushed branch itself lacks the list.
- A push to anywhere but github.com is judged as public. Uploads that are not a `git push` (the API, GitHub connectors and MCP tools) are not seen.
- The environment is a cached snapshot, rebuilt when the setup script or the allowed hosts change, or when the cache expires (after roughly two days). A running session keeps what it started with.
- Without python3 or when broken, an opted-in repo is one with the list in the working tree or on a remote's `HEAD`, `main` or `master`. The refusing hook of the setup lines looks only at the working tree and `origin/main`, refuses by nothing else, and does not run the repos' own hooks.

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
