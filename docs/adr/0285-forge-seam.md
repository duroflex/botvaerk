# 0285. Forge seam: Botværk talks to the code host through one small interface

- Status: accepted; everything under `toolkit/` is behind the interface (#523, 2027-01-01), the scripts follow
- Date: 2026-12-13
- Decided by: the owner (decision card in the project thread "Make Botværk forge-independent", option 1, 2026-12-13)
- Issue: #285

## Context
Botværk's check engine is plain Python, but about 25 modules and scripts call GitHub directly (`gh_rest.py`, the client `botvaerk_gh.py`, `gh`, `api.github.com`) and the workflows hold logic. Moving to GitLab or Forgejo would mean touching all of them. The owner wants Botværk not married to GitHub, without a big rewrite.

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

## Decision (the owner chose option 1)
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

## Amendment 2026-12-22: one read-only exception (#415)
Decided by: the owner (decision card in the project thread, "Allow this one exception", 2026-12-22). It changes the rule they set on 2026-12-13 for this one file.
- **Exception:** `plugins/botvaerk-guard/hooks/content_guard.py` is added to `.botvaerk/forge-seam-allowlist.json`, the one addition to a list that otherwise only shrinks.
- **Scope:** this file only, read calls only (GET through its one `gh()` helper). `test_content_guard.py` (`ReadOnlyForge`) fails on a write call or another way to GitHub.
- **Reason:** the installed pre-push hook must run standalone and cannot import the Forge package.
- **Removed when:** the hook is installed with, or can import, the Forge package.

## Amendment 2026-12-23: the guard has its own host file (#525)
- The hook's calls moved to `plugins/botvaerk-guard/hooks/forge_github.py`, a second plug-in place that `build.forge-seam` names itself. Still read only, and `test_content_guard.py` (`ReadOnlyForge`) still guards that.
- The allowlist is empty; the exception above is gone.
