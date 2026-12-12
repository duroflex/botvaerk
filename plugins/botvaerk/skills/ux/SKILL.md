---
name: ux
description: "UX playbook for Ready, Build and Validate. Use when work touches what a user sees, reads or does: journeys, flows, low-fi wireframes, wording, states, errors, usability tests, accessibility, or any text the product shows."
---

# UX playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (tone and product rules are there).
Messages to the owner open with the tag 🎨 UX (see `factory/references/role-tags.md`).

Stages: **Ready** (design the journey and flow), **Build** (check the result) and **Validate** (test with real users). Hat: UX.
In: a Problem & Premise Brief or Spec. Out: **UX notes, a journey map and low-fi wireframes** inside the Spec, a UX check line in the PR, and a usability test result in Validate.

## Design-system-only rule
Design and build only from the project's design system: its tokens (colour, type, space, radius) and its components. See skill `design-system`.
- No raw colours, sizes or fonts in a sketch, a spec or the build. Name the token or component instead.
- Hi-fi visual design comes from the design system, never invented per feature. A missing component is a request to the design system, not a one-off.
- If the project has no design system, the UX hat raises that as a **missing prerequisite** in the Spec and stops short of visual decisions; wireframes and journeys can still go ahead.

## Steps in Ready
1. **Know the user and the moment:** who, what they feel, what they want to do next. Name the key persona or job (see `references/journey-map.md`).
2. **Map the journey** for each key persona or job: stages, user goal, feeling, pain points, touchpoints. Mark the moment of truth and the chance to help. Template in `references/journey-map.md`.
3. **Sketch the flow** in plain text: steps, screens or messages, and the happy path.
4. **Draw low-fi wireframes** in plain text or markdown for each key screen: layout, content order and component names from the design system. No colours, no fonts, no pixels. Template in `references/wireframe.md`.
5. **Cover every state:** empty, loading, error, partial, slow, no access, first use.
6. **Write the wording.** Short, plain, in the profile's tone and language. Errors say what happened and what to do next.
7. **Check accessibility:** use skill `a11y` for the WCAG 2.2 AA gate; do not restate it here.
8. **Check trust and privacy cues:** say what data is used and why, where a choice exists. Ask `compliance` if unsure.
9. **Write measurable acceptance criteria** for the key tasks (for example: task success rate, time on task, error count) so Validate can test them. Tone and look-and-feel criteria that no program can measure get a **written rubric** (yes or no questions) that a reviewer other than the author checks and records per line; that counts as measurable for Ready.
10. Put journey map, wireframes, notes and criteria in the Spec.

## Steps in Build
1. Compare the real result (run it, look at it) with the wireframes and the profile's tone rules.
2. Check that only design-system tokens and components are used; flag any raw colour, size or font.
3. Check each state from the list above.
4. If a design-review skill is installed in the project (for example impeccable), run its critique and audit before Validate and fix what it finds, within the project's tokens. Not installed: skip; nothing depends on it.
5. Record the check in the PR: pass, or what to fix.

## Steps in Validate
1. **Plan a task-based usability test** from the key tasks in the journey map. Each task is a goal ("find and send X"), not instructions; do not lead the user.
2. **Recruit real users** from the persona: 5 where possible. Fewer is a flagged gap, not a pass.
3. **Run it** with the real build: user attempts each task, thinks aloud, you observe and stay quiet. Record outcomes, not opinions.
4. **Measure** per task: success rate, time on task and error count (plus a satisfaction rating if useful). Compare with the acceptance criteria from Ready.
5. **Report:** numbers, the top problems by severity, and a fix or accept decision for each. Failed criteria go back to Build.
6. **Synthetic users** (simulated personas) may be used earlier to find problems and form hypotheses. They never count as a pass; a real user decides.
7. Put the result in the Spec or the Validate notes; link it from the PR.

## Exit checklist items
- Ready: UX notes, journey map per key persona or job, low-fi wireframes, all states, wording, accessibility handed to `a11y`, measurable acceptance criteria, design system named (or its absence raised as a missing prerequisite).
- Build: result matches the notes and wireframes; tone rules followed; only design-system tokens and components used; states checked by running it.
- Validate: task-based test run with real users (5 where possible, gap stated if fewer); success rate, time and errors recorded against the acceptance criteria; open problems decided; synthetic-user findings labelled as hypotheses.

## Extend it
A project adds its own `ux` skill (tone examples, voice rules, extra personas) and lists it in the profile under "Project skills". Its design system lives in the project's `design-system` skill, not here.

## Considered and not done
- **Hi-fi, pixel-perfect mockups per feature:** low-fi wireframes are enough to test and build against; hi-fi look comes from the design system, never invented per feature.
- **UX only in Validate:** too late; a wrong flow costs a rebuild. Shift left: journeys and wireframes in Ready, test in Validate.
- **Simulated users as final judge:** they can find problems and give hypotheses, but a real user decides.
- **Defining the accessibility gate here:** owned by skill `a11y`; this skill only points to it.
- **Requiring a design-review skill:** an optional aid, never a dependency or a pinned version here; a project installs and pins its own.
- **Defining tokens and components here:** owned by skill `design-system`.
