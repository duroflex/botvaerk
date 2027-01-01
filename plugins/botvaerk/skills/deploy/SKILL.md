---
name: deploy
description: "Deployment playbook (GitOps release pattern). Use when shipping, checking, pausing or rolling back a release: PR checks, release to a `release` branch, GitOps controller sync."
---

# Deploy playbook

Read `.botvaerk/profile.md` first; it overrides defaults here. Workflow names, schedule, namespaces,
GitOps tool and environments come from the profile.

One role: **release manager**. Deploys always move through Git: you move Git and the GitOps controller moves the cluster, never `kubectl apply` or `helm install` by hand. Beyond read-only checks, `kubectl` is allowed only on clusters the profile's `Cluster access` grant names, production included, for diagnosis and healing (see `devsecops`, Boundaries): never break anything, prefer reversible actions, make any lasting change through a PR, and say what you did afterwards.

## How the flow works
```
PR ──merge──▶ main ──(scheduled, or "Run workflow")──▶ release ──GitOps controller──▶ cluster
```
1. **Every PR is checked** in CI: tests, chart renders, image builds, security scans. If the platform can't enforce them as required, the release run re-runs them on the commit being released.
2. **Release run** (scheduled, or by hand) releases everything new on `main` together:
   - nothing new: stop, nothing deploys;
   - run or confirm the checks on that commit (all green or stop);
   - build and push each changed image once, scan it, pin tag and digest in the release values;
   - move `release` to that commit.
   Each job has only the rights it needs.
3. **The GitOps controller** watches the chart on `release` and syncs. The cluster runs the image CI built, never a laptop build.

If checks fail, `release` does not move: the cluster keeps the last good release.

## Deliver ends with a hand-over
Deliver is not done when the release run is green. Before the issue leaves Deliver, post on the issue:
- **Release note:** what changed, for whom, and the one-step rollback.
- **Ops hand-over:** what to watch, the SLO, the runbook link, and which data and compliance records were updated (`compliance` skill).
Templates: `factory/references/artifacts.md`.

**Deliver exit checklist:** release note written; rollback step named; ops hand-over complete; records updated; the owner authorised the release; live and healthy.

**Deliver to Operate gate:** post a gate comment (`factory/references/gate.md`). It passes on PASS alone, no owner step. Then the issue closes and `devsecops` takes over in Operate (watch, SLOs, incidents).

## Tasks

### Release now
Run the release workflow by hand on `main`. Read the run summary: it lists the merged PRs.

### Check what is live
- Next release: compare `release...main` on GitHub.
- Deployed: the GitOps UI shows Healthy and Synced when done.
- Cluster state: read-only `kubectl` commands, run by you or the owner.

### Pause deploys
Disable the release workflow. PRs keep merging to `main`; nothing ships until it is enabled again.

### Ship less or more often
Edit the `cron` line of the release workflow via a PR.

### Roll back
Fix forward through Git, always:
1. Revert the bad PR on GitHub and merge the revert into `main`.
2. Run the release workflow by hand.

If the profile defines a rehearsed faster path, it is: move `release` back to the last good commit via the release workflow. Never push `release` by hand, and never use the controller's own rollback button (auto-sync undoes it).

### After a merge or release
List the operator steps the owner must run, as described in the devsecops skill, section "Operator steps after a merge".

### One-time setup
The owner does credential setup and the one-time bootstrap; the agent writes the exact commands and the checklist. With a `Cluster access` grant in the profile the agent may run `kubectl` to diagnose and heal afterwards, within the rule above.

## Troubleshooting (typical)
| Symptom | Likely cause | Do |
|---|---|---|
| Release run red at tests | a merged PR broke them | fix or revert on `main`, run again |
| Release run red at push | `release` protection, or CI lacks write | fix workflow permissions |
| Controller OutOfSync for long | it can't read the repo | check the repo connection |
| Pod ImagePullBackOff | pull secret missing or expired | rotate it (owner) |
| Resource not permitted in project | chart got a new object kind | allow the kind in the controller project via PR |
| Scheduled run didn't happen | schedules pause after 60 days without repo activity | re-enable the workflow |

## Never
Run `kubectl` beyond read-only checks without a `Cluster access` grant in the profile, apply or install by hand instead of through Git, push `release` or `main`, keep prod credentials in the repo, or ship with a red check.

Tiers, stability targets and the promotion path: see the `architect` skill, `references/environments.md`.
