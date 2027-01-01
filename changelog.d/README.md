# Changelog fragments

Rule: a PR never edits `CHANGELOG.md`. Every PR adds exactly one new file here, so parallel PRs never touch the same lines.

- Name: `<issue>-<topic>.md`, the issue the PR closes (same number as the branch), lowercase, hyphens. Old entries without a known issue: `legacy-<n>-<topic>.md`.
- Content: the changelog text as one markdown bullet (the leading `- ` is optional). Not empty.
- No fragment needed: `docs` branches, or a PR labelled `no-changelog`, or a branch without an issue number.
- Do not bump a `version` in a feature PR either; the version changes only in the release PR.

Release: on a release branch (`claude/chore-<issue>-release-<version with dashes>`, such as `claude/chore-438-release-0-14-0`; branch names take no dots), run `python3 scripts/assemble_changelog.py`. It picks the number from the fragments and the public surface (see `docs/contributing.md`; a version as argument sets it, and 1.0.0 is only reached that way). It writes a `## <version>` section at the top of `CHANGELOG.md` (fragments in filename order), deletes the fragments and sets that number in both plugins, `toolkit/VERSION` and `marketplace.json`; `scripts/check_versions.py` checks that they agree (below 1.0.0 only that the `botvaerk` plugin matches).

Exception: a PR the owner approves to edit `CHANGELOG.md` outside a release (such as the one that introduced fragments) carries the label `changelog-edit`.

CI: `.github/workflows/pr-changelog-fragments.yml` runs `scripts/check_fragments.py` (name, non-empty, a fragment for the branch issue, no `CHANGELOG.md` edit outside a release branch).
