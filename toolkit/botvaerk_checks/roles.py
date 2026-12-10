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

ROLE_IDS = frozenset(name for name, _ in ROLES)
