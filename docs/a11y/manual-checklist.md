# Manual accessibility checklist (WCAG 2.2 AA)

Run in the Validate stage by a hat and thread separate from the developer, on every user-facing change. Record PASS or FAIL per line with evidence (what you tried, what happened). Automation does not cover these.

| # | Check | WCAG 2.2 criteria |
|---|---|---|
| 1 | Keyboard only: every flow completes, no trap, nothing needs a mouse | 2.1.1, 2.1.2 |
| 2 | Focus is always visible | 2.4.7 |
| 3 | Focus order and reading order make sense | 2.4.3, 1.3.2 |
| 4 | Focus not obscured by sticky headers, banners, modals | 2.4.11 (new in 2.2) |
| 5 | Screen-reader pass: names, roles, states, errors and updates are announced meaningfully | 4.1.2, 4.1.3, 1.1.1 |
| 6 | Reduced-motion setting respected; nothing flashes more than three times a second | 2.3.1, 2.2.2 (2.3.3 only if the profile raises to AAA) |
| 7 | 200% zoom and 320 CSS px width: no loss of content, no two-way scrolling | 1.4.4, 1.4.10 |
| 8 | Text spacing change does not break layout | 1.4.12 |
| 9 | Pointer targets at least 24 by 24 CSS px, or enough spacing | 2.5.8 (new in 2.2) |
| 10 | Every dragging action has a single-pointer alternative | 2.5.7 (new in 2.2) |
| 11 | Login needs no memory or puzzle test; paste and password managers work | 3.3.8 (new in 2.2) |
| 12 | Help or contact is in the same place on every page | 3.2.6 (new in 2.2) |
| 13 | Information already entered is not asked for again in the same process | 3.3.7 (new in 2.2) |
| 14 | Error messages name the field and say how to fix it | 3.3.1, 3.3.3 |
| 15 | Colour is not the only carrier of meaning; non-text contrast is enough | 1.4.1, 1.4.11 |

Result: all lines PASS, or each FAIL filed as a finding (criterion, where, evidence, fix).
