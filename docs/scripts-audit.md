# Scripts and hooks audit (issue #42)

Rule (owner): a step with a deterministic expected result is a script or a blocking hook, not agent reasoning. It saves tokens and removes variance. `plugins/botvaerk` stays free of scripts, hooks, shebang files, build files and command code blocks, so hooks live in `plugins/botvaerk-guard` and other scripts in `scripts/` (or `.github/scripts/`).

| Step | Skill | Deterministic? | Becomes | Reason |
|---|---|---|---|---|
| Branch name `claude/<type>-<issue>-<topic>`, allowed type | branching, reviewer, self-check | yes | already hook (`git_guard.py`) and CI (reusable `pr-branch-policy.yml` running engine check `build.branch-name`) | exists; prose now says "run/see the check" |
| `Closes #N` matches the branch issue, one issue per PR | branching, reviewer, self-check | yes | engine check `build.pr-closes`, run in CI by `pr-branch-policy.yml` | exists in CI; the engine check also runs locally |
| PR body has a "How it was verified" block with real output | self-check, reviewer | partly: presence yes, truth no | engine check `build.pr-evidence` (presence); reviewer still judges the content | presence is a pattern match; whether the output is real needs judgement |
| Type or label of the PR/issue (`stage:` label) | factory, flow | yes for "label exists", no for "right label" | stays prose | needs the verdict; label existence is a one-line `gh` lookup, low value |
| Mergeable (no conflicts with `main`, no overlap with open PRs) | branching, self-check | yes | engine checks `build.ready-means-ready` (conflict, QA) and `build.no-file-overlap` (WARN), plus the `refresh-open-prs` guard that drafts the PR | decided 2026-12-10 (#134); GitHub's own flag is the source |
| PR size under about 400 changed lines | branching, reviewer | yes | stays prose, candidate later | needs a "generated files" judgement; not worth a script yet |
| Changelog fragment per PR, no `CHANGELOG.md` edit outside a release, fragment names | branching, self-check | yes | script `scripts/check_fragments.py` plus own workflow `pr-changelog-fragments.yml` (issue #49) | pure pattern match on the branch, labels and changed files |
| Assemble fragments into a version section | release | yes | script `scripts/assemble_changelog.py <version>` | deterministic, filename order |
| `plugin.json` version equals newest `CHANGELOG.md` heading; from 1.0.0 one version everywhere | self-check, README | yes | script `scripts/check_versions.py` plus CI | pure comparison, easy to forget |
| `plugins/botvaerk` has no scripts, hooks, shebangs, build files or fenced command blocks | README, devsecops | yes | script `scripts/check_plugin_dir.py` plus CI | the plugin-directory validator rejects these; catch it before submission |
| Commit on protected branch, plain `--force`, `gh pr merge` | branching | yes | already hook (`botvaerk-guard`) | exists |
| Attribution lines in commit and PR body | self-check | yes | stays prose, candidate later | differs per session; no stable pattern |
| Secret file names in the diff stat | self-check, devsecops | yes | already CI (gitleaks in `security-secret-scan.yml`) | exists |
| Actions pinned by commit SHA | devsecops | yes | stays prose, candidate later | a small script could check `uses:` lines; not in this PR |
| Spec criteria measurable, ADR alternatives, decision card quality | spec, architect, self-check | no | stays prose | needs judgement |
| Evidence is real, review findings, security review, QA verdicts | reviewer, qa, devsecops | no | stays prose | judgement |

## What was built
- `scripts/check_plugin_dir.py`: forbidden content in a plugin folder.
- `scripts/check_versions.py`: both plugins, `toolkit/VERSION` and `marketplace.json` against `CHANGELOG.md` (below 1.0.0 only the `botvaerk` plugin).
- `scripts/check_fragments.py` and `scripts/assemble_changelog.py` (#49): changelog fragments in `changelog.d/`, see `changelog.d/README.md`.
- `scripts/test_scripts.py`: tests for all of them. Run `python3 -m unittest discover -s scripts`.
- `.github/workflows/pr-checks.yml`: runs the tests and these script checks on every PR.
- `.github/workflows/pr-own-checks.yml`: runs the engine's pull request checks through the reusable workflow.
- `.github/workflows/pr-changelog-fragments.yml`: runs `check_fragments.py` on every PR; a separate file on purpose, so parallel PRs do not edit the same workflow.
