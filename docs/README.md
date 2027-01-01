# Botværk docs

Start here:

| Read this | When you want to |
|---|---|
| [Quick start](quick-start.md) | Install Botværk and take a first issue through the factory |
| [How it works](how-it-works.md) | Understand stages, gates, roles, the trust boundary and the merge bot |
| [Why it works this way](why.md) | See the reasoning, and what we considered and did not do |
| [Proof](proof.md) | Check real runs |
| [Migrate](migrate.md) | Update a project from an older version |
| [Contributing](contributing.md) | Who may send changes, and how to run the tests |

Reference, one topic each:

| Topic | Doc |
|---|---|
| The check engine, `doctor`, waivers, the manifest | `toolkit/README.md` |
| Trunk flow with the merge bot | `toolkit/docs/trunk-flow.md` |
| Release cut and the owner's one-time ruleset | `toolkit/docs/release-cut.md` |
| Forge seam: how Botværk talks to the code host | [forge-seam.md](forge-seam.md) |
| Branch policy check and ruleset | [branch-policy-setup.md](branch-policy-setup.md) |
| Stage bot | [stage-bot/README.md](stage-bot/README.md) |
| Lean Kanban: metrics, Project mover, alerts | [kanban.md](kanban.md) |
| Weekly flow report and monthly cleanup | [flow-report/README.md](flow-report/README.md) |
| Secret hygiene defaults | [secret-hygiene.md](secret-hygiene.md) |
| Housekeeping and branch cleanup | [housekeeping.md](housekeeping.md), [branch-cleanup.md](branch-cleanup.md) |
| Accessibility gate | [a11y/README.md](a11y/README.md) |
| Design system check | [design-system/README.md](design-system/README.md) |
| Ops runner: agents operate a k3s cluster without a stored key | [examples/ops-runner/README.md](../examples/ops-runner/README.md) |
| Which steps are scripts and why | [scripts-audit.md](scripts-audit.md) |

The playbooks themselves are the skills in `plugins/botvaerk/skills/`. Start with `factory`.
