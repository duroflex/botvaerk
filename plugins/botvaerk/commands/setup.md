---
description: "Set up Botværk in this project: interview the owner and write .botvaerk/profile.md (and optionally .botvaerk/config.json)."
argument-hint: "[quick|full]"
---

# Botværk setup

Set up Botværk for the project in the current working directory. Work through the steps below in order. Be brief and friendly; the owner is busy.

Mode: `$ARGUMENTS`. `quick` (the default when empty) asks only the essentials and leaves the rest as defaults. `full` walks through every section of the profile.

## 1. Look before asking
- If `.botvaerk/profile.md` already exists, read it, say what is set, and ask whether to update the gaps or start over. Never overwrite it without a yes.
- Read the template that ships with this plugin: `${CLAUDE_PLUGIN_ROOT}/templates/profile.md`. The profile you write follows its sections and headings exactly, so every Botværk skill can find what it needs.
- Learn what you can from the repository first, so you ask less: the default branch and other long-lived branches, the git remote (is it GitHub?), existing labels, CI workflows, a Helm chart or GitOps folder, an existing ADR folder, a README that names the product and its users, and any personal data the code handles.

## 2. Interview the owner
Ask with the question tool, a few questions at a time, offering what you found as the suggested answer. Never ask for secrets, tokens or passwords.

Quick mode, the essentials:
1. Owner: name and how to address them; who merges (squash only).
2. Areas: the areas of the product (suggest some from the folder structure; CODEOWNERS `# area: <name>` headers, not labels).
3. Gates: keep the defaults (owner approves solution, spec, merge and prod release) or change them.
4. Environments: which tiers exist today (local, test, staging, prod) and which are "not yet", with the reason.
5. Compliance: does the project handle personal data or work in a regulated domain; which regimes apply (for example GDPR).
6. Models and cost: which model per tier (small, mid, top), and whether paid APIs are allowed.

Full mode adds the remaining sections of the template: WIP limits, simulated users, tone and product rules, sandboxes, ADR directory, project skills, standing defaults, sensitive data, operator steps.

## 3. Write the files
- Write `.botvaerk/profile.md` from the template with the answers filled in. Keep the defaults text where the owner kept a default. Mark each unanswered item `not set yet` rather than deleting it, so the gap stays visible.
- If the protected branches, branch prefix or branch types differ from the defaults, also write `.botvaerk/config.json` following `${CLAUDE_PLUGIN_ROOT}/templates/config.json`.
- Show the owner a short summary of what you wrote. Do not commit or push unless they ask; if they do, follow the `branching` skill.

Also check the repo's platform settings (default branch correct, auto-delete head branches on merge, squash only, rulesets where the plan allows) against the `branching` skill's new-repo checklist, and list the gaps as steps for the owner.

## 4. Secret hygiene defaults
Recommend these defaults and check which already exist in the repository:
- `.gitignore` entries for `.claude/settings.local.json`, `CLAUDE.local.md`, `.env` files, a `.mcp.json` that carries secrets, kubeconfigs and `*.pem` keys.
- A pre-commit Gitleaks hook (`.pre-commit-config.yaml`), as a local check before the commit exists; the CI secret scan stays the backstop.
- Also look for any of those files already tracked by Git. If one is, tell the owner to treat its contents as leaked: revoke, rotate, then clean history.

List the gaps as steps for the owner and offer to apply them. Do not change anything without a yes, and do not commit or push unless they ask. Never read or print the contents of secret files. The ready-to-copy gitignore snippet, pre-commit config with a pinned Gitleaks release and install commands are in `docs/secret-hygiene.md` in the Botværk repository (https://github.com/duroflex/botvaerk/blob/main/docs/secret-hygiene.md).

## 5. Next steps
End with three short pointers, no more:
- Create the `stage:` labels (`stage:new` to `stage:operate`), `blocked` and `source:operate` on GitHub, and offer to do it.
- Optional hard enforcement: the `botvaerk-guard` plugin and the branch policy CI check (see the Botværk README).
- How to start: "Take issue #N through the factory", or ask "how does the factory work?" (`factory` skill).
