---
name: sandbox
description: Throw-away environment playbook. Use when work needs a place to try things and then delete it: a spike, trying a component before its ADR is decided, a multi-part end-to-end test, a destructive or chaos test, or reproducing an incident.
---

# Sandbox playbook

Read `.botvaerk/profile.md` first (section "Sandboxes"); it overrides defaults here. If sandboxes are
not enabled there, stop and tell the owner.

A sandbox is a small, named, short-lived place with hard limits. It is deleted after use, and you
**prove** it is gone. Templates (plain YAML, copy into your own chart or GitOps repo) are in
`templates/sandbox/`: `rbac.yaml`, `admission-policy.yaml`, `namespace.yaml`, `reaper-cronjob.yaml`.

## When to use
- A spike, or trying a component before its ADR is decided (this gives the owner facts, not a guess).
- A multi-part end-to-end check, a destructive or chaos test, reproducing an incident.
- Not for normal PR tests: the **test** tier does that. Not for anything that must live longer than a few hours.
- Synthetic data only. Never real personal data, never secrets copied from another tier.

## Which technology
- **Default: one namespace per sandbox.** Cheapest and simplest; the quota, limit range and network policy do the fencing.
- **vcluster** (a virtual cluster inside a namespace) only if the task must test cluster-wide things: CRDs, operators, cluster RBAC. It is a new component, so it needs its own ADR first (`architect` skill).
- Considered and not done: k3d or kind (needs a container runtime, heaviest, adds nothing a namespace lacks).

## Only the parts needed
Deploy just the components the task touches. Stub or skip the rest. A smaller sandbox is cheaper, faster and has less to clean up.

## Naming and marking
- Name `sbx-<issue>-<short>`, for example `sbx-42-redis-spike`.
- Labels `botvaerk.dev/sandbox=true` and `botvaerk.dev/issue=<n>`; annotation `botvaerk.dev/expires-at=<RFC 3339 UTC, ends in Z>`.
- Everything you create inside carries the same labels, so cleanup can find it.

## Guard rails (all in `namespace.yaml`)
- ResourceQuota and LimitRange, default-deny NetworkPolicy (open only what is needed), pod security `restricted`.
- No ingress from outside. No access to test, staging or prod.
- Caps (defaults; the profile overrides): **1 sandbox at a time, 2 hours lifetime, 2 CPU, 4 GiB memory, 10 GiB storage.**
- Need more? Ask the owner and record the new cap in the profile. Do not edit a quota inside a sandbox.

## Rights: `sandboxer` plus an admission policy
- A dedicated `sandboxer` ServiceAccount does the work. The agent never uses cluster-admin.
- Kubernetes RBAC cannot limit by name prefix or label. So the ClusterRole (`rbac.yaml`) is wide for writes, and a **ValidatingAdmissionPolicy** (`admission-policy.yaml`) narrows it: `sandboxer` may only create or delete namespaces named `sbx-*` with the sandbox label, must set an expiry, and may only write inside such namespaces. Admission policy is built into Kubernetes 1.30 and later, so no new component.
- The policy also stops changes to the quota, limit range and default-deny policy, and restricts the reaper to deleting sandboxes.
- Limits of this: RBAC reads stay cluster wide (no Secret reads are granted). Cluster-scoped writes (CRDs, ClusterRoles, webhooks) are refused, which is why those tasks need vcluster.
- **The operator applies this once** (the agent never changes the cluster itself; follow `devsecops`). Record who and when in the profile.

## The one exception to GitOps-only
Normally a change reaches a cluster only through a PR and GitOps. A sandbox lives about two hours, so a PR per sandbox is waste. The `sandboxer` may therefore apply a sandbox directly. Limits:
- Only inside `sbx-*` namespaces, enforced by the policy above, not by good manners.
- Anything worth keeping goes back into Git through a normal PR.
- The RBAC, the policy and the reaper themselves ARE shipped through GitOps by the project.

## Lifecycle
1. **Check none is left over.** List namespaces with the sandbox label. Over the cap? Delete expired ones or stop and ask. Do this at the start of every session that uses sandboxes.
2. **Create.** Fill the `namespace.yaml` placeholders and apply. Comment on the issue: name, expiry, parts deployed, why.
3. **Work.** Keep notes and output on the issue, not in the sandbox.
4. **Delete.** Delete the namespace as soon as the work is done. Do not wait for the reaper.
5. **Prove clean.** Run each check and paste the output on the issue:
   - [ ] The namespace is gone (`get namespace <name>` says NotFound).
   - [ ] No cluster-scoped leftovers with the sandbox label or the sandbox name: PersistentVolumes, ClusterRoles and ClusterRoleBindings, CRDs, validating and mutating webhooks.
   - [ ] No GitOps application, or other controller object, points at the sandbox.
   - [ ] The sandbox label lists nothing for this issue.
6. **Post the proof** as an issue comment, exactly:
   ```
   ### Sandbox cleanup (#<issue>)
   Sandbox: sbx-<issue>-<short>  created <time>  deleted <time>
   - [x] namespace gone (output: ...)
   - [x] no cluster-scoped leftovers (output: ...)
   - [x] no GitOps app pointing at it (output: ...)
   Result: CLEAN | LEFTOVERS: <list, and the issue to remove them>
   ```
   Leftovers are never ignored: they get a fix now, or an issue and a note to the owner.

## Reaper and sleeping machines
- `reaper-cronjob.yaml` runs every 15 minutes and deletes sandboxes whose expiry has passed. It is a safety net, not the plan.
- If the machine slept, runs were missed. `startingDeadlineSeconds` lets a late run still start, and the start-of-session leftover check catches the rest. Expiry is checked by the clock, so a sandbox that expired during sleep is removed at the next run.
- The reaper image is a project choice under the `architect` rules (owner decides, ADR) and is pinned by digest.

## Considered and not done
- A preview environment for every PR: costly, and the test tier already covers PR validation.
- Cloud ephemeral-environment services: paid and external, so data leaves the machine.
- Letting sandboxes reach test, staging or prod: the blast radius is too big.
- k3d or kind: heavier than a namespace, needs a container runtime.
- vcluster by default: a new component that most tasks do not need.
- Trusting the agent to remember cleanup: the reaper and the proof exist because memory fails.
