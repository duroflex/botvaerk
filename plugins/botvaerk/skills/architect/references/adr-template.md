# ADR template

File: `NNNN-short-title.md` in the ADR directory. Index line goes in that directory's `README.md`:
`| NNNN | Decision | Status | Date |`.

```markdown
# NNNN. <Decision in a few words>

- Status: proposed | accepted | rejected | superseded by NNNN
- Date: YYYY-MM-DD
- Decided by: <the owner>
- Domains touched: business / data / application / technology
- Building blocks: added, changed or removed; each as ABB (the need) and SBB (real name), or none
- Requirements and principles affected: <ids and names, or none>
- Architecture Definition Document: updated in this PR / not affected because ...

## Context
What problem, and why now. Plain words.

## Options
1. **<Option>**: what it is, what it gives, what it costs, how hard to undo.
2. ...

## Decision
What the owner chose and why.

## Consequences
What changes, what we now have to maintain, what to revisit and when.

## Dimensions
One line per relevant dimension (see dimensions.md): what we do, or "n/a: <why>".

## Considered and not done
- **<Dimension or option>**: why not, and what would make us revisit it.
```
