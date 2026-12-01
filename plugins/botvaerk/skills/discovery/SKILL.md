---
name: discovery
description: "Discovery playbook for the New stage. Use when an idea, pain point or assumption needs checking: is the problem real, who has it, which solution is worth building, and what risks to flag early."
---

# Discovery playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.

Stage: **New**. Hats: Researcher (is the problem real) and Product owner (value, with the owner).
In: an issue labelled `stage:new`. Out: a **Discovery brief** comment (template in the `factory` skill, `references/artifacts.md`).

## Steps
1. **Restate the problem** in one or two sentences, from the user's side, not as a solution.
2. **Find evidence.** Interviews, support requests, data, the owner's own words, simulated users from the profile (marked as simulated, never counted as proof). Say what is missing.
3. **Name the users** and how often they hit the problem.
4. **List 2 or more options**, including "do nothing" and the smallest thing that could work. For each: value, cost, risk, how to test it cheaply.
5. **Test the riskiest assumption first** (value, willingness to pay, feasibility). Prefer a cheap test over a long debate.
6. **Raise shift-left flags** so later stages are not surprised:
   - personal data, a regulated domain or AI use: tell `compliance`;
   - security, running cost or ops burden: tell `devsecops`;
   - a new component or tech: tell `architect`.
7. **Recommend one option** and ask the owner to pick. Post the Discovery brief.

## Exit checklist (New)
- [ ] Problem and evidence written, gaps named
- [ ] Users named
- [ ] 2 or more options compared
- [ ] One solution chosen by the owner
- [ ] Early risk flags listed (security, privacy, compliance, AI, ops)

## Extend it
A project adds its own `discovery` skill (interview scripts, notes folder, personas) and lists it in the profile under "Project skills". The project skill adds to this one; it does not replace the exit checklist.

## Considered and not done
- **Writing the spec here:** that is Ready. Discovery stops at the chosen solution.
- **Counting simulated users as evidence:** they help ask better questions; they are not real users.
- **A long research report:** a short brief the next stage can read beats a thick one nobody reads.
