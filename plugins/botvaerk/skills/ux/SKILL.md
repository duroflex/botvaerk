---
name: ux
description: "UX playbook for Ready and Build. Use when work touches what a user sees, reads or does: flows, wording, states, errors, accessibility, or any text the product shows."
---

# UX playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (tone and product rules are there).

Stages: **Ready** (design the flow) and **Build** (check the result). Hat: UX.
In: a Problem & Premise Brief or Spec. Out: **UX notes and a design sketch** inside the Spec, and a UX check line in the PR.

## Steps in Ready
1. **Know the user and the moment:** who, what they feel, what they want to do next.
2. **Sketch the flow** in plain text: steps, screens or messages, and the happy path.
3. **Cover every state:** empty, loading, error, partial, slow, no access, first use.
4. **Write the wording.** Short, plain, in the profile's tone and language. Errors say what happened and what to do next.
5. **Check accessibility:** keyboard use, contrast, text size, screen reader labels, no meaning by colour alone.
6. **Check trust and privacy cues:** say what data is used and why, where a choice exists. Ask `compliance` if unsure.
7. Put notes and sketch in the Spec.

## Steps in Build
1. Compare the real result (run it, look at it) with the sketch and the profile's tone rules.
2. Check each state from the list above.
3. Record the check in the PR: pass, or what to fix.

## Exit checklist items
- Ready: UX notes and sketch, all states, wording, accessibility noted.
- Build: result matches the notes; tone rules followed; states checked by running it.

## Extend it
A project adds its own `ux` skill (design system, tone examples, voice rules) and lists it in the profile under "Project skills".

## Considered and not done
- **Pixel-perfect mockups:** a plain-text flow is enough to test and build against.
- **UX only in Validate:** too late; a wrong flow costs a rebuild. Shift left.
- **Simulated users as final judge:** they can find problems, but a real user decides.
