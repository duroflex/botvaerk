"""The roles that can own a check. Every check names exactly one in `owner`."""

ROLES = (
    ("product-owner", "Outcomes, scope and priorities: why we build it and when it is done."),
    ("ux", "User journeys, design system and accessibility."),
    ("developer", "Code, branches, PRs and CI: the work reaches main the agreed way."),
    ("sre", "Supply chain, pipelines, images, releases and running the thing."),
    ("architect", "Technical decisions, rules of the flow and their change control."),
    ("compliance", "Guardrails, tenant isolation, personal data and legal duties."),
    ("qa", "Test coverage, quality gates and delivery verification."),
    ("flow", "Gates, approvals, issue structure and traceability of the flow itself."),
)

# Voice tag a role opens its messages to the owner with (advisory; the profile may override).
ROLE_TAGS = {
    "product-owner": "🧭 Product",
    "ux": "🎨 UX",
    "developer": "🛠 Dev",
    "sre": "🛡 DevSecOps",
    "architect": "🏛 Architect",
    "compliance": "⚖ Compliance",
    "qa": "🔍 QA",
    "flow": "🌊 Flow",
}
SPANS_ROLES_TAG = "🤝 Coordinator"  # messages that span roles (status, summaries)

ROLE_IDS = frozenset(name for name, _ in ROLES)


def liveness(flagged):
    """Per-role liveness lines. `flagged` maps role -> [(rule id, flag, sentence)] (see lib.rules.by_role).

    One line per role, in ROLES order: "<role>: alive" or "<role>: N flagged (<rule>: <flag>, ...)".
    """
    lines = []
    for name, _ in ROLES:
        items = flagged.get(name, [])
        lines.append(f"{name}: " + (f"{len(items)} flagged ({', '.join(f'{r}: {f}' for r, f, _ in items)})" if items else "alive"))
    return lines
