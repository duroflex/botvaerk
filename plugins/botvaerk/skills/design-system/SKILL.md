---
name: design-system
description: "Design system playbook. Use when the product has a UI and no design system exists yet, when the UX hat finds none, or when a token or component changes: palette, W3C design tokens, components, a living style-guide page and a raw-value check."
---

# Design system playbook

Read `.botvaerk/profile.md` first; it overrides defaults here (tone, language, brand rules, approved third-party skills).

Hat: **Designer** (the UX hat owns it). Stages: Ready (decide the look) and Build (make it real code).
In: the profile, and any project design brief or personas. Out: a token file, components, a style-guide page, a raw-value check in CI, and a PR line saying so.

## When to use
- The product has a UI (screen, page, app, email template, printed form).
- The UX hat finds no design system, or finds screens built from raw colours and sizes.
- A token or a shared component is added, changed or removed.

Skip it for a product with no visible UI.

## Steps
1. **Read the inputs.** Profile, design brief, personas, the journeys from `ux` if they exist. Note tone, language, audience, devices, and any brand the owner already has.
2. **Palette and brand intent.** Propose 2 or 3 palette options. Each is built as real rendered tokens (colour swatches, a text sample, a button, an error and a success message), never described in words. The owner picks by **looking at the style-guide page**. Check contrast for text and interface parts as you go (see `a11y`).
3. **Code first: tokens.** Write the tokens as a file in the W3C Design Tokens Community Group format: JSON with `$value`, `$type` and `$description` per token.
   - Groups: colour, typography, spacing, radius, elevation, motion.
   - Two layers: **primitive** tokens hold raw values; **semantic** tokens (text, surface, border, action, danger, focus) alias primitives. Components use semantic tokens only.
   - Light and dark: where relevant, one set of semantic tokens per mode, same names.
   - Every token has a `$description` saying what it is for.
4. **Component inventory.** A table first, then real code. Per component: name, purpose, states (default, hover, focus, active, disabled, loading, error, empty where they apply), variants, tokens used, accessibility notes (role, label, keyboard, focus order, contrast). Build components in the project's chosen UI stack. This skill does not pick a stack; the choice goes through `architect` and an ADR.
5. **Living style-guide page.** One page, built from the real tokens and components, showing every token rendered and every component in every state and variant, in each mode. The owner can open it and look. It is part of the build, so it cannot drift from the product.
6. **Raw-value check.** A deterministic script the project owns, run in CI and locally. It fails when source styles use raw colours, pixel or rem font sizes, font-family literals or shadows instead of token references.
   - It must catch: hex colours, `rgb()`, `hsl()` and similar colour functions, font sizes in px or rem, font-family names written out, and box or text shadow values with literal numbers or colours.
   - It must ignore: the token files themselves, and a line carrying an explicit marker `raw-ok` with a reason (a reviewer sees the reason in the PR).
   - Exit codes: 0 = clean, 1 = findings (one error line per finding with file, line and the value), 2 = usage error or unreadable input.
   - The project **copies the template from the Botværk repo folder `docs/design-system/`** (script, unit tests, example tokens, example CI workflow, README) and adapts it. Botværk itself does not run it.
7. **Taste guard (optional).** A project may use a third-party design-taste skill (for example Anthropic's frontend-design skill) to avoid generic-looking output. Botværk names no version and pins nothing. Any third-party skill or artifact needs the owner's explicit OK and is pinned and mirrored in the **project** repo (supply chain), as the profile requires. The system, not the taste skill, stays the source of truth.
8. **Change process.** A token or component change is a PR: tokens or component code, the style-guide page updated, the raw-value check green, the owner shown the rendered result. Renaming or removing a token lists every place it was used.
9. **Record it.** Put the decisions (palette chosen, modes, scale) in the project's design brief or Spec, and the check line in the PR.

## Reuse by other skills
- `ux` designs journeys and wireframes only from the components and tokens in this system; a missing piece comes back here first.
- A design-review skill (for example impeccable), if the project has installed one, may generate or critique UI, but only inside this system's tokens: it never adds its own palette, fonts or sizes. Absent is fine.
- `a11y` gates the result against WCAG 2.2 AA (contrast, focus, target size, keyboard).

## Exit checklist
- Palette picked by the owner after seeing it rendered.
- Token file valid, primitives and semantic layers, descriptions present, modes covered where relevant.
- Component inventory complete; each component built with all states.
- Style-guide page opens and shows everything; the owner has looked at it.
- Raw-value check in CI, its unit tests pass, and it fails on a deliberately bad example.
- No stack, library or third-party skill added without `architect` or the owner's OK.
- Change process written into the project's contribution notes.

## Extend it
A project adds its own `design-system` skill (palette, voice, product-specific components, naming rules, the path of its token file and style guide) and lists it in the profile under "Project skills".

## Considered and not done
- **A design tool (Figma, Penpot) as source of truth:** not by default. Code is the source of truth, so the page and product cannot disagree. A project may add a tool later with the owner's OK.
- **High-fidelity mockups per feature:** slow and drift from the code. Wireframes in `ux`, then real components.
- **Generating a UI without a system:** gives screens that look alike and break on the next change. Tokens and components come first.
- **Naming or pinning a design-review skill here:** Botværk stays generic; the project chooses, installs and pins it (supply-chain approval applies).
- **A specific UI library:** left to `architect` and an ADR.
