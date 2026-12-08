# Accessibility gate (WCAG 2.2 AA): how a project adds it

The method lives in the `a11y` skill of the Botværk plugin. This folder holds the repo-level pieces a project copies into its own repo. They are not part of the plugin.

## Pieces
- `check_a11y_report.py`: reads an axe-style JSON results file and exits 1 when violations of impact serious or critical exist. Python standard library only.
- `test_check_a11y_report.py`: unit tests for it.
- `a11y-check.yml.example`: GitHub Actions workflow template (read-only permissions).
- `manual-checklist.md`: the human checks, with WCAG 2.2 criteria numbers.

## Add the gate to a project
1. Pick a scanner that writes axe-style JSON (an axe-core-based engine in your browser test runner, or another tool that can export it). If it adds a dependency, decide it with the `architect` skill and log an ADR.
2. Make the scan step write its results to a JSON file, for example `a11y-results.json`, covering each page and state listed in the Spec.
3. Copy `check_a11y_report.py` into the project (for example under `scripts/`) and `a11y-check.yml.example` to `.github/workflows/a11y-check.yml`. Edit the placeholder steps: install, build, serve and scan.
4. Make the workflow a required check on the default branch.
5. Copy `manual-checklist.md` into the project and run it in the Validate stage.

## What the script does
- Accepts a JSON file that is a results object with a `violations` list, or a list of such objects (one per page).
- Counts violations by impact. Default: fail on serious and critical. `--max N` fails when more than N violations of any impact exist.
- Prints one `::error::` line per counted violation and a summary line.
- Exit 0 pass, 1 gate failed, 2 unreadable or malformed input.

## Limits
Automation finds only part of the issues. A passing gate means "no machine-detectable serious or critical violations", not "compliant". The manual checklist is part of the gate for user-facing work.
