---
name: a11y
description: "Accessibility playbook (WCAG 2.2 Level AA). Use when a change touches anything a user sees or operates: set the target, run the automated check in Build, scan the running app and do the manual checks in Validate, report findings and waivers."
---

# Accessibility playbook (WCAG 2.2 AA)

Read `.botvaerk/profile.md` first; it may raise the target (for example AAA for named criteria) or waive criteria, only with the owner's approval.

Default target: **WCAG 2.2 Level AA** for every user-facing surface (web, and mobile or desktop UI where the criteria map).
Hats: **UX** at design time (contrast, target size, focus and reading order are designed in, not patched on); **QA** at run time (independent verdict).
Stages: **Build** (automated check in CI on every user-facing PR) and **Validate** (automated scan of the running app plus the manual checks).

## What a program can and cannot judge
Automation finds only part of the issues, often around a third to a half. A green scan is not a compliance claim.

| Automated check covers | A human must check |
|---|---|
| Missing text alternatives, form labels, language, landmarks, duplicate ids | Keyboard-only walkthrough of every flow, no trap, visible focus |
| Colour contrast of text that is rendered plainly | Focus order and reading order make sense (2.4.3, 1.3.2) |
| Invalid ARIA, roles and names | Screen-reader pass: names, states and announcements are meaningful |
| Some target-size and heading-structure rules | Reduced motion respected; no content flashing |
| | 200% zoom and 320 px reflow without loss or two-way scrolling (1.4.4, 1.4.10) |

The new WCAG 2.2 criteria that mostly need a human:
- **2.4.11 Focus Not Obscured (Minimum):** a focused item is not fully hidden by sticky headers, banners or modals.
- **2.5.7 Dragging Movements:** every drag has a single-pointer alternative (tap, buttons).
- **2.5.8 Target Size (Minimum):** pointer targets at least 24 by 24 CSS px, or enough spacing.
- **3.2.6 Consistent Help:** help or contact sits in the same place across pages.
- **3.3.7 Redundant Entry:** do not ask for the same information twice in one process.
- **3.3.8 Accessible Authentication (Minimum):** no memory or puzzle test to log in; paste and password managers work.

The checklist with criteria numbers is a repo-level template; the project keeps its own copy (see the template docs the repo ships under `docs/a11y/`).

## Steps
1. **Design (UX hat).** Name the a11y needs in the Spec: keyboard path, focus handling, error messages, target sizes, motion. Acceptance criteria are measurable (below).
2. **Build.** The automated check runs in CI on every user-facing PR against the built or served pages and fails on serious or critical violations. Fix them in the same PR.
3. **Validate (QA hat, a separate agent or thread).** Scan the running app in the test environment, then do the named manual checks. Record PASS or FAIL per check with evidence pasted (report numbers, notes of what was tried, screenshots).
4. **Report** each finding in the format below; file an issue per FAIL.

## Measurable results
Write a11y into the acceptance criteria as numbers a program or a named check can settle:
- Automated scan: **0 serious or critical violations** on each listed page or state (moderate and minor are filed, not blocking, unless the profile says so).
- Manual checks: each named check (keyboard, screen reader, focus order, reduced motion, zoom and reflow, target size, focus not obscured, dragging, authentication, help, redundant entry) is **PASS or FAIL**, never "looks fine".

## Finding format
- **Criterion:** WCAG number and name (for example 2.4.7 Focus Visible)
- **Where:** page, state and element
- **Evidence:** tool output, steps taken, or screenshot
- **Fix:** the concrete change

## Waivers
A waiver is allowed only when the owner approves it, with a **reason** and an **expiry date**, recorded in the profile or an issue. An expired waiver is a FAIL again. Nobody else waives.

## Tooling
The project picks the tool. Families, as examples only: an axe-core-based engine run inside a browser test runner, Lighthouse CI, pa11y. Adding a dependency goes through the `architect` skill and an ADR. The gate itself is the exit code of a report check on the tool's JSON results; the repo ships a template for it under `docs/a11y/`.

## Exit checklist
- [ ] Target level set (default WCAG 2.2 AA; any change approved by the owner)
- [ ] Build: automated check green in CI, 0 serious or critical violations
- [ ] Validate: running-app scan has 0 serious or critical violations on the listed pages
- [ ] Validate: every manual check from the list passed, each with evidence
- [ ] Findings filed in the finding format; no open FAIL
- [ ] Any waiver has owner approval, reason and expiry

## Considered and not done
- **Level AAA as a default:** some criteria cannot be met for all content; raise it per criterion in the profile.
- **Overlay or "accessibility widget" products that claim to fix a11y:** they do not fix the underlying markup and can break assistive tech. Fix the source.
- **Claiming compliance from an automated scan alone:** automation finds only part of the issues. Say "scan clean, manual checks passed", not "compliant".
- **Manual-only checking:** it does not repeat; automate what a program can judge.
