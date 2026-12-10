# Environment tiers

_Environments are a knowledge domain, not a role. The Architect owns the environment pattern (tiers, targets, promotion); DevSecOps/SRE runs the environments and sandboxes ([sandbox](../../devsecops/references/sandbox.md))._

Read `.botvaerk/profile.md` first. It lists the tiers the project has, and it overrides the numbers here.

## The tiers
| Tier | Purpose | Stability target (default) | Changes how | Data |
|---|---|---|---|---|
| local | owner's dev machine or cluster | best effort | anything, by owner or agent | synthetic, or the owner's own |
| sandbox | throw-away experiments | none, lives as long as its PR | agent, within caps | synthetic only |
| test | shared slot(s) to validate a PR | may break and be reset; usable when needed | test workflow | synthetic only |
| staging | prod-like rehearsal of release candidates | 99% monthly; fixed within 1 working day | release candidates only, same pipeline as prod | synthetic or anonymised, never real personal data |
| prod | real users | SLO, e.g. 99.5% monthly, with an error budget | owner-authorised release only | real; full compliance rules |

When the error budget of prod is spent, freeze changes except fixes until it recovers.

## Parity
- Every tier uses the same mechanisms: quotas, limits, policies, GitOps. Only the sizes differ.
- A bug that shows in prod but not in staging means parity is broken. Fix the gap, not just the bug.

## Promotion
```
PR ──▶ main ──▶ test ──▶ staging ──▶ prod
```
- The same artifact moves up: one image digest, built once. Never rebuild for a higher tier.
- Config differs per tier, code and image do not.
- Each step needs its checks green. Prod also needs the owner's authorisation (see `deploy`).

## Alerting
- Sandbox and test failures never page anyone. They are reset or deleted.
- Staging and prod alerts do page, at the level the profile sets.

## Who owns tier health
DevSecOps, in the Operate stage. It watches the targets, reports SLO status, and opens a `source:operate` issue when a target is missed or an alert keeps coming back.

## Adding a tier
1. Write what it is for and why an existing tier is not enough.
2. Set its stability target, change path, data rule and alert rule.
3. If it adds a component or cost, follow the `architect` skill.
4. Add it to the profile table.

## Tiers the project does not have yet
List them in the profile as "not yet", with the reason. That is a recorded decision, not a gap.

## How the profile overrides this
The profile may change any target, name, count of test slots, or alert level. Where it is silent, the defaults above apply.

## Never
- Put real personal data in any tier except prod.
- Promote by rebuilding, or skip a tier on the path.
- Let a sandbox or test environment reach prod data or secrets.

## Considered and not done
- A staging tier before prod exists: nothing to rehearse yet. Add it when the first prod release is planned.
- A per-PR environment for every PR: cost and noise. Test slots cover it; use a sandbox for special cases.
- Real personal data outside prod, even "just to reproduce a bug": too risky. Use synthetic or anonymised data.
- Paging for sandbox and test: they are meant to break.
