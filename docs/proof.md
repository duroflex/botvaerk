# Proof

Botværk is built with Botværk, in this repository. This page says what has really run here. A script writes it from the code host: `python3 scripts/proof_page.py --write`. Do not edit it by hand; the text lives in `scripts/proof_template.md`.

## Figures

Read on 2027-01-01.

| What | Figure |
|---|---|
| Pull requests merged | 259 |
| Workflow runs | 14046 |
| Tests in one run | [2933, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53214760153) |
| Checks in the engine | 62, of which 21 do not fit this repository |

## Moments worth a click

- **QA said FAIL five times.** One model built the "every rule must be alive" change and another tested it. The report records five failed rounds, each finding fixed, and a pass on the sixth. [The QA report on PR 191](https://github.com/duroflex/botvaerk/pull/191#issuecomment-7650522119).
- **QA found a way past review.** Instruction files for agents placed under `docs/` counted as low risk and would have landed without a review. QA failed the change. [The QA report on PR 513](https://github.com/duroflex/botvaerk/pull/513#issuecomment-8285952577), [the pass after the fix](https://github.com/duroflex/botvaerk/pull/513#issuecomment-8286009072).
- **The stage bot reopened an issue** that was closed without a passing gate. [Its comment on issue 190](https://github.com/duroflex/botvaerk/issues/190#issuecomment-7650581992).
- **The merge bot refused a test pull request, then merged it.** The checks were red, so the pull request became a draft again. [The bot refused a draft](https://github.com/duroflex/botvaerk/pull/150#issuecomment-7603241190). After green checks and a QA pass, [the bot merged it](https://github.com/duroflex/botvaerk/pull/150).

## Every check, and its newest run

A verdict links to the job where the check printed it. A FAIL or WARN is proof too: the check ran and judged. "Not seen yet" means the newest runs the script reads show no verdict; the check may only apply to changes that have not happened lately. "Does not fit" means this repository switched the check off and says why.

| Check | Newest verdict here |
|---|---|
| `any.context-lint` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53214760153/job/164791550919) |
| `any.gate-comment` | does not fit: What lands here is decided by the required checks and the QA report, not by stage gate comments. |
| `any.issue-metadata` | does not fit: Issues here do not need a type, one stage label and an assignee all at once. |
| `any.labels-allowed` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `any.outcome-link` | does not fit: Issues here are not tied to outcome issues. |
| `any.owner-approval` | does not fit: Botværk asks for no owner's yes on a stage gate before a change lands. |
| `any.rules-alive` | [WARN, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.a11y` | does not fit: Botværk has no user interface. |
| `build.actions-pinned` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53189716782/job/164712025948) |
| `build.adr-required` | not seen yet |
| `build.architecture-document` | does not fit: The design is kept in decision records and toolkit docs, not in one architecture document. |
| `build.area-claim` | does not fit: Claiming an area is an optional local helper that Botværk does not require. |
| `build.base-allowed` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.branch-age` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.branch-name` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.built-by` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.changelog-fragment` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.ci-green` | does not fit: The merge bot itself requires the named checks on the head commit before it lands a change. |
| `build.codeowners-complete` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.forge-seam` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.merge-bot-env-only` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53189716782/job/164712025948) |
| `build.mutation` | does not fit: No CI job here writes a mutation report. |
| `build.no-bare-mentions` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.no-file-overlap` | [WARN, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53202379951/job/164752277933) |
| `build.no-pull-request-target` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.no-shared-append` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.no-shared-registry` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.operator-steps` | does not fit: Botværk deploys nothing by hand, so it lists no paths that need operator steps. |
| `build.pin-on-main` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53189716782/job/164712025948) |
| `build.pipefail` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53189716782/job/164712025948) |
| `build.plan` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-area` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-attribution` | does not fit: Botværk asks for no attribution comment or requester name at the top of a pull request. |
| `build.pr-closes` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-evidence` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-replaces` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-size` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.pr-title` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.protected-path-pure` | [WARN, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.ready-means-ready` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.review` | does not fit: The QA report is the independent review here, so no separate review comment is asked for. |
| `build.review-stamps` | does not fit: The QA report is the independent review here, so no security or compliance comments are asked for. |
| `build.root-files` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.rule-change-notice` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.supply-chain-pin` | not seen yet |
| `build.test-jobs-map` | does not fit: Tests here run in the one job repo checks, so there are no test levels to map to jobs. |
| `build.toolkit-change-reason` | does not fit: The toolkit is the product here, so a change to it needs no extra reason. |
| `build.versions` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.waiver-actor` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.workflow-names` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `build.workflow-permissions` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53189716782/job/164712025948) |
| `deliver.ops-handover` | does not fit: Botværk runs no service in production, so there is nothing to hand over to operations. |
| `deliver.owner-yes` | does not fit: The owner starts the release workflow by hand, and that is the yes. |
| `deliver.release-note` | does not fit: Release notes come from the changelog fragments, not from a note on each pull request. |
| `operate.incident` | not seen yet |
| `operate.slo-review` | does not fit: Botværk runs no service, so it has no service level objectives to review. |
| `ready.guardrails` | does not fit: Botværk is rules and scripts and runs no AI feature of its own, so there is no guardrail record to keep. |
| `ready.tenant` | does not fit: Botværk runs no service and stores no customer data, so it has no tenants. |
| `ready.test-plan` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `validate.bugs-linked` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `validate.qa-report` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |
| `validate.qa-tier` | [PASS, 2027-01-01](https://github.com/duroflex/botvaerk/actions/runs/53216290554/job/164796384333) |

## Known limits

- Only runs of `PR: Own checks` and `PR: Checks` are read, and only the newest ones. Other workflows also run checks.
- A check that skips (nothing to judge) does not count as seen.
- The independent QA rule shows that a report names another model, not who wrote it.
- An agent that uses the owner's own sign-in looks like the owner to the checks.
- GitHub is the only code host that works today.
