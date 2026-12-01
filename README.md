# Botværk

A Claude Code plugin marketplace with two plugins: `botvaerk`, a project-agnostic agentic SDLC, and `botvaerk-guard`, an optional git guard hook.
One agent runs six stages (New, Ready, Build, Validate, Deliver, Operate), loads a playbook per role, and
asks the owner at the gates. The guard plugin enforces the branch strategy with a hook.


## What is in `botvaerk`
- Skills: `factory` (pipeline, with gate and artifact references), `outcome-loop`, `discovery`, `spec`, `ux`, `architect` (with ADR template and dimensions checklist), `compliance`, `devsecops` (Build security and Operate), `reviewer`, `qa`, `deploy`, `flow`, `branching`, `environments`, `sandbox` (per-PR throw-away environments with proven cleanup).
- Templates: `plugins/botvaerk/templates/profile.md` and `config.json`; `examples/sandbox/` (PR generator, project fence, guard-rails chart and alerts for sandboxes; kept outside the plugin folder so the plugin stays directory-clean; copy the `guardrails/` folder into your repo).

## What is in `botvaerk-guard`
- CI check: `.github/workflows/branch-policy.yml` is a reusable workflow with the same branch rule (see `docs/branch-policy-setup.md` for how to call it and set the ruleset).
- Hook: `git_guard.py` blocks commits on protected branches, pushes to them, plain `--force`, bad branch names and `gh pr merge`.
- Optional. Without it the branch rules in the `branching` skill still apply as instructions, backed by GitHub branch protection.
- Projects that already use `.botvaerk/config.json` keep working: the guard reads the same file.

## Install
`botvaerk` (from the plugin directory, or from this marketplace):
```
/plugin install botvaerk --marketplace duroflex/botvaerk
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
1. Copy `plugins/botvaerk/templates/profile.md` to `.botvaerk/profile.md` in your project and fill it in (owner, merger, areas, gates, WIP limits, compliance regimes, environments, ADR location, project skills, standing defaults, cost rules).
2. Optional: copy `plugins/botvaerk/templates/config.json` to `.botvaerk/config.json` to change protected branches, branch prefix, allowed types or `require_issue_types` for the guard (`botvaerk-guard`). Defaults: `["main","release"]`, `claude/`, `feat,fix,chore,docs,eval,sec`; issue number required for `feat,fix`.
3. Put project-specific things (threat model, cluster watch, test slot, discovery, spec, ux, compliance, flow, reviewer, qa) in the project's own skills and list them in the profile.

Every generic skill reads `.botvaerk/profile.md` first; it overrides the defaults.

## Improve it
Open a PR to this repo (same branch rules as the `branching` skill). Bump `version` in the changed plugin's `.claude-plugin/plugin.json` and add an entry to `CHANGELOG.md`. Keep skills short and generic: project facts belong in a profile.

## Test the guard
`cd plugins/botvaerk-guard/hooks && python3 -m unittest test_git_guard`

Licence: Apache 2.0, see [LICENSE](LICENSE).
