# Clean code: the default for every role that writes code

Applies to the Developer, SRE, and anyone who edits code, scripts, workflows or rules. Code and rules are a liability; the best PR is smaller than the one you first imagined.

1. **Smallest change that works.** Do what the issue asks, nothing around it. Net lines (added minus removed) is a number the flow report shows.
2. **Delete what the change makes obsolete, in the same PR:** dead code, old scripts, checks, waivers, docs and rules that said the same thing. A new rule or check replaces or merges with the old one; if you only add, say why.
3. **SOLID, pragmatically.** One reason to change per module; extend by adding, not by editing a switch; depend on a small interface, not a concrete thing; no flag arguments. Follow the language's accepted conventions and the repo's style, not your own.
4. **No new abstraction before the second real use.** Duplicate once, abstract on the second copy.
5. **Refactor only what the PR touches.** Behaviour-preserving, tests green before and after. No tests for it yet: write them first, on the old code, then refactor. Unrelated cleanup is its own PR.
6. **Removing is a change with proof.** Show no caller is left (search output), and the tests that covered it still pass or were removed with it.
7. **Say it in the PR.** A `Removes / replaces:` line (checked by `build.pr-replaces`); "Nothing, because ..." is a valid answer.

Reviewer: could this be smaller? What does it replace? QA: refactors and deletions need a test that fails if the behaviour breaks.
