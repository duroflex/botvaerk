# Botværk

**Run your project like a small software factory, with Claude doing the work and you keeping the decisions.**

Botværk gives Claude Code a clear way of working: every piece of work is a GitHub issue that moves through six stages (New, Ready, Build, Validate, Deliver, Operate). At each stage Claude loads a short playbook for the role it is playing (spec writer, architect, reviewer, QA, DevSecOps and more), leaves a hand-over note on the issue, and stops at the gates where you decide: which solution, which spec, what merges, what ships.

**Who it's for:** builders who want to ship something close to enterprise grade with Claude doing most of the work, not vibe-code a prototype. It is deliberately thorough: specs before code, small PRs, ADRs, security, privacy and compliance checked early, tested releases, SLOs in operation, and nothing merged or shipped without you.

**What you need:** a GitHub repository and the `gh` CLI. Kubernetes and GitOps are only needed for the `deploy`, `environments` and `sandbox` playbooks.

**The name:** *botværk* is northern Danish slang for "robot stuff", in the spirit of *gratværk* and *skiværk*. Here the robot stuff is agentic AI.

## Quick start
1. Add the marketplace and install: `/plugin marketplace add duroflex/botvaerk`, then `/plugin install botvaerk@botvaerk` (or install `botvaerk` from the plugin directory).
2. Run `/botvaerk:setup` in your project. Claude looks at the repo, asks a few questions (owner, gates, areas, environments, compliance, models) and writes `.botvaerk/profile.md`. Use `/botvaerk:setup full` for every section.
3. Ask Claude: *"How does the factory work?"* or *"Take issue #12 through the factory."*

Optional: install `botvaerk-guard` (below) so agents are hard-blocked from breaking the branch rules.

## What is in `botvaerk`
- Command: `/botvaerk:setup` writes the project profile by interviewing you.
- Skills: `factory` (pipeline, with gate and artifact references), `outcome-loop`, `discovery`, `spec`, `ux`, `architect` (with ADR template and dimensions checklist), `compliance`, `devsecops` (Build security and Operate), `reviewer`, `qa`, `deploy`, `flow`, `branching`, `environments`, `sandbox` (per-PR throw-away environments with proven cleanup).
- Templates: `plugins/botvaerk/templates/profile.md` and `config.json`; `examples/sandbox/` (PR generator, project fence, guard-rails chart and alerts for sandboxes; kept outside the plugin folder so the plugin stays directory-clean; copy the `guardrails/` folder into your repo).

## What is in `botvaerk-guard`
- Hook: `git_guard.py` blocks commits on protected branches, pushes to them, plain `--force`, bad branch names and `gh pr merge`.
- Optional. Without it the branch rules in the `branching` skill still apply as instructions, backed by GitHub branch protection.
- Projects that already use `.botvaerk/config.json` keep working: the guard reads the same file.

## CI check (any project)
`.github/workflows/branch-policy.yml` is a reusable workflow with the same branch rule as the guard. See [`docs/branch-policy-setup.md`](docs/branch-policy-setup.md) for how to call it and set the ruleset.

## Install
`botvaerk` (from the plugin directory, or from this marketplace):
```
/plugin marketplace add duroflex/botvaerk
/plugin install botvaerk@botvaerk
```
`botvaerk-guard` (only from this marketplace, not the directory):
```
/plugin marketplace add duroflex/botvaerk
/plugin install botvaerk-guard@botvaerk
```
Or in the project's `.claude/settings.json`:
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

## Set up the profile
1. Run `/botvaerk:setup` (or copy `plugins/botvaerk/templates/profile.md` to `.botvaerk/profile.md` by hand) and fill it in (owner, merger, areas, gates, WIP limits, compliance regimes, environments, ADR location, project skills, standing defaults, cost rules).
2. Optional: copy `plugins/botvaerk/templates/config.json` to `.botvaerk/config.json` to change protected branches, branch prefix, allowed types or `require_issue_types` for the guard (`botvaerk-guard`). Defaults: `["main","release"]`, `claude/`, `feat,fix,chore,docs,eval,sec`; issue number required for `feat,fix`.
3. Put project-specific things (threat model, cluster watch, test slot, discovery, spec, ux, compliance, flow, reviewer, qa) in the project's own skills and list them in the profile.

Every generic skill reads `.botvaerk/profile.md` first; it overrides the defaults.

## Improve it
Open a PR to this repo (same branch rules as the `branching` skill). Bump `version` in the changed plugin's `.claude-plugin/plugin.json` and add an entry to `CHANGELOG.md`. Keep skills short and generic: project facts belong in a profile.

## Test the guard
`cd plugins/botvaerk-guard/hooks && python3 -m unittest test_git_guard`

Licence: Apache 2.0, see [LICENSE](LICENSE). Privacy: see [PRIVACY.md](PRIVACY.md). Questions and ideas: [issues](https://github.com/duroflex/botvaerk/issues).
