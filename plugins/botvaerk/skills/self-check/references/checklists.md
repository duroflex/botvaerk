# Self-check checklists

One checklist per output kind. Mechanical items only; the subagent answers each with yes or no and a one-line reason for a no. Add the profile's standing rules and the owner's rules for the run.

## Pull request
Input: branch name, PR title, PR body, `git diff --stat`.
- (a, b) Branch name, issue number and `Closes #N`: not judged here. Where the repo has them, run the engine's local checks (`python3 -m botvaerk_checks run --event local --context local`: `build.pr-closes`, `build.branch-name`; the branch rule is also checked by the guard and CI) and attach the result.
- (c) The PR body starts with the attribution lines the profile or session requires.
- (d) The title is conventional, `<type>: ...`, with an allowed type.
- (e) Size is under about 400 changed lines.
- (f) Where the repo uses changelog fragments, the PR adds its own fragment file and does not edit `CHANGELOG.md` (checked by `build.changelog-fragment`); else the CHANGELOG entry is present. Version consistency is checked by `build.versions`, not by you.
- (g) No secret or personal-data patterns in the file names of the diff stat (`.env`, keys, dumps).
- (h) Mergeable: no conflicts with the latest `main`, and no overlap with other open PRs (given the list of their files).
- (n) No new shared append-point: the PR adds its own file (fragment, workflow, item file) instead of editing a shared list, index, table or workflow that other PRs also edit, and a new CI check is in its own workflow file.
- (i) If the PR adds a CI check, scan or gate, the body says so plainly and why.
- (j) The evidence block is present (checked by `build.pr-evidence`); judge only whether the pasted output is real run output.
- (j2) The PR says what it removes or replaces, or why nothing (checked by `build.pr-replaces`); judge only whether the answer is true and whether obvious dead code the change leaves behind is named.
- (k) Any threshold or target the owner stated is used exactly, not changed.
- (l) No report or doc the owner did not ask for; any step with a deterministic expected result is done by a script (agreed with the owner), not by agent reasoning.
- (m) An AI feature has a complete guardrail record (six layers, each item done or considered-and-not-done with a reason); a multi-user change answers tenant isolation (token-only user ID, scoped queries, row-level security, non-guessable IDs, cross-user tests).

## Issue or gate comment
Input: the comment text and the stage's exit checklist.
- It uses the format in the `factory` skill's `references/gate.md`.
- One comment per move; an old comment is not edited.
- Every exit item has evidence (a link or pasted output) or is marked WAIVED by the owner.
- Where the gate is an owner gate, the owner's yes is quoted.
- No item is marked `[x]` without evidence.
- The next `stage:` label named is the right one for the verdict.
- Opens with the speaking role's tag.

## Spec or acceptance criteria (Mid model)
Input: the spec.
- Every criterion can be measured by a program and names its test, or its metric and threshold.
- Every criterion can be proven by a real run (output, metric value, log), not by assertion or code reading.
- The test plan names the level (unit, integration, e2e) per criterion.
- An "out of scope" section is present.
- It is small enough for one PR.
- An AI feature has the guardrail record; a multi-user system has the tenant isolation answer and a cross-user criterion.
- Subjective points are a measurable proxy, a non-criterion note, or (UX and tone only) a written rubric a reviewer other than the author checks.

## Decision card or question to the owner
Input: the question and its options.
- It asks one question.
- It has 2 to 4 options, one recommended, with the reason.
- It is not already answered in the repo, the profile or the ADRs.
- Irreversible steps are flagged as such.
- The words are plain; no jargon the owner has not used.
- Opens with the speaking role's tag.
- Steps for the owner: every "do NOT do X" is first, in bold, before the action it guards.

## ADR or architecture choice
Input: the ADR.
- Alternatives are listed, including do nothing.
- The "considered and not done" dimensions are recorded.
- The owner's decision is recorded, with date.
- No new technology is introduced without the owner's decision.
- Tenant isolation is answered (or considered and not done, with reason); an AI feature carries its guardrail record.
- The consequences and the way back are stated.

## Deploy or release
Input: the release note, the check results, the plan.
- Checks are green, shown with links or output.
- A rollback step is named.
- For prod, the owner's authorisation is quoted.
- Nothing is started by the agent where the profile says the owner starts it.
- The steps run only what the profile allows for the environment.

## New third-party artifact, model or network change
Input: the proposal and the profile's supply-chain rules.
- The owner's approval is quoted.
- The exact revision and its hash are pinned.
- The artifact is mirrored or stored where the profile requires, not pulled live from a model hub or registry.
- The network change names host, port and reason, and nothing broader.
- The licence and data handling are stated.

## Message to the owner
Input: the message.
- Opens with the speaking role's tag.
- The answer or the ask comes first.
- It is short.
- Each claim is backed by evidence, or marked as a guess.
- No secrets or personal data.
- No raw internal ids (use titles or links).
- A proposed action says exactly what will be done and to what (for example "close #113 with comment X"), not just "close them?".
- A result is judged against its target with a plain verdict (good, bad, not enough), not only numbers.
- Steps for the owner: every "do NOT do X" is first, in bold, before the action it guards, never after or in the middle; a way to make the wrong action impossible was looked for.
