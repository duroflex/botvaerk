- **Breaking for projects that call Botværk's reusable workflows** (#386): every workflow now has a namespace, `name: "<Group>: <What>"` with a matching file name (groups in `.botvaerk/workflow-groups.json`; new opt-in check `build.workflow-names`). When you move your pin, change the path in `uses:` (also in a manifest `workflow-pin` part) as below. Pins on an older commit keep working. `merge-gate.yml` and `merge-bot.yml` now name different workflows (Botværk's own callers), so a stale path to them fails loudly at startup ("not a reusable workflow"). Job ids and job names, and so required check contexts, are unchanged.

  | Old path under `.github/workflows/` | New path |
  |---|---|
  | `merge-gate.yml` | `reusable-merge-gate.yml` |
  | `merge-bot.yml` | `reusable-merge-bot.yml` |
  | `next-bot.yml` | `reusable-next-bot.yml` |
  | `branch-cleanup.yml` | `reusable-branch-cleanup.yml` |
  | `housekeeping.yml` | `reusable-housekeeping.yml` |
  | `monthly-cleanup.yml` | `reusable-monthly-cleanup.yml` |
  | `refresh-open-prs.yml` | `reusable-refresh-open-prs.yml` |
  | `toolkit-pr.yml` | `reusable-toolkit-pr.yml` |
  | `toolkit-doctor.yml` | `reusable-toolkit-doctor.yml` |
  | `wake-merge-bot.yml` | `reusable-wake-merge-bot.yml` |
  | `branch-policy.yml` (also called by projects) | `pr-branch-policy.yml` |
  | `qa-queue.yml` (also called by projects) | `merge-qa-queue.yml` |

  Botværk's own workflows (nothing to change in your project): `repo-checks.yml` is `pr-checks.yml`, `changelog-fragments.yml` is `pr-changelog-fragments.yml`, `secret-scan.yml` is `security-secret-scan.yml`, `botvaerk-merge-gate.yml` is `merge-gate.yml`, `botvaerk-next-bot.yml` is `merge-bot.yml`, `refresh-prs.yml` is `merge-refresh-prs.yml`, `toolkit-tag.yml` is `release-toolkit-tag.yml`, `botvaerk-branch-cleanup.yml` is `chore-branch-cleanup.yml`, `flow-report.yml` is `chore-flow-report.yml`, `stage-bot.yml` is `chore-stage-bot.yml`; `merge-request.yml` keeps its name.
