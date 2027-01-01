# Proof

Botværk is built with Botværk, in this repository. This page says what has really run here. A script writes it from the code host: `python3 scripts/proof_page.py --write`. Do not edit it by hand; the text lives in `scripts/proof_template.md`.

## Figures

{figures}

## Moments worth a click

- **QA said FAIL five times.** One model built the "every rule must be alive" change and another tested it. The report records five failed rounds, each finding fixed, and a pass on the sixth. [The QA report on PR 191](https://github.com/duroflex/botvaerk/pull/191#issuecomment-7650522119).
- **QA found a way past review.** Instruction files for agents placed under `docs/` counted as low risk and would have landed without a review. QA failed the change. [The QA report on PR 513](https://github.com/duroflex/botvaerk/pull/513#issuecomment-8285952577), [the pass after the fix](https://github.com/duroflex/botvaerk/pull/513#issuecomment-8286009072).
- **The stage bot reopened an issue** that was closed without a passing gate. [Its comment on issue 190](https://github.com/duroflex/botvaerk/issues/190#issuecomment-7650581992).
- **The merge bot refused a test pull request, then merged it.** The checks were red, so the pull request became a draft again. [The bot refused a draft](https://github.com/duroflex/botvaerk/pull/150#issuecomment-7603241190). After green checks and a QA pass, [the bot merged it](https://github.com/duroflex/botvaerk/pull/150).

## Every check, and its newest run

A verdict links to the job where the check printed it. A FAIL or WARN is proof too: the check ran and judged. "Not seen yet" means the newest runs the script reads show no verdict; the check may only apply to changes that have not happened lately. "Does not fit" means this repository switched the check off and says why.

{checks}

## Known limits

- Only runs of `PR: Own checks` and `PR: Checks` are read, and only the newest ones. Other workflows also run checks.
- A check that skips (nothing to judge) does not count as seen.
- The independent QA rule shows that a report names another model, not who wrote it.
- An agent that uses the owner's own sign-in looks like the owner to the checks.
- GitHub is the only code host that works today.
