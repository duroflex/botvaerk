# 0285. Forge seam: Botværk talks to the code host through one small interface

- Status: proposed
- Date: 2026-12-13
- Decided by: Dad (decision card in the project thread "Make Botværk forge-independent"; Dad said yes to the idea, the card confirms this wording)
- Issue: #285

## Context
Botværk's check engine is plain Python, but about 25 modules and scripts call GitHub directly (`gh_rest.py`, `scripts/botvaerk_gh.py`, `gh`, `api.github.com`) and the workflows hold logic. Moving to GitLab or Forgejo would mean touching all of them. Dad wants Botværk not married to GitHub, without a big rewrite.

## Dimensions
| Dimension | Decision |
|---|---|
| Engine | Stays plain Python; all logic lives there |
| Forge calls | One `Forge` interface: PRs, issues, labels, comments, check results, board. GitHub is the only adapter |
| CI | Workflows become thin wrappers that call one CLI command each |
| Config | Rules, owners, classes of service stay as repo data in `.botvaerk/` |
| Migration | Incremental: a module moves behind the seam when it is touched anyway |
| Enforcement | A check `build.forge-seam` fails on a new direct GitHub call outside the adapter; an allowlist of today's offenders only shrinks |
| Testing | Migrated modules are tested against a fake forge, no network |
| Cost / security | No new dependency, no new service, no new token. Token handling is unchanged |
| Rollback | Each module move is its own small PR; revert one without touching the rest |

## Options
1. **One forge interface, incremental, GitHub only (recommended).** Smallest seam that makes a move possible; nothing built that is not used.
2. **Big-bang rewrite with GitHub and GitLab adapters now.** Most complete, but a large PR, a second adapter nobody needs yet, and untested against a real GitLab.
3. **Do nothing.** Free today; the cost grows with every new GitHub call.

## Decision (proposed: option 1)
- Add `toolkit/botvaerk_forge/` with the `Forge` interface and a `GitHubForge` adapter built from the existing `gh_rest.py` and `botvaerk_gh.py`.
- Migrate modules only when touched for another reason, oldest offenders first (merge bot, refresh-prs, next watch).
- Add `build.forge-seam` to the one check engine with a shrinking allowlist.
- Shrink workflows to thin wrappers as they are touched.

## Considered and not done
- **Second adapter (GitLab, Forgejo) now:** no real need; revisit when someone asks.
- **Third-party abstraction library:** a new dependency for a small surface; our needs are about ten calls.
- **Moving config out of the repo:** it already lives in files, which is the portable choice.
- **Separate repo for the interface:** more cogs; revisit only if a second adopter needs it.

## Consequences
- Moving forge later means one new adapter plus new workflow wrappers, not new logic.
- Small ongoing cost: new GitHub calls must go through the interface or CI fails.
- The seam only covers what we migrate; until the allowlist is empty, Botværk is still partly married to GitHub.
