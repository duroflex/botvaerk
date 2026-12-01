# Botværk

A Claude Code plugin marketplace with one plugin, `botvaerk`: a project-agnostic agentic SDLC.
One agent runs six stages (New, Ready, Build, Validate, Deliver, Operate), loads a playbook per role, and
asks the owner at the gates. Includes a git guard hook that enforces the branch strategy.


## What is in `botvaerk`
- Skills: `factory` (pipeline, with gate and artifact references), `outcome-loop`, `discovery`, `spec`, `ux`, `architect` (with ADR template and dimensions checklist), `compliance`, `devsecops` (Build security and Operate), `reviewer`, `qa`, `deploy`, `flow`, `branching`, `environments`, `sandbox` (per-PR throw-away environments with proven cleanup).
- Hook: `git_guard.py` blocks commits on protected branches, pushes to them, plain `--force`, bad branch names and `gh pr merge`.
- Templates: `plugins/botvaerk/templates/profile.md` and `config.json`; `plugins/botvaerk/templates/sandbox/` (PR generator, project fence, guard-rails chart and alerts for sandboxes; copy the `guardrails/` folder into your repo and rename `Chart.yaml.example` to `Chart.yaml`).

## Install
One step:
```
/plugin install botvaerk --marketplace duroflex/botvaerk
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
    "botvaerk@botvaerk": true
  }
}
```

## Set up the profile
1. Copy `plugins/botvaerk/templates/profile.md` to `.botvaerk/profile.md` in your project and fill it in (owner, merger, areas, gates, WIP limits, compliance regimes, environments, ADR location, project skills, standing defaults, cost rules).
2. Optional: copy `plugins/botvaerk/templates/config.json` to `.botvaerk/config.json` to change protected branches, branch prefix or allowed types for the hook. Defaults: `["main","release"]`, `claude/`, `feat,fix,chore,docs,eval,sec`.
3. Put project-specific things (threat model, cluster watch, test slot, discovery, spec, ux, compliance, flow, reviewer, qa) in the project's own skills and list them in the profile.

Every generic skill reads `.botvaerk/profile.md` first; it overrides the defaults.

## Improve it
Open a PR to this repo (same branch rules as the `branching` skill). Bump `version` in `plugins/botvaerk/.claude-plugin/plugin.json` and add an entry to `CHANGELOG.md`. Keep skills short and generic: project facts belong in a profile.

## Test the hook
`cd plugins/botvaerk/hooks && python3 -m unittest test_git_guard`

Licence: Apache 2.0, see [LICENSE](LICENSE).
