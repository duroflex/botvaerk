# Sandbox playbook

_Sandboxes are a knowledge domain, not a role. The Architect owns the environment pattern ([environments](../../architect/references/environments.md)); DevSecOps/SRE runs environments and sandboxes._

Read `.botvaerk/profile.md` first (section "Sandboxes"); it overrides defaults here. If sandboxes are
not enabled there, stop and tell the owner.

A sandbox is a small, named place with hard limits. **It lives as long as its PR.** It stays up while
the work iterates, and it is removed when the work is finished. You **prove** it is gone.
Templates (plain YAML, copy into your own GitOps repo) are in the Botværk repo under [`examples/sandbox/`](https://github.com/duroflex/botvaerk/tree/main/examples/sandbox), not in the plugin:
`applicationset.yaml`, `appproject.yaml`, `guardrails/` (a tiny Helm chart) and `alerts.yaml`.
Copy the `guardrails/` folder into your repo as it is.

## Rules
- **Lifetime is the PR.** New commits from any role on the PR branch update the sandbox. That is the iteration loop.
- **Torn down only when the work is finished:** the PR is merged or closed, or the `sandbox` label is removed. A failed run is never a reason to tear down. Fix it and push again.
- **Never depend on a workstation being online.** Creation, updates, teardown and safety nets all run inside the cluster that hosts the sandbox. Only the `local` tier lives on a laptop; test, staging and prod will not.
- Synthetic data only. Never real personal data, never secrets copied from another tier.

## When to use
- A spike, or trying a component before its ADR is decided (this gives the owner facts, not a guess).
- A multi-part end-to-end check, a destructive or chaos test, reproducing an incident.
- Not for normal PR tests: the **test** tier does that.

## Which technology
- **Default: one namespace per sandbox.** Cheapest and simplest; the quota, limit range and network policy do the fencing.
- **vcluster** (a virtual cluster inside a namespace) only if the task must test cluster-wide things: CRDs, operators, cluster RBAC. It is a new component, so it needs its own ADR first (`architect` skill).

## How it works: a GitOps PR generator
The reference is Argo CD, using the ApplicationSet `pullRequest` generator (part of Argo CD, so no new
component and no new image). Flux or other GitOps tools can do the same with their own equivalent.

1. Someone adds the label `sandbox` to a PR. The PR branch contains a `sandbox/` path (a kustomization or a small Helm wrapper) that lists **only the parts this work needs**, for example a values file for the project chart.
2. Two ApplicationSets (`applicationset.yaml`) use the same generator. They poll GitHub every 5 minutes and make two Applications for each open PR with the label:
   - `sbx-<pr>-guardrails` (project `sandbox-guardrails`): the `guardrails/` chart renders the Namespace, ResourceQuota, LimitRange and network policies. It comes from the **release branch** (the branch that ships, so it follows the release cadence), never from the PR. The Namespace is a real manifest, so pruning deletes it.
   - `sbx-<pr>` (project `sandbox`): the PR's `sandbox/` path at the PR head commit. It does not create the namespace; it retries until the guard rails have.
   The result: a PR can neither create namespaces nor loosen guard rails.
3. Sync is automated with prune and self-heal, plus retry. Each new commit gives a new head commit, and Argo syncs it.
4. When the PR is merged or closed, or the label is removed, the PR leaves the generator's set. Both Applications are deleted, and their finalizers prune everything, including the Namespace.
5. The generator needs one read-only GitHub token (fine-grained: Pull requests read, Metadata read, only this repo). The operator creates it as a Secret; its name goes in the profile.

Naming: namespace and Application are `sbx-<pr number>`. Labels `botvaerk.dev/sandbox=true` and `botvaerk.dev/pr=<n>` are set by the guard-rails chart.

## The fence (`appproject.yaml`)
Two Argo AppProjects, one per Application:
- `sandbox-guardrails`: cluster-scoped kinds only `Namespace`; namespaced kinds only ResourceQuota, LimitRange and NetworkPolicy.
- `sandbox` (the PR's content): no cluster-scoped kinds at all (empty cluster whitelist); common workload kinds only. No ResourceQuota, LimitRange, NetworkPolicy, Role, RoleBinding, no CRDs, no webhooks.
- Both: destinations only namespaces `sbx-*` on the in-cluster server, and only the project repo as source.
- Only repo writers can label PRs, and a PR from a fork never matches the generator.
- Cluster-scoped tests (CRDs, operators, cluster RBAC) are refused by the fence. That is what vcluster would be for.

## Guard rails (`guardrails/`)
- ResourceQuota and LimitRange, default-deny NetworkPolicy plus an allow for same-namespace traffic and DNS, pod security `restricted`.
- No ingress from outside. No access to test, staging or prod.
- Caps (defaults; the profile overrides): **max 2 open sandboxes at a time; each has quota 2 CPU, 4 GiB memory, 10 GiB storage.**
- Need more? Ask the owner and record the new cap in the profile. Do not edit a quota inside a sandbox.
- Images: public or cached only for now (see "Considered and not done").

## Safety nets (all in the cluster)
- **The generator is the source of truth.** If a PR is closed while the cluster is down, the next generator run after it starts removes the Application. Nothing depends on the agent being alive.
- **Alerts** (`alerts.yaml`, Prometheus): `SandboxCountHigh` when more sandbox namespaces exist than the cap, and `SandboxOrphan` for a sandbox namespace older than an hour with no matching Argo Application (either of the two names counts). The orphan alert needs the Argo Application metric through kube-state-metrics custom resource state; if the project cannot provide that, use the count alert only and say so in the profile. Sandbox pods never page: other rules exclude `sbx-.*` namespaces.
- **Idle review.** The Flow manager's flow review lists open `sandbox` PRs with no commit for 7 days and asks the owner. Removing the label tears the sandbox down.

## Agent workflow
1. Add the `sandbox` label to the PR (the branch already has `sandbox/`).
2. Wait for the Application to be Synced and Healthy (read-only checks).
3. Test.
4. Push fixes (any role). Repeat from step 2.
   - If a push seems ignored, the Application is probably stuck behind a failing sync: Argo keeps retrying the **original** commit of a failed sync. It sees the new push but does not use it until the retries end (limit 5 with backoff up to 10 min is about 25 min) or someone clicks Terminate in the Argo UI. `retry.refresh: true` does not change this. So give the sandbox work app a low retry limit (for example limit 2, backoff 1m, factor 2, max 3m) and keep Terminate as the fallback; the guard-rails app keeps its longer retry. Ask the operator to click Terminate; the agent never does.
   - Read-only cluster checks: avoid jsonpath with inner quotes or escaped dots; use `-o custom-columns=` instead.
5. When the work is finished: merge or close the PR, or remove the label.
6. Verify it is gone, then post the proof.

The agent does not apply sandbox changes to the cluster by hand (they ship through GitOps) and never deletes a sandbox because a run failed; `kubectl` for diagnosis and healing follows the profile's `Cluster access` grant. Changes to the ApplicationSet, AppProject, guard-rails chart and alerts go through a normal PR and GitOps, and the operator applies the one-time bootstrap (follow `devsecops`).

## Prove clean
Run each check with read-only commands and paste the output on the issue:
- [ ] The namespace `sbx-<pr>` is gone (NotFound).
- [ ] No Argo Application `sbx-<pr>` or `sbx-<pr>-guardrails` is left.
- [ ] No PersistentVolumes bound to it, and no cluster-scoped leftovers with the sandbox label.

Post it as an issue comment, exactly:
```
### Sandbox cleanup (#<issue>, PR #<pr>)
Sandbox: sbx-<pr>  created <time>  removed <time>
- [x] namespace gone (output: ...)
- [x] no Application left (output: ...)
- [x] no PVs or cluster-scoped leftovers (output: ...)
Result: CLEAN | LEFTOVERS: <list, and the issue to remove them>
```
Leftovers are never ignored: they get a fix now, or an issue and a note to the owner.

## End-to-end self-test
Run this after setting up or changing the generator, the fence or the guard rails. The agent can do it with `gh` and read-only cluster checks.
1. Open a tiny draft PR that adds `sandbox/` with one ConfigMap. Add the label `sandbox`. Expect: Application Synced, namespace exists with the guard rails.
2. Push a commit that changes the ConfigMap. Expect: the ConfigMap in the cluster is updated.
3. Negative cases, one at a time, each removed again afterwards: a ClusterRole in `sandbox/`, a NetworkPolicy in `sandbox/`, a Namespace in `sandbox/`. Expect: Argo refuses each (the fence).
4. Close the PR. Expect: both Applications, the namespace and everything in it are gone. Post the proof.

## Considered and not done
- Agent-driven create with a fixed 2 hour cap: dropped, because real work iterates and a timer tears down work in progress.
- Workstation timers or a laptop reaper: never assume a workstation is online.
- An in-cluster CronJob reaper that polls GitHub: it needs a new image, and the generator already does this job.
- k3d or kind: heavier than a namespace, needs a container runtime.
- vcluster by default: a new component that most tasks do not need.
- Copying image pull secrets into sandboxes: secrets would be spread around. Private images need a separate owner decision first.
- A preview environment for every PR: costly, and the test tier already covers PR validation.
- Cloud ephemeral-environment services: paid and external, so data leaves the machine.
- Letting sandboxes reach test, staging or prod: the blast radius is too big.
