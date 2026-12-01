# Botværk

**Run your project like a small software factory, with Claude doing the work and you keeping the decisions.**

Botværk gives Claude Code a clear way of working: every piece of work is a GitHub issue that moves through six stages (New, Ready, Build, Validate, Deliver, Operate). At each stage Claude loads a short playbook for the role it is playing (spec writer, architect, reviewer, QA, DevSecOps and more), leaves a hand-over note on the issue, and stops at the gates where you decide: which solution, which spec, what merges, what ships.

**Who it's for:** builders who want to ship something close to enterprise grade with Claude doing most of the work, not vibe-code a prototype. It is deliberately thorough: specs before code, small PRs, ADRs, security, privacy and compliance checked early, tested releases, SLOs in operation, and nothing merged or shipped without you.

**What you need:** a GitHub repository and the `gh` CLI. Kubernetes and GitOps are only needed for the `deploy`, `environments` and `sandbox` playbooks.

**The name:** *botværk* is northern Danish slang for "robot stuff", in the spirit of *gratværk* and *skiværk*. Here the robot stuff is agentic AI.

## Why it works this way
Each choice is there because the cheaper option fails in a predictable way once Claude does most of the work.

- **One agent, many hats, not a swarm.** One agent loads the playbook for the role it is playing. That keeps one line of context and one point of accountability, and it saves the tokens multi-agent chatter burns. Independence comes where it matters: a fresh sub-agent that didn't write the code reviews it, and a different hat checks each gate.
- **Human gates at the decisions that are expensive to undo.** Solution, spec, merge and prod release need you. Everything between runs on its own, so you decide without babysitting.
- **Shift left.** Security, privacy, compliance, testability, UX and operability are raised in New, answered in Ready and checked in Build. A finding that only shows up in Validate or Operate counts as a process defect, and the missing check moves earlier.
- **GitHub is the only tracker.** One issue is one work item and one PR, and the hand-over notes live on the issue. The next stage starts in a fresh context and reads only the issue, so nothing depends on chat memory.
- **Lean and Kanban, not sprints.** Work is pulled, WIP is limited per stage, the policies are explicit exit checklists, and the line stops on FAIL. Agents finish work faster than people review it, so WIP limits stop half-done work from piling up.
- **"Considered and not done" is a decision.** Every relevant dimension (security, RBAC, secrets, backups, scaling, observability, cost, GDPR) is answered, even when the answer is "not now, because ...". Silence is not allowed.
- **Architecture through ADRs, with the owner.** Agents propose options and a recommendation. You decide, and the ADR records why.
- **Pick the model by task.** A small model watches, a mid model does the work, a top model decides. It steps up when a task is ambiguous, can't be undone, or has already failed once. Quality goes where judgement is needed and cost goes down everywhere else.
- **GitOps and least privilege in operations.** Changes reach a cluster only through a PR and the GitOps controller, and agents propose cluster commands instead of running them. Environments have stated stability targets. Sandboxes live exactly as long as their PR and are cleaned up provably.
- **Generic core, project profile on top.** The playbooks stay project-agnostic and each project's `.botvaerk/profile.md` overrides them. Anything specific to one product stays in that product's repo.

It draws on Anthropic's AI-native SDLC playbook, the BMAD method (gate verdicts), GitHub Spec Kit, the Kanban Guide, Google's SRE book and pstack. Sources are linked in the `factory` skill.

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

## About the author
I'm a software architect and engineering leader with 15+ years of hands-on development and 7+ years in engineering leadership. I've owned the application architecture for device-management and event-processing systems in transport and logistics. I've also been responsible for security, compliance and incident management for a product used by enterprise customers, and I helped shape how a 60-person department of five teams worked with Agile. Botværk is my attempt to bring those practices to teams where AI agents write much of the code.

- I ran pentests, vulnerability scanning, risk management and the technical side of ISAE 3000 assurance. That's why security and compliance are gates in the pipeline and not a review at the end. Evidence is produced as the work happens, so nobody has to reconstruct it at audit time.
- I owned the incident process for a production product: assembling the task force, briefing management, keeping customers updated and running post-mortems. That's why there's a dedicated DevSecOps/SRE playbook, and why operability is a concern from the first stage, not after go-live.
- I owned the architecture for two core systems and set up their monitoring across hosts and containers. That's why every architecture decision gets a written record with the owner's sign-off, and why non-functional requirements are checked on every change.
- I worked with dependency-risk and vulnerability scanning, including SBOMs, at three companies. That's why supply-chain checks (pinning, dependency audits, SBOMs) are part of shift-left and not optional.
- I helped lead how a five-team department worked. That's why flow has a role of its own (the flow manager), and why the process is written down as explicit playbooks rather than tribal knowledge.

## Improve it
Open a PR to this repo (same branch rules as the `branching` skill). Bump `version` in the changed plugin's `.claude-plugin/plugin.json` and add an entry to `CHANGELOG.md`. Keep skills short and generic: project facts belong in a profile.

## Test the guard
`cd plugins/botvaerk-guard/hooks && python3 -m unittest test_git_guard`

Licence: Apache 2.0, see [LICENSE](LICENSE). Privacy: see [PRIVACY.md](PRIVACY.md). Questions and ideas: [issues](https://github.com/duroflex/botvaerk/issues).
