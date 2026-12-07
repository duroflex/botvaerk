# Dimensions checklist (every component or change)

"It never came up" is not a reason. Each dimension that applies gets an explicit answer in the ADR:
what we do, or that we deliberately don't, and why (under "Considered and not done"). A dimension
that truly doesn't apply gets "n/a" plus a few words. Drop rows the profile marks as not relevant.

| Area | Decide |
|---|---|
| Resources | requests and limits per container; namespace quota and limit range; priority (who is evicted first) |
| Storage | volume size caps, growth and retention, what happens when the disk fills |
| Data | personal data?, purpose, minimisation, retention, residency, encryption at rest and in transit, legal basis (GDPR or local law) |
| Security | security context (restricted), network policy ingress and egress, RBAC scope and who applies it, exposure (ports, UI, TLS) |
| Secrets | where they live, who makes them, rotation |
| Reliability | backup and restore (tested?), replicas and HA, disruption budget, liveness, readiness and startup probes |
| Scaling | autoscaling (horizontal, vertical, to zero) or fixed size |
| Images | base image (profile default), pinned by digest, scanned in CI, who bumps them |
| Operations | metrics and alerts, logs and their retention, upgrade and undo path |
| Tenant isolation | multi-user system, mandatory: user ID taken from the verified token only, never from the request body or model output; every query scoped to that user; database row-level security as backstop; non-guessable IDs (random, not sequential); cross-user authorization tests in QA. Single-user system: "considered and not done" with the reason |
| AI guardrails | any AI feature: walk the six layers of the `guardrails` skill; the record is part of the ADR or Spec |
| Cost | compute, money, upkeep, lock-in |
