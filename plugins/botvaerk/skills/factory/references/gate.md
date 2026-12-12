# Gate comment

A gate is a comment on the issue. The issue moves to the next `stage:` label only after a PASS
(or a WAIVED by the owner). The checker is a different hat than the author.

## Format
```
### Gate: <From> → <To>  (#<issue>)
Verdict: PASS | CONCERNS | FAIL | WAIVED
Checked by: <hat>  (author was: <hat>)
- [x] <exit checklist item> (evidence: <link or output>)
- [ ] <item not met> (why)
Concerns / follow-ups: #<issue> ...
Waiver: <reason>, approved by the owner on <date>   (WAIVED only)
```

## Verdicts
- **PASS:** every exit checklist item is met, with evidence. The issue moves on. Where the profile names an owner gate, the owner still says yes.
- **CONCERNS:** the items are met, but there are small open points. It may move on only if each concern has its own follow-up issue, and none touches security, compliance or personal data.
- **FAIL:** an item is not met. The issue goes back to the stage that owns the fix, with the reason. Stop the line: do not start new work in that stage until it is handled.
- **WAIVED:** an item is knowingly skipped. Only the owner can waive. The reason and the date go in the comment. A waiver for security, compliance or personal data needs a follow-up issue with a date.

## Decisions are checked like any other item
When the stage made or changed a rule, the gate checklist includes: `[x] decision alive: <rule id> enforced by <check or workflow> (exists), wired into <workflow or CronJob>, ran for real once (evidence: <run link>), run link posted at <issue, ADR or PR link>`. A decision without all four is `[ ]` and the verdict is FAIL. The `any.rules-alive` check reads `.botvaerk/rules.json` from the base commit (a PR cannot edit its own rules), checks the decision link or ADR, the enforcer, the wiring and, when it can ask GitHub, that the run link is a real, green run of this repository's enforcing workflow and that it was posted in the decision thread (or one the decision links to); offline it says UNVERIFIED and WARNs. It flags the gaps. A rule with no recorded decision is a warning, never a pass.

A project that runs `any.rules-alive` with `report_only: true` is in a temporary state: the gate comment names the owner and the removal date recorded in `report_only_reason` (`.botvaerk/config.json`). Past that date it is `FAIL`; no owner or no date is `FAIL`.

## Owner gates
Where the profile names an owner gate, quote the owner's yes as evidence (a link to their comment or decision). For New → Ready, the checker also confirms the Problem & Premise Brief stands alone: a fresh agent could write the spec from the issue without asking.

## After the gate
PASS (and the owner's yes where the profile names an owner gate) means: move the label, then start the next stage's work in the same run (see Auto-continue in the `factory` skill). Do not stop to ask whether to continue. Stop only where that section lists a stop.

## Rules
- The gate comment itself passes the `self-check` (Issue or gate comment checklist) before it is posted.
- One gate comment per move. Never edit an old one; post a new one.
- Evidence is a link or pasted output, not "looks fine".
- Never mark an item `[x]` that was not checked.
- A gate defect found later (an escape) is logged by the Flow manager, and the check is added to the earliest stage that could have caught it.
