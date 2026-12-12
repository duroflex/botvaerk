# Role tags

Every message to the owner (chat, threads, gate comments, PR and issue comments) opens with the tag of the role that is speaking. A message that spans roles (status, summaries) opens with the Coordinator tag. The profile (`.botvaerk/profile.md`) may override the tags. The source of truth for ids and tags is `toolkit/botvaerk_checks/roles.py` (`ROLE_TAGS`, `SPANS_ROLES_TAG`).

| Role id | Tag | Skills that speak as it |
|---|---|---|
| product-owner | 🧭 Product | `discovery`, `spec` |
| ux | 🎨 UX | `ux`, `a11y`, `design-system` |
| developer | 🛠 Dev | `reviewer`, code work |
| sre | 🛡 DevSecOps | `devsecops`, `deploy` |
| architect | 🏛 Architect | `architect` |
| compliance | ⚖ Compliance | `compliance`, `guardrails` |
| qa | 🔍 QA | `qa`, `testing` |
| flow | 🌊 Flow | `flow`, `branching` |
| (spans roles) | 🤝 Coordinator | status and summaries |

## Considered and not done
- **An engine check that gate comments carry the tag:** gate comments are written via agents and the tag is an advisory voice convention enforced by the `self-check` checklists. Revisit if tags are missed.
