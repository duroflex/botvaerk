# Quick start

From an empty GitHub repository to a first merged pull request.

**You need:** a GitHub account, the `gh` command line tool signed in, `git` and Claude Code.

To try the checks before you install anything, run the [60 second demo](../README.md#see-it-catch-a-sloppy-pull-request-in-60-seconds).

## 1. Make the repository and set up the project

Create a repository on GitHub with "Add a README file" ticked, so that `main` exists. Clone it. Then in Claude Code, inside it:

```
/plugin marketplace add duroflex/botvaerk#release
/plugin install botvaerk@botvaerk
/plugin install botvaerk-guard@botvaerk
/botvaerk:setup
```

`#release` gives you the released version; without it you get `main`, which holds changes that are not released yet. To give everyone in the repository the same, put this in `.claude/settings.json`:

```json
{"extraKnownMarketplaces": {"botvaerk": {"source": {"source": "github", "repo": "duroflex/botvaerk", "ref": "release"}}},
 "enabledPlugins": {"botvaerk@botvaerk": true, "botvaerk-guard@botvaerk": true}}
```

Setup asks a few questions and writes `.botvaerk/profile.md`, the file every playbook reads first. Say yes when it offers to create the labels. The second plugin, the guard, blocks the agent from committing or pushing to `main`.

## 2. Add the checks

Take the files from [`examples/quick-start/`](../examples/quick-start/):

| Copy | To | Change |
|---|---|---|
| `checks.yml` | `.github/workflows/checks.yml` | Replace both `<release commit>` |
| `config.json` | `.botvaerk/config.json` | If the file exists, add the keys to it |

The release commit is the one the `release` branch of Botværk points at:

```bash
git ls-remote https://github.com/duroflex/botvaerk refs/heads/release
```

The config switches off checks that a new project has nothing for, each with its reason. Turn them on when you need them. One of them asks for a changelog note per change in `changelog.d/`.

Also add a file `.github/CODEOWNERS` with one line, so that every file has an owner:

```
* @your-login
```

Commit these files to `main` together with `.botvaerk/profile.md`, and push, **in your own terminal** (the guard stops the agent from doing it). The checks read their rules from `main`, so they must be there before the first pull request.

## 3. Take an issue to a merged pull request

Open an issue with an idea or a problem. In Claude Code:

> Take issue #1 through the factory.

| Stage | Claude does | You do |
|---|---|---|
| New | Questions the problem and compares approaches, including doing nothing | Pick one |
| Ready | Writes the spec with acceptance criteria and a test plan | Approve it |
| Build | Posts a plan, writes code on a `claude/` branch, pastes proof, opens the pull request | Nothing |
| Validate | QA in a separate thread, on another model, posts a report on the pull request | Nothing |

QA tests before the merge. Ask Claude to open the pull request as a draft and to mark it ready after the QA report. A report posted on a ready pull request does not start the checks again, so re-run the failed check: **Actions**, the run, **Re-run failed jobs**. A red row says what is missing; ask Claude to fix it.

When the check `checks / toolkit pr` is green, read the change and press **Squash and merge**. That is your first merged pull request.

## 4. Protect `main`

Do this after the first run, because GitHub only offers a check by name once it has run.

- **Settings, Rules, Rulesets, New branch ruleset.** Target the default branch. Turn on **Require a pull request before merging** and **Require status checks to pass**, and add `checks / toolkit pr`. Set the ruleset to **Active**.
- **Settings, General, Pull Requests.** Keep squash merging on, and tick **Automatically delete head branches**.

On a private repository, GitHub may need a paid plan for rulesets.

## 5. Let a bot merge (optional)

When agents open many small pull requests, merging each one takes your time. The merge bot merges `claude/*` pull requests labelled `merge:ready` once the checks and an independent QA report pass and a test merge is green.

First decide how the bot pushes to `main`:

- **With your own GitHub App**, if you keep the rules from step 4: give the App access to write contents and workflows, add it to the ruleset's bypass list, and store its ID and key in an environment named `merge-bot`. Follow "Push with a GitHub App token" in [trunk-flow.md](../toolkit/docs/trunk-flow.md), which also adds lines to `merge-bot.yml`.
- **With the built-in `GITHUB_TOKEN`:** only if `main` has no rule that requires a pull request or a check. Nothing to set up, but nothing stops a direct push either.

Then add the files:

1. Copy `examples/quick-start/tests.yml` (put your test command in) and `merge-gate.yml` to `.github/workflows/`.
2. Copy `examples/merge-bot/merge-bot-caller.yml` to `.github/workflows/merge-bot.yml`, and `merge-request.yml` next to it.
3. Replace `<release commit>`, `<pinned-sha>` and `<same-pinned-sha>` with the release commit.
4. Create the label: `gh label create merge:ready`.

These files go in like any other change, as in step 3: an issue, a `claude/` branch, a pull request and a QA report. Without them the checks fail and the rule from step 4 blocks the merge. Ask Claude to take an issue "Add the merge bot" through the factory, with QA on your strongest model because workflows change. You merge it.

Pull requests that change workflows or `.botvaerk/` stay yours to merge.

## 6. Add more when you need it

Files you add here go through a pull request the same way.

| What | Where |
|---|---|
| Branch name and `Closes #N` rules | [branch-policy-setup.md](branch-policy-setup.md) |
| Stage bot, which moves issues between stages | [stage-bot/README.md](stage-bot/README.md) |
| Secret scan | [secret-hygiene.md](secret-hygiene.md) |
| `doctor`, which checks that the setup matches what you declared | "Doctor and the manifest" in [the toolkit README](../toolkit/README.md) |
| Your own checks | `.botvaerk/checks/`, see "Add a check" in the same file |
