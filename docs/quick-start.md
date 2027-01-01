# Quick start

From nothing to a first issue moving through the factory. Steps 1 to 3 take about ten minutes. Steps 4 to 6 add hard enforcement and can wait until you trust the flow.

**You need:** a GitHub repository, the `gh` CLI signed in, and Claude Code.

## 0. Try the checks first (optional, one minute)

No install and no token. Python 3, standard library only.

```bash
git clone https://github.com/duroflex/botvaerk
cd botvaerk/toolkit
python3 -m botvaerk_checks run --event local --stage build --fixture ../docs/demo/sloppy-pr.json
python3 -m botvaerk_checks list
python3 -m botvaerk_checks explain build.pr-evidence
```

The first command judges a made-up pull request and fails it on seven counts. `list` shows all 47 checks with their stage and owner role. `explain` says what one check wants.

## 1. Install the plugin

In Claude Code, inside your project:

```
/plugin marketplace add duroflex/botvaerk
/plugin install botvaerk@botvaerk
```

Or commit it to the project so everyone gets it, in `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "botvaerk": {
      "source": { "source": "github", "repo": "duroflex/botvaerk" }
    }
  },
  "enabledPlugins": {
    "botvaerk@botvaerk": true,
    "botvaerk-guard@botvaerk": true
  }
}
```

## 2. Write the project profile

```
/botvaerk:setup
```

Claude looks at the repository first, then asks a few questions with a suggested answer for each: who the owner is and who merges, the areas of the product, which gates you keep, which environments exist, whether personal data or a regulated domain is involved, and which model does what. It writes `.botvaerk/profile.md`. Use `/botvaerk:setup full` to walk through every section.

You can also copy `plugins/botvaerk/templates/profile.md` to `.botvaerk/profile.md` and fill it in by hand. Every skill reads the profile first, and the profile wins over the defaults. Product-specific things (threat model, personas, tone rules) go in your own skills, listed in the profile.

## 3. Take an issue through the factory

Open a GitHub issue with an idea or a pain point, then ask Claude:

> Take issue #12 through the factory.

What happens, and where you come in:

| Stage | Claude does | You do |
|---|---|---|
| New | Reads the repo, attacks the premise, compares two or three approaches plus "do nothing" | Pick the approach |
| Ready | Writes the spec with measurable acceptance criteria and a test plan | Approve the spec |
| Build | Plans, codes in a sub-agent, pastes proof, runs security and compliance checks, gets a fresh-agent review | Merge, or not (nothing where the merge bot lands it, step 6) |
| Validate | Independent QA in a separate thread, on a different model where you have one | Nothing on PASS |
| Deliver | Prepares the release, the release note and the rollback step | Authorise prod |
| Operate | Watches, handles incidents, files every incident as a new issue | Nothing, unless paged |

A passed gate is not a stopping point: Claude carries on into the next stage and stops only for a real decision. You can also ask *"How does the factory work?"* at any time.

## 4. Add the git guard (recommended)

```
/plugin install botvaerk-guard@botvaerk
```

The guard is a hook that blocks commits on protected branches, pushes to them, plain `--force`, badly named branches and `gh pr merge`, and can keep stray files off the repo root ([allowlist](branch-policy-setup.md#repo-root-allowlist-botvaerkroot-filesjson)). It is a separate plugin so that `botvaerk` itself stays skills and templates only. Without it the branch rules still apply as instructions, backed by your GitHub branch protection.

To change the defaults, copy `plugins/botvaerk/templates/config.json` to `.botvaerk/config.json`. A project that already has that file keeps working, because the guard reads the same one. Defaults: protected branches `main` and `release`, branch prefix `claude/`, types `feat,fix,chore,docs,eval,sec`, issue number required for `feat` and `fix`.

## 5. Put the checks in CI

Instructions can be ignored. A red check cannot. Add these to your repository, each pinned to a commit SHA:

| What | How |
|---|---|
| The check engine on every PR | Call the reusable workflow `reusable-toolkit-pr.yml`. The caller snippet is under "Calling it" in `toolkit/README.md` |
| Branch policy | [branch-policy-setup.md](branch-policy-setup.md) |
| Stage bot | [stage-bot/README.md](stage-bot/README.md) |
| Weekly flow report | [flow-report/README.md](flow-report/README.md) |
| Secret scan and gitignore defaults | [secret-hygiene.md](secret-hygiene.md) |
| `doctor`: is the project wired the way it says it is | "Doctor and the manifest" in `toolkit/README.md` |

Your own checks go in `.botvaerk/checks/`, one file per rule, with an id that starts with `project.` and one owner role.

## 6. Let a bot do the merging (optional)

When several agents open small PRs, merging each one becomes your bottleneck. In the trunk flow a merge bot does it: `claude/*` PRs branch from `main`; on the label `merge:ready` the bot checks that the PR is green and has an independent QA PASS, test-merges it on `main-test/<n>`, and fast-forwards `main` to the tested commit. A red `main` is re-run once, then the last landing is reverted. PRs on protected paths (workflows, `.botvaerk/`, `toolkit/` and the ones you list) stay yours to merge, unless you opt in to `land_protected`.

Setup is in `toolkit/docs/trunk-flow.md` (the reusable workflow's name says `next` for historical reasons). Botværk's own caller, `.github/workflows/merge-bot.yml`, is a working example. Set `merge_gate.qa_bases` to `["main"]` in `.botvaerk/config.json`.

Caller workflows to copy are `examples/next-bot/next-bot-caller.yml` (set `base: main` and `trunk: true`) and `examples/merge-bot/merge-request.yml`. Templates for per-PR sandboxes on Kubernetes (PR generator, project fence, guard-rails chart, alerts) are in `examples/sandbox/`.

## Where next

- [How it works](how-it-works.md) for the model behind all this.
- [Proof and status](proof.md) for what is live today.
- Stuck, or something reads wrong? [Open an issue](https://github.com/duroflex/botvaerk/issues).
