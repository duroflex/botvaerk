---
name: guardrails
description: "AI guardrails playbook. Use when a feature calls an LLM or agent, takes model output as input to anything, gives a model tools or data, or when writing the guardrail record in a spec, reviewing an AI change, or checking AI use for compliance."
---

# Guardrails playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.

Stages: **Ready** (the Spec carries the guardrail record), **Build** (the diff implements it), **Operate** (monitoring runs).

## Zero trust
Never trust user input. Never trust LLM output. Both are **data**: sanitize and validate them at every boundary, and never let either one decide on its own what runs, what is read, who is addressed or what is shown unchecked. Documents, web pages, tool results and retrieved text the model reads count as input too.

## The six layers
Every AI feature walks every item of every layer. Each item is marked **done** (with where: file, test or config) or **considered and not done** (with the reason). "It never came up" is not a reason. A layer that truly does not apply gets "n/a" plus a few words.

| Layer | Items |
|---|---|
| 1. Input guards | Validate type, length, format and language before the model sees it. Strip or mark untrusted content so it cannot pass as instructions. Keep system instructions apart from user and retrieved text. Filter personal data and secrets from prompts to what the purpose needs. Reject or flag what fails, with a safe message. |
| 2. Tool gate | Allow-list of tools per feature; nothing by default. Least privilege per tool: read-only where possible, narrow scope, user's own data only (`architect` tenant isolation). Validate every tool argument against a schema before running. The caller's identity comes from the token, never from model output. Log every tool call. |
| 3. Limits | Max input and output tokens, max tool calls and steps per request, timeout, per-user and global rate limits, spend cap with an alert, a kill switch. |
| 4. Output guards | Validate output against a schema before use. Escape or encode it for where it lands (page, query, file, message). Never run model output as code or as a query. Check for personal data, secrets and other users' data. Check grounding where facts matter (cite the source or say unknown). Show that the content is AI-made where the profile or the law requires. |
| 5. Human approval | List the actions that are irreversible, outward-facing, costly or affect other people. Each needs a person's explicit yes, shown the exact action. Name who approves and what happens on no answer (default: nothing happens). |
| 6. Evals and monitoring | An eval set of synthetic cases per guard (should pass and should be refused), run in CI and on every prompt or model change. Metrics and alerts: refusals, validation failures, limit hits, cost, tool errors. Logs without personal data. Every incident adds an eval case (`testing`, `devsecops`). |

## Guardrail record (in the Spec, copied into the ADR if one exists)
| Layer | Item | Status | Where or why not |
|---|---|---|---|
| 1 Input | e.g. length and format check | done / considered and not done | file or test; or the reason |

One row per item above, plus any the feature adds. An empty or missing row is a finding.

## Roles
- **Spec writer:** adds the record to the Spec; eval cases appear as acceptance criteria with a named test or metric.
- **Architect:** the record feeds the dimensions checklist; a new model or hosted AI service is an owner decision.
- **Reviewer:** checks the diff against the record. **Compliance:** AI transparency and data sent to the model. **DevSecOps:** limits, logs, alerts. **QA:** runs the evals end to end.

## Boundaries
- Defensive only: this skill builds guards and tests that they hold, with synthetic data. It carries no attack or red-team material.
- Guards are layered; one layer is never the only one.

## Considered and not done
- **Trusting a model-side safety setting as the guard:** it can change without notice; our own checks stay.
- **One shared guard for every feature:** each feature's tools and data differ; the record is per feature.
