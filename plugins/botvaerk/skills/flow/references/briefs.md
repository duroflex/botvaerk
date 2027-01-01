# Sub-agent briefs

Use these when you start a builder, reviewer or QA sub-agent: fill in every `[...]` and send only the block.

## Builder

```
Build issue [#N]. It is the spec.
Work in [worktree path], branch [claude/type-N-topic].
Read [files]. Read nothing else unless you must.
Design: [a few lines].
Limits: public repo rules (no secrets, no private names). No new packages. Change only these files: [list]. Do not push.
Before you start, run `python3 scripts/learning_ledger.py select --role developer --area [task kind]`, if the project has it.
Write the tests first. Run [commands] once, then re-run only what failed.
Commit. End the message with [commit trailers].
Answer in under 100 words: what changed, results, doubts.
```

## Reviewer or QA

```
Review PR [#N] at head [full sha]. The spec is [issue #N].
Read the spec, the output of `git diff [base]...[sha]` and [files]. Read nothing else unless you must.
Judge from real runs, not from reading the code.
Attack [what could break: wrong input, edges, repeat, no access].
Run [commands]. Re-run only what failed.
Write the report to [report file] (template: `qa` skill, step 10), then lint it: `[lint command]`.
It must have these lines:
`QA by: [thread] | [model]`
`Built by: [thread] | [model]`
`Reviewed head: [full sha]`
You change no code.
Round two: review only the new commit and what it can affect.
Answer in under 100 words: verdict, bugs, doubts.
```
