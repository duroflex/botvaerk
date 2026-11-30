---
name: outcome-loop
description: Outcome loop playbook. Use when the owner gives an outcome to work toward (an issue labelled `outcome`), to drive it through the factory stages turn by turn and ask the owner only when a decision is uncertain.
---

# Outcome loop playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.

One agent drives one outcome through the stages in the `factory` skill (New → Ready → Build →
Validate → Deliver). It works alone and asks the owner only when a decision is uncertain. Status: run
by hand unless the profile says otherwise.

## 1. Start
1. The outcome is a GitHub issue labelled `outcome` with:
   - **Outcome:** one sentence, in the owner's words.
   - **Done when:** checks a machine can verify (a test passes, a number reaches a target).
   - **Budget:** max turns (default 20) and any cost limit.
   - **Out of scope.**
   If "done when" can't be checked by a machine, ask the owner to sharpen it before turn 1.
2. Split it into sub-issues, each with a `stage:` label and small enough for one PR.

## 2. Each turn
1. **Read state from GitHub only:** the outcome issue, sub-issues, PRs and CI. Not from memory.
2. **Pick** the next unblocked sub-issue, the one closest to "done when".
3. **Load the stage playbook** and do that stage's work. Code goes to a sub-agent.
4. **Prove it:** tests, a real run, numbers. Put the evidence on the sub-issue.
5. **Check:** a fresh agent (not the worker) judges the result against the sub-issue's criteria.
6. **Hand off** (section 3) and post one progress comment on the outcome issue (done, next, open decisions).
7. **Decide:** done, stop (section 5). Uncertain, escalate (section 4) and take another sub-issue. Else next turn.

Models: set one on every sub-agent. Per-role table in the `factory` skill.

## 3. Hand-offs between stages
One agent, so a hand-off means switching playbooks. The **issue is the only hand-off channel**: what
isn't on the issue didn't happen.
```
### Hand-off: <from stage> → <to stage>
Done: <what was produced, with links (notes, spec, PR, ADR)>
Evidence: <test output / numbers / screenshots>
Open: <questions, risks, "considered and not done">
Next: <what the next stage must do first>
```
Then change the `stage:` label. Where the stage has a gate, only after the owner says yes. The next
stage starts in a fresh context and reads only the issue and its links. If that isn't enough, fix the
hand-off; don't guess.

## 4. Ask the owner (decision card) when
- A stage gate is reached: solution pick, spec approval, merge, accept, prod release.
- Any architecture or tech choice, or a "considered and not done" call (`architect` skill).
- Anything that costs money or can't be undone (prod, deletes, messages sent outside).
- Low confidence: an ambiguous requirement, the spec and reality disagree, or a guess about legal or personal-data questions.
- The same check fails 3 times, or two playbooks disagree.

Give 2 to 4 options with one recommendation. Keep working on other sub-issues, never on the blocked one.

## 5. Stop
Stop when the outcome is met (all "done when" checks green, with evidence), when the owner says stop,
when the budget is used up, or after 3 turns with no progress (then ask the owner to rework the outcome
or spec). Final comment: the result, the evidence, what's left, and lessons to write back into the playbooks.

## Never
Merge, push to protected branches, run cluster-changing commands, use paid APIs the profile forbids, or treat a green CI run as "done".
